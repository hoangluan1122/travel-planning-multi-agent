"""Wrappers around a place provider: a one-day cache, and hiding places an admin removed.

Both forward everything else to the provider they wrap, so agents use them like the
provider itself: `HidingProvider(CachingProvider(OpenDataProvider(), store, "open_data"), ...)`.
"""

# Hai lớp bọc quanh nguồn địa điểm. __getattr__ chuyển mọi thuộc tính khác sang nguồn bên trong, nên các
# agent dùng lớp bọc y như dùng nguồn gốc.

import asyncio
import logging
import random
import time
import unicodedata
import zlib
from collections import OrderedDict

from app.core.models import PlaceResult
from app.tools.places.place_media import plain

logger = logging.getLogger(__name__)

# Pool một chuyến (search) được dùng lại trong 24 giờ.
PLACE_CACHE_TTL_S = 24 * 3600
# Bump when what a place search returns changes (e.g. photos), so cached results are not reused.
# Tăng số này khi đổi dữ liệu trả về để bỏ qua kết quả cũ đã lưu.
PLACE_CACHE_VERSION = 8  # 8: keys without accents ("Hue" = "Huế"), searches kept at 20 places; 7: pool quotas, distances, near-duplicates merged, ranking notes; 6: known phrases accented, generic names dropped; 5: OSM name:vi for every OSM place; 4: 12 restaurants and 4 cafes (a 3-day trip needs 9 meals); 3: live OSM only (no Wikipedia list), closed places dropped, photos checked by position

# Lượt tìm theo nhóm/từ khoá (Khám phá, Planning Agent). Địa điểm OSM đổi theo ngày chứ không theo giờ, nên
# 6 giờ là "mới"; tới 24 giờ vẫn trả ngay bản đã có và làm mới ở nền (stale-while-revalidate), quá 24 giờ thì
# tìm lại rồi mới trả (quán đóng cửa, đổi tên không nằm trong kết quả quá một ngày).
SEARCH_FRESH_S = 6 * 3600
SEARCH_STALE_S = 24 * 3600
# Luôn tìm và lưu 20 địa điểm (mức tối đa API cho phép), rồi cắt theo limit: Khám phá (12) và lượt tìm 20 dùng
# chung một bản.
SEARCH_LIMIT = 20
# Khi Photon/Nominatim từ chối (thường gặp với IP máy chủ đám mây), pool cũ tới 7 ngày vẫn hơn báo lỗi: địa
# điểm OSM đổi chậm, và lịch trình có ghi chú rằng danh sách là bản đã lưu.
STALE_ON_ERROR_S = 7 * 24 * 3600
STALE_NOTE = "Nguồn bản đồ đang bận nên lịch trình dùng danh sách địa điểm đã lưu"
MEMORY_ENTRIES = 512
# Điểm đến không có thật: nhớ câu trả lời "không tìm thấy" 10 phút (±10%), để gõ lại hay bấm lại không gọi
# Photon/Nominatim lần nữa (chống xuyên cache). Ngắn, vì bản đồ OSM có thể được bổ sung.
MISSING_TTL_S = 10 * 60
# Dự báo thời tiết theo điểm đến + ngày đi/về: Open-Meteo cập nhật theo giờ, nên 30 phút (±10%) vẫn là "mới".
WEATHER_TTL_S = 30 * 60


def norm(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def place_key(destination):
    """"Huế", "Hue", " hue " -> "hue": one cache entry whatever the accents, case or spaces."""
    return plain(destination)


def spread(seconds, key):
    """seconds ±10%, the same for one key: entries saved together do not all expire together."""
    return seconds * (0.9 + 0.2 * (zlib.crc32(key.encode()) % 1000) / 1000)


def not_found_error():
    from app.tools.places.open_data_provider import DestinationNotFound

    return DestinationNotFound


def source_errors():
    """Map-source failures an older kept pool may stand in for (not bugs, not a destination that is wrong)."""
    from app.tools.places.open_data_provider import SourcesBusy

    return (SourcesBusy, TimeoutError)


def refresh_failed(job):
    if not job.cancelled() and job.exception() is not None:  # the old result stays in use until the next try
        logger.warning("place_cache refresh outcome=failed error_type=%s", type(job.exception()).__name__)


# Bộ nhớ đệm hai lớp: bộ nhớ của tiến trình (micro giây) trước, rồi cơ sở dữ liệu (sống qua khởi động lại,
# dùng chung giữa AWS và Render). Mỗi khoá chỉ một lượt tìm thật tại một thời điểm.
class CachingProvider:
    """Keeps place searches in memory and in the product database.

    The map lookups take seconds; a repeated search is answered from memory, else from the
    database (which survives restarts and is shared by both servers). A result where a source
    failed and a fallback filled in is not kept, so an outage does not leave a thin list.
    """

    def __init__(self, provider, store, name, ttl_s=PLACE_CACHE_TTL_S, fresh_s=SEARCH_FRESH_S,
                 stale_s=SEARCH_STALE_S):
        self.inner, self.store, self.name, self.ttl_s = provider, store, name, ttl_s
        self.fresh_s, self.stale_s = fresh_s, stale_s
        self.memory = OrderedDict()  # key -> (fetched_at epoch seconds, PlaceResult)
        self.running = {}  # key -> the one lookup in progress for it
        self.background = set()
        self.missing = {}  # place_key(destination) -> (expires at, monotonic clock; the error message)
        self.weather = {}  # destination + dates -> (expires at, monotonic clock; WeatherResult)

    def __getattr__(self, name):
        return getattr(self.inner, name)

    # Khoá lưu: tên nguồn + phiên bản + điểm đến đã bỏ dấu.
    def key(self, trip):
        return f"{self.name}:v{PLACE_CACHE_VERSION}:{place_key(trip.destination)}"

    def search_key(self, query):
        # The keyword keeps its accents: "phở" and "phố" are different searches.
        return f"{self.name}:v{PLACE_CACHE_VERSION}:q:" + "|".join([
            place_key(query.destination), query.category, norm(query.keyword), str(query.radius_m),
            query.location_id or ""])

    # --- destinations that do not exist --------------------------------------------------------------

    def check_missing(self, destination):
        hit = self.missing.get(place_key(destination))
        if hit is not None and hit[0] > time.monotonic():
            raise not_found_error()(hit[1])

    async def remember_missing(self, destination, lookup):
        try:
            return await lookup
        except not_found_error() as exc:
            if len(self.missing) > MEMORY_ENTRIES:
                self.missing.clear()
            self.missing[place_key(destination)] = (time.monotonic() + MISSING_TTL_S * random.uniform(0.9, 1.1), str(exc))
            raise

    # --- weather ----------------------------------------------------------------------------------------

    async def forecast(self, trip):
        key = f"{place_key(trip.destination)}|{trip.start_date}|{trip.end_date}"
        hit = self.weather.get(key)
        if hit is not None and hit[0] > time.monotonic():
            return hit[1]
        result = await self.inner.forecast(trip)
        if getattr(result, "days", None) or getattr(result, "typical", None):  # a failed lookup is not kept: the next plan tries again
            if len(self.weather) > MEMORY_ENTRIES:
                self.weather.clear()
            self.weather[key] = (time.monotonic() + spread(WEATHER_TTL_S, key), result)
        return result

    # --- the two layers ---------------------------------------------------------------------------------

    def keep(self, key, fetched_at, result):
        self.memory[key] = (fetched_at, result)
        self.memory.move_to_end(key)
        while len(self.memory) > MEMORY_ENTRIES:
            self.memory.popitem(last=False)

    async def stored(self, key, max_age):
        """((fetched_at, result), layer) from memory or the database; (None, layer) when missing or too old."""
        hit = self.memory.get(key)
        if hit is not None and time.time() - hit[0] <= max_age:
            self.memory.move_to_end(key)
            return hit, "memory"
        try:
            entry = await asyncio.to_thread(self.read, key, max_age)
        except Exception as exc:  # a broken cache must never break a search
            logger.warning("place_cache read outcome=failed error_type=%s", type(exc).__name__)
            return None, "error"
        if entry is None:
            return None, "miss"
        data, fetched_at = entry
        result = PlaceResult.model_validate(data)
        self.keep(key, fetched_at, result)
        return (fetched_at, result), "db"

    def read(self, key, max_age):
        if hasattr(self.store, "cached_entry"):
            entry = self.store.cached_entry(key)
            return entry if entry is not None and time.time() - entry[1] <= max_age else None
        data = self.store.cached_places(key, max_age)  # older stores: no age, so it counts as fresh
        return None if data is None else (data, time.time())

    async def save(self, key, result):
        self.keep(key, time.time(), result)
        try:
            await asyncio.to_thread(self.store.cache_places, key, result.model_dump(mode="json"))
        except Exception as exc:
            logger.warning("place_cache write outcome=failed error_type=%s", type(exc).__name__)

    async def once(self, key, fetch):
        """One real lookup per key at a time; callers arriving meanwhile share its result."""
        task = self.running.get(key)
        if task is None:
            task = asyncio.create_task(fetch())
            self.running[key] = task
            task.add_done_callback(lambda done: self.running.pop(key) if self.running.get(key) is done else None)
        return await asyncio.shield(task)

    def refresh_later(self, key, fetch):
        if key in self.running:
            return
        job = asyncio.create_task(self.once(key, fetch))
        self.background.add(job)
        job.add_done_callback(self.background.discard)
        job.add_done_callback(refresh_failed)

    def with_photos(self, result):
        """Photos found after the result was stored (they keep loading in the background) are added."""
        images = getattr(self.inner, "images", None)
        if not images or not hasattr(images, "from_cache"):
            return result
        places = images.from_cache(result.places)
        return result if places == result.places else result.model_copy(update={"places": places})

    # --- searches by group or keyword ----------------------------------------------------------------------

    async def search_places(self, query):
        started = time.perf_counter()
        key = self.search_key(query)
        full = query.model_copy(update={"limit": SEARCH_LIMIT})
        self.check_missing(query.destination)
        hit, layer = await self.stored(key, self.stale_s)
        if hit is not None:
            fetched_at, result = hit
            if time.time() - fetched_at > spread(self.fresh_s, key):
                self.refresh_later(key, lambda: self.fetch_search(key, full))
                layer += "+refresh"
        else:
            lookup = self.once(key, lambda: self.fetch_search(key, full))
            result, layer = await self.remember_missing(query.destination, lookup), "source"
        result = self.with_photos(result)
        logger.info("place_search cache=%s category=%s ms=%d", layer, query.category,
                    (time.perf_counter() - started) * 1000)
        return result.model_copy(update={"places": result.places[: query.limit]})

    async def fetch_search(self, key, query):
        from app.tools.places.open_data_provider import PARTIAL_NOTE

        result = await self.inner.search_places(query)
        if PARTIAL_NOTE not in result.warnings:  # a slow source left it short: not kept
            await self.save(key, result)
        return result

    # Làm nóng: tìm thật chỉ khi bản đã lưu không còn mới; chờ xong mới trả (mỗi lần một lượt).
    async def warm(self, query):
        key = self.search_key(query)
        hit, _ = await self.stored(key, self.fresh_s)
        if hit is None:
            await self.once(key, lambda: self.fetch_search(key, query.model_copy(update={"limit": SEARCH_LIMIT})))
        return hit is None

    async def warm_pool(self, trip):
        hit, _ = await self.stored(self.key(trip), self.ttl_s)
        if hit is None:
            await self.search(trip)
        return hit is None

    # --- the pool of one trip ------------------------------------------------------------------------------

    async def search(self, trip):
        started = time.perf_counter()
        key = self.key(trip)
        self.check_missing(trip.destination)
        hit, layer = await self.stored(key, self.ttl_s)
        if hit is not None:
            result = hit[1]
        else:
            try:
                lookup = self.once(key, lambda: self.fetch_pool(key, trip))
                result, layer = await self.remember_missing(trip.destination, lookup), "source"
            except source_errors():
                result = await self.last_pool(key)
                if result is None:
                    raise
                layer = "stale-on-error"
        logger.info("place_pool cache=%s ms=%d", layer, (time.perf_counter() - started) * 1000)
        return self.with_photos(result)

    async def fetch_pool(self, key, trip):
        # Providers that can tell a complete result from a fallback say so; others are trusted.
        # Chỉ lưu kết quả đầy đủ. Kết quả có nguồn lỗi (dùng nguồn dự phòng) không lưu, để sự cố không để
        # lại danh sách thiếu suốt một ngày.
        if hasattr(self.inner, "search_cacheable"):
            result, complete = await self.inner.search_cacheable(trip)
        else:
            result, complete = await self.inner.search(trip), True
        if complete:
            await self.save(key, result)
        elif result.places:  # e.g. Overpass landmarks missing: kept only for when the sources are down
            await self.save(key + ":partial", result)
        return result

    async def last_pool(self, key):
        """The newest kept pool for this city (complete first, else partial), with a note; None if none."""
        for k in (key, key + ":partial"):
            hit, _ = await self.stored(k, STALE_ON_ERROR_S)
            if hit is not None:
                fetched_at, result = hit
                hours = max(1, round((time.time() - fetched_at) / 3600))
                logger.warning("place_pool outcome=stale_on_error age_h=%d", hours)
                note = f"{STALE_NOTE} khoảng {hours} giờ trước."
                return result.model_copy(update={"warnings": [*result.warnings, note]})
        return None


# Thành phố được tìm nhiều (danh sách gợi ý của trang chủ/Khám phá) được làm nóng ở nền: khi khởi động rồi mỗi
# 5 giờ (trước khi bản 6 giờ hết mới). Mỗi lần một lượt tìm, nghỉ giữa các lượt, bỏ qua bản còn mới (máy chủ
# kia đã làm, hoặc vừa khởi động lại): không dồn tải lên Photon/Wikipedia.
WARM_CITIES = ("Huế", "Đà Nẵng", "Đà Lạt", "Hà Nội", "TP. Hồ Chí Minh", "Nha Trang", "Hội An", "Phú Quốc")
WARM_CATEGORIES = ("attraction", "restaurant", "hotel")
WARM_EVERY_S = 5 * 3600


async def warm_up(provider, cities=WARM_CITIES, delay_s=30, pause_s=3, every_s=WARM_EVERY_S, rounds=None):
    """Background task: keep the popular cities' searches and trip pools fresh. Never raises."""
    from datetime import date, timedelta

    from app.core.models import PlaceSearchRequest, TripRequest

    await asyncio.sleep(delay_s)  # after start-up: health checks and first visitors come first
    done = 0
    while rounds is None or done < rounds:
        started, fetched = time.perf_counter(), 0
        start = date.today() + timedelta(days=30)
        for city in cities:
            jobs = [provider.warm(PlaceSearchRequest(destination=city, category=c, limit=SEARCH_LIMIT))
                    for c in WARM_CATEGORIES]
            jobs.append(provider.warm_pool(TripRequest(destination=city, start_date=start,
                                                       end_date=start + timedelta(days=2), travelers=2,
                                                       budget_vnd=5_000_000, interests=[])))
            for job in jobs:  # one at a time
                try:
                    fetched += bool(await job)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("place_warmup city_index=%d outcome=failed error_type=%s", cities.index(city),
                                   type(exc).__name__)
                    fetched += 1
                if fetched:
                    await asyncio.sleep(pause_s)
        logger.info("place_warmup cities=%d fetched=%d ms=%d", len(cities), fetched,
                    (time.perf_counter() - started) * 1000)
        done += 1
        if rounds is None or done < rounds:
            await asyncio.sleep(every_s)


# Lọc địa điểm admin đã ẩn khỏi mọi kết quả: tìm kiếm, lịch trình, chat.
class HidingProvider:
    """Wraps a place provider so places an admin hid never reach searches, plans or the chat."""

    def __init__(self, provider, hidden_ids):
        self.inner, self.hidden_ids = provider, hidden_ids

    def __getattr__(self, name):
        return getattr(self.inner, name)

    # Lọc cả danh sách địa điểm lẫn nơi ở.
    async def filtered(self, result):
        hidden = await asyncio.to_thread(self.hidden_ids)
        if not hidden:
            return result
        update = {"places": [p for p in result.places if p.id not in hidden]}
        if getattr(result, "stays", None):
            update["stays"] = [p for p in result.stays if p.id not in hidden]
        return result.model_copy(update=update)

    async def search(self, trip):
        return await self.filtered(await self.inner.search(trip))

    async def search_places(self, query):
        return await self.filtered(await self.inner.search_places(query))
