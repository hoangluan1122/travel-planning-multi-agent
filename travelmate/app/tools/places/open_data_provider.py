"""Keyless live provider for the itinerary API.

Places come from Photon/OpenStreetMap around a GeoNames/Open-Meteo locality, weather
from the Open-Meteo forecast. No API key is needed; only the LLM planner needs one.
Coverage is community data, not an exhaustive or verified list, and the responses
say so.
"""

# Nguồn địa điểm miễn phí đang chạy trên Render (không cần khoá API). Một lần tìm cho một chuyến đi:
# 1. locate(): đổi tên điểm đến thành toạ độ (có thử bỏ chữ thừa và sửa lỗi gõ).
# 2. Photon: điểm tham quan và quán ăn quanh trung tâm; Photon lỗi thì tìm trên Nominatim (OpenStreetMap trực tiếp).
# 3. Overpass: di tích, lăng tẩm ở xa trung tâm hơn (chạy song song với bước 2).
# 4. Nơi ở gần đó, rồi ảnh cho tất cả, rồi giá vé từ bảng có nguồn.

import asyncio
import logging
import re
import time
import unicodedata
from datetime import date, timedelta

import httpx

from app.core.base import AgentError, UserError
from app.core.models import Context, PlaceResult, WeatherDay, WeatherResult
from app.tools.places.destination_names import cleaned, closest
from app.tools.places.geo_places import GeoPlaceService, LocalityChoiceRequired
from app.tools.places.osm_places import display_name
from app.tools.places.place_media import WikipediaImages, plain
from app.tools.places.same_place import drop_near_duplicates, same_place
from app.tools.places.search_quality import (
    ALTERNATIVES,
    MIN_RESULTS,
    POOL_QUOTA,
    RADIUS_TIERS,
    WATER_WORDS,
    destination_parts,
    expanded,
    key,
    km,
    nearest_first,
    ranked,
    with_distance,
)
from app.tools.places.vietnam_regions import load_catalog
from app.tools.prices.ticket_prices import apply_tickets
from app.tools.weather_history import WeatherHistory
from app.tools.weather_met import MetNorway

# Cảnh báo ghi nguồn OpenStreetMap (bắt buộc theo giấy phép ODbL).
logger = logging.getLogger(__name__)

SOURCE_NOTE = (
    "Địa điểm từ OpenStreetMap qua Photon (dữ liệu cộng đồng, ODbL); có thể thiếu hoặc cũ, "
    "chưa xác minh giờ mở cửa, giá hay tình trạng hoạt động."
)
KIND_LABELS = {"attraction": "tham quan", "restaurant": "ăn uống", "hotel": "lưu trú"}
# Kết quả xác định điểm đến được nhớ 10 phút (tìm địa điểm và thời tiết dùng chung).
LOCALITY_TTL_S = 600
# Hạn chờ cho cả một nhóm/từ khoá phụ (gồm thời gian xếp hàng tới Photon); mỗi lượt gọi riêng có hạn 3 giây
# (geo_places.PHOTON_TIMEOUT_S). Quá hạn thì trả phần đã có kèm ghi chú.
SOURCE_TIMEOUT_S = 8
# Một lượt tìm chờ ảnh tối đa chừng này giây; ảnh tìm chậm hơn vẫn được nạp tiếp ở nền cho lần xem sau.
SEARCH_PHOTO_WAIT_S = 2.5
PARTIAL_NOTE = "Một nguồn địa điểm trả lời chậm nên kết quả có thể chưa đủ; thử lại sau ít phút để xem thêm."


# Không có nơi nào ở Việt Nam khớp tên người dùng nhập.
class DestinationNotFound(UserError):
    """No place in Vietnam matches what the traveller typed."""


# Nguồn bản đồ hỏng hoặc quá chậm (không phải lỗi người dùng): lớp cache có thể trả danh sách đã lưu.
class SourcesBusy(UserError):
    """The map sources failed or timed out; the traveller's input was fine."""


# Người dùng ghi nhiều điểm đến trong một ô ("Huế và Đà Nẵng"): nhận ra từng nơi, đề nghị tạo chuyến riêng.
class SeveralDestinations(UserError):
    """Two or more real destinations in one field; one plan covers one destination for now."""

    def __init__(self, parts):
        self.parts = parts
        names = ", ".join(f"“{p}”" for p in parts)
        super().__init__(
            f"Đã nhận ra {len(parts)} điểm đến: {names}. TravelMate hiện lập mỗi lịch cho một điểm đến, chưa nối "
            f"nhiều chặng trong một chuyến. Hãy tạo {len(parts)} chuyến riêng, mỗi chuyến một nơi (ví dụ “{parts[0]}” "
            f"rồi “{parts[1]}”), và chia số ngày cho từng nơi.")


# Lower ranks first. Within a rank the source's distance order is kept, so landmarks beat
# the nearest park or statue without leaving the search radius.
# Thứ hạng loại điểm tham quan: số nhỏ là danh thắng mạnh hơn.
ATTRACTION_RANK = {
    "museum": 0, "castle": 0, "tomb": 0, "temple": 0, "archaeological_site": 1, "attraction": 1, "gallery": 1, "viewpoint": 1,
    "monument": 2, "zoo": 2, "theme_park": 2, "aquarium": 2, "beach": 2, "cave_entrance": 2,
    "peak": 2, "national_park": 2, "nature_reserve": 2, "memorial": 3, "park": 3,
}
MEAL_TYPES = {"restaurant", "food_court", "fast_food"}
# Photon gives no popularity signal (no wikidata, landmarks are plain nodes), so Vietnamese
# heritage words in the name stand in for "this is a sight", and generic centres rank later.
HERITAGE_WORDS = (
    "bảo tàng", "hoàng thành", "kinh thành", "tử cấm", "điện ", "lăng ", "chùa", "đền ", "đình ",
    "cung ", "thành cổ", "phố cổ", "nhà thờ", "tháp ", "hội quán", "di tích", "museum", "citadel",
    "pagoda", "temple", "tomb", "cathedral", "văn miếu", "quốc tử giám",
)
GENERIC_WORDS = ("trung tâm", "centre", "center", "nhà văn hóa")
# GeoNames/OSM locality kinds, most city-like first; anything else is a village or a sight.
CITY_CODES = ("PPLC", "PPLA", "OSM:city", "PPLA2", "OSM:town")


# Tên chỉ là mô tả chung, không ai tìm ra được chỗ đó theo tên ("Family home", "Nhà hàng").
GENERIC_NAMES = {
    "family home", "home", "my home", "house", "restaurant", "cafe", "coffee", "coffee shop", "food",
    "street food", "street food corner", "food court", "bar", "kitchen", "quan an", "nha hang", "quan ca phe",
    "ca phe", "quan com", "com binh dan",
}


# Ưu tiên thành phố/thị xã khi chọn giữa nhiều nơi trùng tên.
def city_rank(locality):
    code = locality.feature_code
    return CITY_CODES.index(code) if code in CITY_CODES else len(CITY_CODES)


# Bỏ bản ghi OSM có tên là ghi chú hoặc mẩu tên, không phải tên địa điểm.
def plausible_name(name):
    """Drop OSM records whose name is a note or a fragment, not a place name.

    Real names start with a capital letter or a digit ("3 Ngon"); notes such as
    "illegal entrance to palace, climb over" or fragments like "tan." do not.
    """
    name = name.strip()
    letters = sum(ch.isalpha() for ch in name)
    first = next((ch for ch in name if ch.isalnum()), "")
    return (4 <= letters and len(name) <= 70 and (first.isdigit() or first.isupper())
            and plain(name) not in GENERIC_NAMES)


def name_key(place):
    return " ".join(place.name.casefold().split())


# Bỏ tên rác và tên trùng.
def unique_plausible(places):
    seen, out = set(), []
    for place in places:
        key = name_key(place)
        if key in seen or not plausible_name(place.name):
            continue
        seen.add(key)
        out.append(place)
    return out


SIGHT_AREA_WORDS = ("khu du lịch", "danh thắng", "quần thể", "di tích", "văn miếu")


def sight_like(place):
    """A landmark-search hit tagged only building=yes counts when its name says it is a sight."""
    if place.types != ["building"]:
        return True
    name = place.name.casefold() + " "
    return any(word in name for word in SIGHT_AREA_WORDS + HERITAGE_WORDS)


# Danh thắng trước, tên có chữ di tích (lăng, chùa, đền...) trước, 'trung tâm' sau cùng.
def attraction_rank(place):
    """Lower is a stronger sight: kind, heritage words in the name, generic centres last."""
    name = place.name.casefold() + " "
    base = min(ATTRACTION_RANK.get(t, 2) for t in place.types or ["?"])
    if any(word in name for word in HERITAGE_WORDS):
        base -= 2
    if any(word in name for word in GENERIC_WORDS):
        base += 3  # a museum-tagged "centre" ranks with parks, after monuments
    return base


def rank_candidates(places, category):
    """Drop junk/duplicate names; for sights, landmarks first (stable within a rank)."""
    places = unique_plausible(places)
    return sorted(places, key=attraction_rank) if category == "attraction" else places


# Chọn điểm tham quan: danh thắng trước, nhưng không để một loại (ví dụ bảo tàng) chiếm hết danh sách; công
# viên có giới hạn riêng.
def pick_attractions(places, limit, max_parks, max_per_kind=5):
    """Landmarks first, but no single kind (e.g. museums) fills the whole list."""
    rank = attraction_rank
    out, counts = [], {}
    for place in sorted(unique_plausible(places), key=rank):
        kind = place.types[0] if place.types else "?"
        cap = max_parks if kind == "park" else max_per_kind
        if counts.get(kind, 0) >= cap:
            continue
        counts[kind] = counts.get(kind, 0) + 1
        out.append(place)
        if len(out) == limit:
            break
    return out


# Chọn quán ăn (bữa chính) và quán cà phê theo số lượng cho mỗi loại.
def pick_food(places, meals, cafes):
    places = unique_plausible(places)
    meal = [p for p in places if MEAL_TYPES & set(p.types)][:meals]
    cafe = [p for p in places if "cafe" in p.types and p not in meal][:cafes]
    return meal + cafe


# Có cùng các hàm như các nguồn khác: search(trip), forecast(trip), search_places(query); agent không cần
# biết đang dùng nguồn nào.
class OpenDataProvider:
    """Implements search(trip), forecast(trip) and search_places(query) like the other providers."""

    def __init__(
        self, geo=None, weather=None, radius_m=5000, attractions=15, meals=12, cafes=4, max_parks=2,
        heritage_radius_m=15000, heritage=8, stays=5, images=None, history=None, backup_weather=None,
        contact="",
    ):
        self.geo = geo or GeoPlaceService()
        self.weather = weather  # a WeatherSpecialist; created lazily
        self.radius_m = radius_m
        self.heritage_radius_m, self.heritage = heritage_radius_m, heritage
        self.stay_limit = stays
        # Tối thiểu mỗi nhóm trong pool, không quá số lượng nguồn này được cấu hình để trả.
        self.quota = {"sights": min(POOL_QUOTA["sights"], attractions + heritage),
                      "food": min(POOL_QUOTA["food"], meals + cafes), "stays": min(POOL_QUOTA["stays"], stays)}
        self.images = images if images is not None else WikipediaImages()
        # Sights when Photon is down (it often is: a free public server); False turns it off.
        # Past years' weather for trip days beyond the 16-day forecast; False turns it off.
        self.history = history if history is not None else WeatherHistory()
        # Forecast from MET Norway when Open-Meteo fails (it limits shared cloud IPs); False turns it off.
        # contact: the site's public address, which MET asks every request to carry.
        self.backup_weather = backup_weather if backup_weather is not None else MetNorway(contact)
        self.pickers = {
            "attraction": lambda found: pick_attractions(found, attractions, max_parks),
            "restaurant": lambda found: pick_food(found, meals, cafes),
        }
        self._localities = {}
        self._lock = asyncio.Lock()

    # Có khoá (lock) để nhiều yêu cầu cùng lúc không tra cùng một tên nhiều lần.
    async def locate(self, destination):
        """Resolve a destination to one locality, picking the top match when ambiguous.

        A name the map search does not know is tried again without extra words ("Hạ Long Bay")
        and then as the well-known destination it is almost spelled as ("Đà Lạtt"). Errors are
        UserErrors written for the traveller: not found (what to change), or the map is busy.
        """
        key = destination.casefold().strip()
        async with self._lock:
            cached = self._localities.get(key)
            if cached and time.monotonic() - cached[0] < LOCALITY_TTL_S:
                return cached[1], list(cached[2])
            try:
                location, notes = await self.resolve_destination(destination)
            except UserError:
                raise
            except (AgentError, TimeoutError) as exc:  # the map sources are down or too slow
                raise SourcesBusy(f"Máy chủ bản đồ đang bận nên chưa tìm được “{destination}”. "
                                "Vui lòng thử lại sau ít phút.") from exc
            self._localities[key] = (time.monotonic(), location, notes)
            return location, list(notes)

    # Thử lần lượt: tên gốc -> tên bỏ chữ thừa -> tên nổi tiếng gần giống.
    async def resolve_destination(self, destination):
        """(locality, notes) for what the traveller typed, trying the second guesses in order."""
        try:
            return await self.resolve_one(destination)
        except DestinationNotFound:
            pass
        await self.refuse_several(destination)
        shorter = cleaned(destination)
        if shorter:
            try:
                return await self.resolve_one(shorter)
            except DestinationNotFound:
                pass
        guess = closest(shorter or destination)
        if guess:
            try:
                location, notes = await self.resolve_one(guess)
            except DestinationNotFound:
                pass
            else:
                note = f"Không tìm thấy “{destination}”; đang dùng “{guess}”. Sửa lại nếu đây không phải nơi bạn muốn."
                return location, [note, *notes]
        raise DestinationNotFound(
            f"Không tìm thấy địa danh “{destination}” ở Việt Nam. Kiểm tra lại chính tả, hoặc ghi tên thành phố "
            "hay tỉnh, ví dụ “Đà Lạt”, “Hạ Long”. TravelMate hiện chỉ lập lịch cho điểm đến trong Việt Nam."
        )

    # "Huế và Đà Nẵng": mỗi phần là một địa danh thật thì báo rõ (không báo "không tìm thấy"); không thì thôi.
    async def refuse_several(self, destination):
        parts = destination_parts(destination)
        if not parts:
            return
        for part in parts:
            try:
                await self.resolve_one(part)
            except (UserError, AgentError, TimeoutError):
                return
        raise SeveralDestinations(parts)

    # Tên khớp nhiều nơi thì chọn nơi phù hợp nhất và ghi chú cho người dùng.
    async def resolve_one(self, destination):
        try:
            return await self.geo.resolve(destination, None, "nearby"), []
        except LocalityChoiceRequired as exc:
            location, note = await self.pick_locality(destination, exc.choices)
            return location, [note]

    # Chọn giữa nhiều nơi trùng tên; với tên tỉnh thì lấy thành phố của tỉnh đó.
    async def pick_locality(self, destination, choices):
        """Choose among ambiguous matches: for a province name, its city, never a namesake village.

        "Ninh Bình" matches villages in Đà Nẵng and Khánh Hòa while the provincial city is now
        named Hoa Lư, so the first match would put the search in the wrong province.
        """
        catalog = load_catalog()
        regions = [r for r in catalog.matches(destination) if not r["historical"]]
        if len(regions) == 1:
            region = regions[0]
            inside = sorted(
                (p for p in choices if catalog.contains(region["id"], p.longitude, p.latitude)), key=city_rank
            )
            if not inside or city_rank(inside[0]) == len(CITY_CODES):
                try:
                    seat = await self.geo.province_seat(destination)
                except (AgentError, TimeoutError):
                    seat = None
                if seat is not None:
                    return seat, (
                        f"“{destination}” là tên tỉnh; đang tìm quanh {seat.name}, {region['label']}. "
                        "Ghi rõ thành phố/xã nếu bạn muốn nơi khác trong tỉnh."
                    )
            if inside:
                choices = inside + [p for p in choices if p not in inside]
        if not choices:
            raise DestinationNotFound(f"Không tìm thấy địa danh “{destination}” ở Việt Nam")
        location = choices[0]
        where = ", ".join(part for part in [location.name, location.admin1] if part)
        return location, (
            f"“{destination}” khớp {len(choices)} địa danh; đang dùng {where}. "
            "Ghi rõ tỉnh/thành nếu đây không phải nơi bạn muốn."
        )

    # Kết quả tìm cho một chuyến đi (bỏ cờ 'đầy đủ').
    async def search(self, trip):
        result, _ = await self.search_cacheable(trip)
        return result

    # Trả thêm cờ 'đầy đủ' để bộ nhớ đệm biết có nên lưu không.
    async def search_cacheable(self, trip):
        """(PlaceResult, complete): complete is False when a source failed and a fallback filled in,
        so a degraded list is not kept for a day (main.CachingProvider)."""
        location, warnings = await self.locate(trip.destination)
        # Overpass is another server: its (often slow) landmark query runs while Photon answers.
        landmarks = asyncio.create_task(self.landmarks(location, self.heritage_radius_m)) if self.heritage else None
        try:
            return await self._search(trip, location, warnings, landmarks)
        finally:
            if landmarks is not None and not landmarks.done():
                landmarks.cancel()

    # Phần thân của việc tìm, theo các bước ở đầu file. Các nhóm chạy song song, mỗi nhóm có hạn chờ riêng.
    async def _search(self, trip, location, warnings, landmarks):
        # Live OpenStreetMap only (Photon, else Nominatim): no Wikipedia list of sights, which brought back
        # places that had closed or changed. A source that fails is reported, not papered over.
        async def group(category, pick):
            found, _, _ = await asyncio.wait_for(self.geo.discover(location, category, self.radius_m), SOURCE_TIMEOUT_S)
            return pick(found)

        # Nearby stays (Photon) are fetched while the other groups and heritage sites load; then photos for all.
        stays_task = asyncio.create_task(self.stays(location))
        places, failures = [], 0
        try:
            for got in await asyncio.gather(*(group(c, p) for c, p in self.pickers.items()), return_exceptions=True):
                if isinstance(got, (AgentError, TimeoutError)):
                    failures += 1
                elif isinstance(got, BaseException):
                    raise got
                else:
                    places.extend(got)
            places.extend(await self.heritage_sites(location, places, landmarks))
        finally:
            stays = await stays_task
        places, stays = await self.fill_quota(location, places, stays)
        places = drop_near_duplicates(with_distance(places, location.latitude, location.longitude))
        stays = drop_near_duplicates(with_distance(stays, location.latitude, location.longitude))
        places = await self.with_vietnamese_names(places)
        if self.images:  # one pass for both: photos load concurrently within one time budget
            enriched = await self.images.enrich(places + stays)
            places, stays = enriched[:len(places)], enriched[len(places):]
        places = apply_tickets(places, trip.destination)
        if failures == len(self.pickers):
            raise SourcesBusy("Nguồn địa điểm không phản hồi. Vui lòng thử lại sau ít phút.")
        if failures:
            warnings.append("Một nhóm địa điểm không tải được; danh sách có thể thiếu.")
        if not places:
            warnings.append(f"Không thấy địa điểm trong bán kính {self.radius_m // 1000} km quanh trung tâm.")
        warnings += self.thin_notes(trip.destination, places, stays)
        result = PlaceResult(places=places, warnings=warnings + [SOURCE_NOTE], stays=stays)
        landmarks_ok = landmarks is None or (landmarks.done() and landmarks.result() is not None)
        return result, bool(places) and not failures and landmarks_ok

    # Mỗi nhóm (tham quan, ăn uống, lưu trú) dưới mức tối thiểu thì tìm lại trong bán kính rộng hơn theo bậc;
    # địa điểm mới ở ngoài bán kính gốc được đánh dấu "lân cận".
    async def fill_quota(self, location, places, stays):
        """Groups below POOL_QUOTA get the same search in RADIUS_TIERS, one tier at a time, new places 'lân cận'."""
        def food(place):
            return bool((MEAL_TYPES | {"cafe"}) & set(place.types))

        def short(name):
            have = stays if name == "stays" else [p for p in places if food(p) == (name == "food")]
            return self.quota[name] - len(have)

        async def widen(name, category):
            added = []
            for radius in RADIUS_TIERS:
                need = short(name) - len(added)
                if need <= 0:
                    break
                try:
                    found, _, _ = await asyncio.wait_for(self.geo.discover(location, category, radius), SOURCE_TIMEOUT_S)
                except (AgentError, TimeoutError):
                    break
                taken = places + stays + added
                fresh = [p for p in unique_plausible(found) if not any(p.id == t.id or same_place(p, t) for t in taken)]
                if name == "sights":
                    fresh = pick_attractions(fresh, need, max_parks=2)
                elif name == "food":
                    fresh = [p for p in fresh if food(p)][:need]
                else:
                    fresh = fresh[:need]
                added += with_distance(fresh, location.latitude, location.longitude, nearby_beyond=self.radius_m)
            return added

        names = {"sights": "attraction", "food": "restaurant", "stays": "hotel"}
        wanted = [n for n in names if short(n) > 0]
        found = await asyncio.gather(*(widen(n, names[n]) for n in wanted))
        for name, added in zip(wanted, found):
            if name == "stays":
                stays = stays + added
            else:
                places = places + added
        return places, stays

    # Nhóm nào vẫn dưới mức tối thiểu sau khi nới bán kính thì nói rõ số thật, không bịa thêm.
    def thin_notes(self, destination, places, stays):
        food = sum(bool((MEAL_TYPES | {"cafe"}) & set(p.types)) for p in places)
        have = {"sights": len(places) - food, "food": food, "stays": len(stays)}
        labels = {"sights": "tham quan", "food": "ăn uống", "stays": "lưu trú"}
        thin = [f"{labels[n]} {have[n]}/{self.quota[n]}" for n in labels if have[n] < self.quota[n]]
        if not thin:
            return []
        return [f"Dữ liệu bản đồ quanh {destination} còn ít ({', '.join(thin)}) dù đã mở rộng tới "
                f"{km(RADIUS_TIERS[-1])}; địa điểm ghi “lân cận” ở xa trung tâm hơn."]

    # Photon chỉ trả tên mặc định (tiếng Anh, hoặc tiếng Việt thiếu dấu như "Hùng Vuong inn"); OSM có name:vi thì
    # dùng tên đó. Không có thì giữ nguyên, không đoán dấu.
    async def with_vietnamese_names(self, places):
        """Places from OSM get its name:vi when it has one and differs; never invented."""
        osm_ids = [p.id for p in places if p.id.startswith("osm:")]
        lookup = getattr(self.geo, "vietnamese_names", None)
        if not osm_ids or lookup is None:
            return places
        try:
            names = await lookup(osm_ids)
        except Exception:  # optional: Overpass is often busy; the names just stay as they were
            return places
        def better(place, vi):  # an English/unaccented name, or the same words with their accents
            return vi != place.name and (place.name.isascii() or plain(vi) == plain(place.name))

        return [p.model_copy(update={"name": display_name(names[p.id])}) if p.id in names and better(p, names[p.id])
                else p for p in places]

    # Nơi ở gần đó: chỉ tên và vị trí, không có giá phòng.
    async def stays(self, location):
        """Nearby accommodation from OSM: names and locations only, no nightly prices."""
        if not self.stay_limit:
            return []
        try:
            found, _, _ = await asyncio.wait_for(self.geo.discover(location, "hotel", self.radius_m), SOURCE_TIMEOUT_S)
        except (AgentError, TimeoutError):
            return []
        return unique_plausible(found)[: self.stay_limit]

    # Lăng tẩm, đền chùa cổ thường nằm xa trung tâm: tìm trong bán kính rộng hơn.
    async def heritage_sites(self, location, already, pending=None):
        """Royal tombs and historic temples often lie outside the city-centre radius.

        pending: the landmark lookup already started by search(), to await instead of a new one.
        """
        if not self.heritage:
            return []
        # Heritage-listed landmarks (Văn Miếu – Quốc Tử Giám) come first: Photon cannot find
        # them by tag. Both lookups are optional extras; the main lists stand on their own.
        try:
            found, _, _ = await self.geo.discover(location, "heritage", self.heritage_radius_m)
        except (AgentError, TimeoutError):
            found = []
        landmarks = (await pending if pending is not None else await self.landmarks(location, self.heritage_radius_m)) or []
        taken = {name_key(p) for p in already}
        landmarks = [p for p in unique_plausible(landmarks) if name_key(p) not in taken]
        taken |= {name_key(p) for p in landmarks}
        fresh = [p for p in unique_plausible(found) if name_key(p) not in taken]
        # Named sites ("Lăng Tự Đức") before unnamed-looking ones; distance order within each.
        fresh.sort(key=lambda p: not any(w in p.name.casefold() + " " for w in HERITAGE_WORDS))
        return (landmarks[: (self.heritage + 1) // 2] + fresh)[: self.heritage]

    # Danh thắng từ Overpass; Overpass lỗi thì trả None (nó chỉ bổ sung cho Photon, không bắt buộc).
    async def landmarks(self, location, radius_m, keyword=""):
        """Overpass landmarks, or None when that source is down (it only adds to Photon)."""
        try:
            return await self.geo.landmarks(location, radius_m, keyword)
        except (AgentError, TimeoutError):
            return None

    # Tìm theo từ khoá (trang Khám phá, chat, Planning Agent). Photon tìm mờ nên kết quả được lọc lại theo
    # tên, có xét dấu tiếng Việt. Từ khoá được mở rộng bằng từ đồng nghĩa; ít kết quả thì nới bán kính theo bậc.
    async def search_places(self, query, other_kinds=True):
        """other_kinds: a keyword that finds nothing of the chosen kind is tried on the other kinds, since the
        words say what the traveller wants ("cà phê" picked under sights is a café)."""
        location, warnings = await self.locate(query.destination)
        keyword = query.keyword.strip()
        # The other-kinds retry looks for the keyword alone: its synonyms were for the kind asked for.
        terms = expanded(keyword) if other_kinds else expanded(keyword)[:1]
        # A keyword for a sight is already looked for in the heritage radius (landmarks lie outside the centre).
        base = max(query.radius_m, self.heritage_radius_m) if keyword and query.category == "attraction" \
            else query.radius_m
        partial = []
        found = await self.find(location, query, query.radius_m, terms, partial)
        widest = None
        # The other-kinds retry below stays in the radius asked for: "biển" under hotels 25 km away is no answer.
        for radius in (r for r in RADIUS_TIERS if r > query.radius_m and other_kinds):
            if len(found) >= min(query.limit, MIN_RESULTS):
                break
            more = await self.find(location, query, radius, terms, partial, wide=True)
            found += [p for p in more if not any(p.id == f.id or same_place(p, f) for f in found)]
            widest = radius
        found = drop_near_duplicates(with_distance(found, location.latitude, location.longitude, nearby_beyond=base))
        found = ranked(found, terms)[: query.limit]
        if keyword and not found and other_kinds:
            for kind in ("restaurant", "attraction", "hotel"):
                if kind == query.category:
                    continue
                try:
                    other = await self.search_places(query.model_copy(update={"category": kind}), other_kinds=False)
                except (AgentError, TimeoutError):
                    continue
                if other.places:
                    note = (f"Không có địa điểm loại “{KIND_LABELS[query.category]}” khớp “{keyword}”; "
                            f"đây là kết quả loại “{KIND_LABELS[kind]}”.")
                    return other.model_copy(update={"warnings": [note] + other.warnings})
        alternatives = []
        if keyword and not found and other_kinds:
            similar = ", ".join(f"“{t}”" for t in terms[1:5])
            warnings.append(f"Không có dữ liệu cho “{keyword}” tại {query.destination}"
                            + (f" (đã tìm cả {similar})" if similar else "")
                            + f" trong {km(widest or base)} quanh trung tâm. Dưới đây là gợi ý gần nhất thay thế.")
            alternatives = await self.alternatives(location, keyword, max(base, RADIUS_TIERS[0]))
        elif widest and any(p.nearby for p in found):
            warnings.append(f"Ít kết quả trong {km(base)} quanh trung tâm nên đã mở rộng tới {km(widest)}; "
                            "địa điểm ghi “lân cận” ở xa trung tâm hơn.")
        # Places found for a stated wish ("mì Quảng") are often the ones a plan leads with: give them photos too.
        # A search waits SEARCH_PHOTO_WAIT_S for photos; the rest keep loading and reach the next view (cache).
        found = await self.images.enrich(found, wait_s=SEARCH_PHOTO_WAIT_S) if self.images else found
        return PlaceResult(places=found, warnings=warnings + partial + [SOURCE_NOTE], alternatives=alternatives)

    # Một lượt tìm trong một bán kính: từ khoá chính, các từ đồng nghĩa (song song), danh sách gần đó và danh
    # thắng khớp tên. Nguồn phụ quá hạn chờ thì bỏ qua và ghi chú (partial), không treo cả lượt.
    # Photon công cộng chỉ nhận khoảng 1 lượt/giây, nên mỗi lượt gọi đều tốn thời gian: không gọi từ đồng nghĩa
    # chứa sẵn từ khoá ("bãi biển" đã ra khi tìm "biển"); bậc nới rộng (wide) chỉ tìm lại từ khoá và từ tiếng Anh.
    async def find(self, location, query, radius, terms, partial, wide=False):
        async def optional(coro):
            try:
                return await asyncio.wait_for(coro, SOURCE_TIMEOUT_S)
            except TimeoutError:
                if PARTIAL_NOTE not in partial:
                    partial.append(PARTIAL_NOTE)
                return None
            except AgentError:
                return None

        found, _, _ = await asyncio.wait_for(
            self.geo.discover(location, query.category, radius, query.keyword), SOURCE_TIMEOUT_S)
        keyword = query.keyword.strip()
        if keyword:
            # Photon also returns loose fuzzy hits ("chùa" → "Phan Bội Châu"): keep only places whose
            # name contains the keyword (accents aside; keyword_filter checks accents below).
            found = [p for p in found if keyword_matches(p, keyword) or loosely_named(p, keyword)]
            english = KEYWORD_ENGLISH.get(" ".join(words(keyword)))
            synonyms = [t for t in dict.fromkeys([*terms[1:], *([english] if english else [])])
                        if words(keyword) != words(t)[-len(words(keyword)):] and (not wide or t.isascii())]

            def matches(place, term):  # English names are matched loosely; other synonyms with their accents
                return keyword_matches(place, term) or (term.isascii() and loosely_named(place, term))

            # OSM names are often English ("Vegetarian restaurant") or use another word ("Bãi biển" for "biển").
            hits = await asyncio.gather(*(optional(self.geo.discover(location, query.category, radius, t))
                                          for t in synonyms))
            for term, hit in zip(synonyms, hits):
                found += [p for p in (hit[0] if hit else []) if matches(p, term)]
            # Photon's keyword search returns few, fuzzy hits; also match the keyword against the
            # nearby list (and historic sites for sights) by name or type, accents included.
            extra = []
            lists = [] if wide else [(query.category, radius)] + (
                [("heritage", max(radius, self.heritage_radius_m))] if query.category == "attraction" else [])
            for got in await asyncio.gather(*(optional(self.geo.discover(location, c, r)) for c, r in lists)):
                nearby = got[0] if got else []
                extra += [p for p in nearby if any(keyword_matches(p, t) for t in terms)]
            if query.category == "attraction" and not wide:
                # A keyword usually names one landmark, and landmarks often lie outside the
                # default 3 km (Ngũ Hành Sơn ~8 km, Tràng An ~6 km from the centre).
                wide = max(radius, self.heritage_radius_m)
                landmarks, named = await asyncio.gather(
                    self.landmarks(location, wide, keyword),
                    optional(self.geo.discover(location, "landmark", wide, keyword)))
                named = [p for p in (named[0] if named else []) if loosely_named(p, keyword) and sight_like(p)]
                # The site itself before its gate building or a namesake park (distance order kept).
                landmarks = (landmarks or []) + sorted(named, key=attraction_rank)
                ids = set()
                landmarks = [p for p in landmarks if p.id not in ids and not ids.add(p.id)]
                found = landmarks + [p for p in found if p.id not in ids]
            seen = set()
            found = [p for p in found + extra if p.id not in seen and not seen.add(p.id)]
            found = keyword_filter(found, query.keyword)
        return unique_plausible(found)

    # Không có kết quả cho từ khoá: tối thiểu ALTERNATIVES gợi ý gần nhất cùng nhóm, mỗi gợi ý ghi lý do và
    # khoảng cách. Không có biển thì cảnh sông nước (sông, hồ, đầm phá, điểm ngắm cảnh) trước, rồi điểm tham quan.
    async def alternatives(self, location, keyword, radius):
        kinds = ([("water", "cảnh sông nước gần nhất")] if key(keyword) in WATER_WORDS else []) + [
            ("attraction", "điểm tham quan gần trung tâm"), ("heritage", "di tích gần đó")]
        out = []
        for kind, why in kinds:
            if len(out) >= ALTERNATIVES:
                break
            try:
                found, _, _ = await asyncio.wait_for(self.geo.discover(location, kind, radius), SOURCE_TIMEOUT_S)
            except (AgentError, TimeoutError):
                continue
            found = with_distance(unique_plausible(found), location.latitude, location.longitude)
            for place in nearest_first(found):
                if len(out) >= ALTERNATIVES + 3:
                    break
                if not any(place.id == o.id or same_place(place, o) for o in out):
                    out.append(place.model_copy(update={
                        "rank_note": f"{why} thay cho “{keyword}”, cách trung tâm {km(place.distance_m)}"}))
        return out

    # Dự báo thời tiết cho từng ngày của chuyến đi: Open-Meteo; lỗi thì MET Norway; ngày quá xa thì thời
    # tiết cùng kỳ các năm trước (chỉ để tham khảo).
    async def forecast(self, trip):
        from app.specialists.weather import WeatherRequest, WeatherSpecialist

        location, _ = await self.locate(trip.destination)
        weather = self.weather or WeatherSpecialist()
        requested = [trip.start_date + timedelta(days=i) for i in range((trip.end_date - trip.start_date).days + 1)]
        try:
            report = await weather.run(
                WeatherRequest(
                    latitude=location.latitude,
                    longitude=location.longitude,
                    start_date=trip.start_date,
                    end_date=trip.end_date,
                ),
                Context(),
            )
        except (AgentError, TimeoutError) as exc:
            # Keep why (HTTP status, timeout) in the log: a shared server IP being limited looks like this.
            logger.warning("weather source=open-meteo outcome=failed error_type=%s detail=%s", type(exc).__name__,
                           str(exc)[:120])
            if not self.backup_weather:
                raise
            return await self.backup_forecast(location, requested)
        days = [WeatherDay(date=d.date, weather_code=d.weather_code, rain_chance=d.precipitation_probability,
                           temp_min_c=rounded(d.temp_min_c), temp_max_c=rounded(d.temp_max_c))
                for d in report.days if d.weather_code is not None]
        # "not_flagged" is the specialist's own label, not something to show travellers.
        warnings = [w for w in report.warnings if "not_flagged" not in w]
        for d in report.days:
            if d.outdoor_risk == "elevated":
                chance = f" ({d.precipitation_probability}% khả năng mưa)" if d.precipitation_probability is not None else ""
                warnings.append(f"{d.date.isoformat()}: thời tiết có thể không thuận cho hoạt động ngoài trời{chance}.")
        typical, note = await self.past_years(location, report.missing_dates, horizon_days=15, source="Open-Meteo",
                                              horizon="16 ngày")
        warnings += note
        return WeatherResult(days=days, warnings=warnings + ["Thời tiết: dự báo Open-Meteo."], typical=typical)

    async def backup_forecast(self, location, requested):
        """Forecast from MET Norway after Open-Meteo failed; raises when both are down."""
        try:
            met = await self.backup_weather.daily(location.latitude, location.longitude)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            logger.warning("weather source=met-norway outcome=failed error_type=%s", type(exc).__name__)
            raise AgentError("Both weather sources failed") from exc
        found = [met[d] for d in requested if d in met]
        days = [WeatherDay(date=d.date, weather_code=d.weather_code, temp_min_c=rounded(d.temp_min_c),
                           temp_max_c=rounded(d.temp_max_c)) for d in found]
        warnings = ["Nguồn MET Norway (Viện Khí tượng Na Uy), vì Open-Meteo không trả lời. Dự báo có thể thay đổi; "
                    "không phải cảnh báo thời tiết chính thức."]
        for d in found:
            if d.elevated:
                rain = f" (tới {d.rain_mm:g} mm mưa trong 6 giờ)" if d.rain_mm else ""
                warnings.append(f"{d.date.isoformat()}: thời tiết có thể không thuận cho hoạt động ngoài trời{rain}.")
        missing = [d for d in requested if d not in met]
        typical, note = await self.past_years(location, missing, horizon_days=8, source="MET Norway",
                                              horizon="khoảng 10 ngày")
        return WeatherResult(days=days, warnings=warnings + note + ["Thời tiết: dự báo MET Norway."], typical=typical)

    async def past_years(self, location, missing, horizon_days, source, horizon):
        """(typical weather, notes) for days without a forecast: past years' weather, and why there is none."""
        if not missing:
            return [], []
        typical = await self.history.typical(location.latitude, location.longitude, missing) if self.history else []
        dates = ", ".join(day.strftime("%d/%m") for day in missing)
        reason = f" ({source} chỉ dự báo {horizon} tới)" if min(missing) > date.today() + timedelta(days=horizon_days) else ""
        note = " Lịch hiện thời tiết cùng kỳ các năm trước để tham khảo, không phải dự báo." if typical else ""
        return typical, [f"Chưa có dự báo cho {dates}{reason}.{note}"]


def rounded(value):
    return round(value) if value is not None else None


# Các từ của một chuỗi, viết thường.
def words(text):
    return re.findall(r"\w+", unicodedata.normalize("NFC", text.casefold()))


# Keywords that name a kind of place rather than words in its name.
KEYWORD_TYPES = {
    "lăng": {"tomb"}, "lăng tẩm": {"tomb"}, "tomb": {"tomb"}, "mộ": {"tomb"},
    "chùa": {"temple", "place_of_worship", "buddhist"}, "đền": {"temple"}, "temple": {"temple"},
    "pagoda": {"temple", "buddhist"}, "bảo tàng": {"museum"}, "museum": {"museum"},
    "chay": {"vegetarian", "vegan"}, "vegetarian": {"vegetarian", "vegan"}, "vegan": {"vegan"},
    "hải sản": {"seafood"}, "seafood": {"seafood"}, "biển": {"beach"}, "beach": {"beach"},
    "công viên": {"park"}, "park": {"park"}, "cà phê": {"cafe"}, "cafe": {"cafe"}, "chợ": {"marketplace"},
}


KEYWORD_ENGLISH = {"chay": "vegetarian", "đồ chay": "vegetarian", "hải sản": "seafood", "lăng": "tomb",
                   "chùa": "pagoda", "bảo tàng": "museum", "chợ": "market", "biển": "beach"}


# Tên chứa đúng từ khoá (cùng dấu), hoặc loại địa điểm đúng là thứ từ khoá nói tới.
def keyword_matches(place, keyword):
    """Name contains the keyword with the same accents, or the place's type is what the keyword names."""
    wanted = words(keyword)
    name = words(place.name)
    if wanted and any(name[i:i + len(wanted)] == wanted for i in range(len(name))):
        return True
    kinds = KEYWORD_TYPES.get(" ".join(wanted), set())
    return bool(kinds & {t.casefold() for t in place.types})


# Tên chứa các từ của từ khoá, bỏ qua dấu.
def loosely_named(place, keyword):
    """The keyword's words appear in the name, ignoring accents ("pho" in "Phở Quân", not in "Phong")."""
    wanted = [plain(w) for w in words(keyword)]
    name = [plain(w) for w in words(place.name)]
    return bool(wanted) and any(name[i:i + len(wanted)] == wanted for i in range(len(name)))


# Bỏ kết quả chỉ khớp khi bỏ dấu ('phở' không khớp 'phố').
def keyword_filter(places, keyword):
    """Drop fuzzy matches that only agree once diacritics are removed.

    Photon ignores Vietnamese diacritics, so "lăng" (tomb) also finds "Làng" (village) and
    "chay" (vegetarian) finds "cháy" (burnt). A place whose name contains the keyword only
    in such a different-diacritics form is dropped when the keyword itself has diacritics, or
    when other places match it exactly. Places matched through other fields are kept.
    """
    wanted = words(keyword)
    if not wanted:
        return places
    plain_wanted = [plain(w) for w in wanted]

    def exact(place):
        name = words(place.name)
        return any(name[i:i + len(wanted)] == wanted for i in range(len(name)))

    def conflict(place):
        name = words(place.name)
        flat = [plain(w) for w in name]
        fuzzy = any(flat[i:i + len(wanted)] == plain_wanted for i in range(len(flat)))
        return fuzzy and not exact(place)

    has_marks = any(w != plain(w) for w in wanted)
    if has_marks or any(exact(p) for p in places):
        return [p for p in places if not conflict(p)]
    return places
