"""Wrappers around a place provider: a one-day cache, and hiding places an admin removed.

Both forward everything else to the provider they wrap, so agents use them like the
provider itself: `HidingProvider(CachingProvider(OpenDataProvider(), store, "open_data"), ...)`.
"""

# Hai lớp bọc quanh nguồn địa điểm. __getattr__ chuyển mọi thuộc tính khác sang nguồn bên trong, nên các
# agent dùng lớp bọc y như dùng nguồn gốc.

import asyncio
import logging
import unicodedata

from app.core.models import PlaceResult

logger = logging.getLogger(__name__)

# Kết quả tìm địa điểm được dùng lại trong 24 giờ.
PLACE_CACHE_TTL_S = 24 * 3600
# Bump when what a place search returns changes (e.g. photos), so cached results are not reused.
# Tăng số này khi đổi dữ liệu trả về để bỏ qua kết quả cũ đã lưu.
PLACE_CACHE_VERSION = 7  # 7: pool quotas, distances, near-duplicates merged, ranking notes; 6: known phrases accented, generic names dropped; 5: OSM name:vi for every OSM place; 4: 12 restaurants and 4 cafes (a 3-day trip needs 9 meals); 3: live OSM only (no Wikipedia list), closed places dropped, photos checked by position


# Lượt tìm theo từ khoá (trang Khám phá, các lượt tìm của Planning Agent) được dùng lại trong 6 giờ.
SEARCH_CACHE_TTL_S = 6 * 3600


def norm(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


# Bộ nhớ đệm: lần tạo lịch thứ hai cho cùng thành phố bỏ qua ~15 giây tra bản đồ.
class CachingProvider:
    """Keeps a complete place search per destination for a day, in the product database.

    The map lookups take ~15 s of every plan; a second plan for the same city reuses them.
    A result where a source failed and a fallback filled in is not kept, so an outage does
    not leave a thin list for a day. The database is the cache so it survives the free
    server going to sleep.
    """

    def __init__(self, provider, store, name, ttl_s=PLACE_CACHE_TTL_S):
        self.inner, self.store, self.name, self.ttl_s = provider, store, name, ttl_s

    def __getattr__(self, name):
        return getattr(self.inner, name)

    # Khoá lưu: tên nguồn + phiên bản + điểm đến đã chuẩn hoá.
    def key(self, trip):
        # "Đà Nẵng", "đà nẵng" and " Đà  Nẵng " share one entry.
        destination = " ".join(unicodedata.normalize("NFC", trip.destination).casefold().split())
        return f"{self.name}:v{PLACE_CACHE_VERSION}:{destination}"

    # Cùng điểm đến + danh mục + từ khoá + bán kính + số lượng thì dùng lại; kết quả thiếu vì một nguồn chậm
    # (ghi chú PARTIAL_NOTE) không được lưu.
    async def search_places(self, query):
        from app.tools.places.open_data_provider import PARTIAL_NOTE

        key = f"{self.name}:v{PLACE_CACHE_VERSION}:q:" + "|".join([
            norm(query.destination), query.category, norm(query.keyword), str(query.radius_m), str(query.limit),
            query.location_id or ""])
        try:
            cached = await asyncio.to_thread(self.store.cached_places, key, SEARCH_CACHE_TTL_S)
            if cached is not None:
                return PlaceResult.model_validate(cached)
        except Exception as exc:  # a broken cache must never break a search
            logger.warning("place_cache read outcome=failed error_type=%s", type(exc).__name__)
        result = await self.inner.search_places(query)
        if PARTIAL_NOTE not in result.warnings:
            try:
                await asyncio.to_thread(self.store.cache_places, key, result.model_dump(mode="json"))
            except Exception as exc:
                logger.warning("place_cache write outcome=failed error_type=%s", type(exc).__name__)
        return result

    async def search(self, trip):
        key = self.key(trip)
        try:
            # Cơ sở dữ liệu là thao tác chặn, chạy ở luồng riêng để không chặn máy chủ.
            cached = await asyncio.to_thread(self.store.cached_places, key, self.ttl_s)
            if cached is not None:
                return PlaceResult.model_validate(cached)
        except Exception as exc:  # a broken cache must never break planning
            logger.warning("place_cache read outcome=failed error_type=%s", type(exc).__name__)
        # Providers that can tell a complete result from a fallback say so; others are trusted.
        # Chỉ lưu kết quả đầy đủ. Kết quả có nguồn lỗi (dùng nguồn dự phòng) không lưu, để sự cố không để
        # lại danh sách thiếu suốt một ngày.
        if hasattr(self.inner, "search_cacheable"):
            result, complete = await self.inner.search_cacheable(trip)
        else:
            result, complete = await self.inner.search(trip), True
        if complete:
            try:
                await asyncio.to_thread(self.store.cache_places, key, result.model_dump(mode="json"))
            except Exception as exc:
                logger.warning("place_cache write outcome=failed error_type=%s", type(exc).__name__)
        return result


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
