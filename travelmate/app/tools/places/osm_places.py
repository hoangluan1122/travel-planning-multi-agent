"""Bounded Vietnam locality/POI lookup from OSM, not a complete places directory.

The public Overpass default is for modest local research only. Configure a managed
or self-hosted endpoint for a deployed application. No public Nominatim dependency.
"""

# Tìm địa danh và địa điểm qua Overpass (OpenStreetMap), có giới hạn. Dùng bởi bàn thử chuyên gia và các
# script đánh giá; trang web chính dùng geo_places.py.

import asyncio
import json
import math
import re
import time
import unicodedata
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.core.base import AgentError, BaseAgent
from app.core.models import Place, PlaceResult, PlaceSearchRequest
from app.tools.places.place_locations import (
    LocationCandidate,
    LocationChoiceRequired,
    LocationQuery,
    LocationResult,
    PlaceDiscoveryResult,
)

ATTRIBUTION = "© OpenStreetMap contributors — ODbL, https://www.openstreetmap.org/copyright"
PREFIX = '[out:json][timeout:15][maxsize:16777216];area["ISO3166-1"="VN"]["admin_level"="2"]->.vn;'
CATEGORIES = {
    "hotel": '["tourism"~"^(hotel|hostel|guest_house|motel|resort)$"]',
    "restaurant": '["amenity"~"^(restaurant|food_court)$"]',
    "attraction": '["tourism"~"^(attraction|museum|viewpoint|zoo|theme_park|gallery)$"]',
}


# Tên hiện cho người dùng: ưu tiên tên tiếng Việt (name:vi) nếu OSM có, và đổi tên VIẾT HOA TOÀN BỘ
# ("COM TAM DAN DA") thành dạng dễ đọc ("Com Tam Dan Da").
# Cụm từ không dấu chỉ có một cách đọc trong tên quán/điểm ở Việt Nam. Từ đứng một mình như "Lang" (Làng hay
# Lăng?) hay "Hue" (Huế hay Huệ?) thì không đoán: giữ nguyên.
ACCENTED_PHRASES = {
    "com tam": "Cơm Tấm", "com ga": "Cơm Gà", "com hen": "Cơm Hến", "quan com": "Quán Cơm", "bun bo hue": "Bún Bò Huế",
    "bun bo": "Bún Bò", "bun cha ca": "Bún Chả Cá", "bun cha": "Bún Chả", "banh mi": "Bánh Mì", "banh xeo": "Bánh Xèo",
    "banh cuon": "Bánh Cuốn", "mi quang": "Mì Quảng", "pho bo": "Phở Bò", "hai san": "Hải Sản",
    "lau & nuong": "Lẩu & Nướng", "lau nuong": "Lẩu Nướng", "ca phe": "Cà Phê", "caphe": "Cà Phê",
    "nha hang": "Nhà Hàng", "quan an": "Quán Ăn", "lang bich hoa": "Làng Bích Họa", "ha noi": "Hà Nội",
    "da nang": "Đà Nẵng", "hoi an": "Hội An", "sai gon": "Sài Gòn", "da lat": "Đà Lạt", "phuong nam": "Phương Nam",
    "dan da": "Dân Dã", "lien hoa": "Liên Hoa", "hung vuong inn": "Hùng Vương Inn", "hung vuong": "Hùng Vương",
    "vinpearl hue": "Vinpearl Huế",
    # Biển và danh thắng hay gặp tên tiếng Anh/không dấu khi nguồn không có name:vi.
    "my khe": "Mỹ Khê", "son tra": "Sơn Trà", "non nuoc": "Non Nước", "ngu hanh son": "Ngũ Hành Sơn",
    "thuan an": "Thuận An", "cua dai": "Cửa Đại",
    "le ba dang": "Lê Bá Đảng", "nha trang": "Nha Trang", "vung tau": "Vũng Tàu", "phu quoc": "Phú Quốc",
}
# Lăng vua ở Huế, tên viết đúng như bảng giá vé có nguồn (app/data/ticket_prices.json): tên hai chữ chỉ có một cách
# đọc. "Lang" đi kèm tên vua là "Lăng" (lăng tẩm), không phải "Làng".
ROYAL_TOMBS = {"khai dinh": "Khải Định", "tu duc": "Tự Đức", "minh mang": "Minh Mạng", "thieu tri": "Thiệu Trị",
               "dong khanh": "Đồng Khánh", "gia long": "Gia Long"}
ACCENTED_PHRASES |= {"dai noi": "Đại Nội"} | {k: v for k, v in ROYAL_TOMBS.items() if k != "gia long"} | {
    f"lang {k}": f"Lăng {v}" for k, v in ROYAL_TOMBS.items()}
# Tên riêng đã biết mà nguồn ghi sai dấu (không chỉ thiếu dấu): sửa cả khi các từ đã mang dấu khác.
KNOWN_NAMES = {"diem phung thi": "Điềm Phùng Thị"}
CANONICAL = {**ACCENTED_PHRASES, **KNOWN_NAMES}
# Các từ phải cách nhau ("Saigon" trong "Hotel Saigon Morin" là thương hiệu, không phải "sai gon").
PHRASE_PATTERN = re.compile(r"(?<![a-z0-9])(?:" + "|".join(r"\s+".join(map(re.escape, k.split()))
                                                          for k in sorted(CANONICAL, key=len, reverse=True))
                            + r")(?![a-z0-9])")


def folded(text):
    """Lowercase without accents, one character per character of text, so match positions line up."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFD", ch.lower().replace("đ", "d"))
        out.append("".join(c for c in base if not unicodedata.combining(c))[:1] or ch)
    return "".join(out)


def word_fits(word, canonical):
    """A word may take the canonical accents if it has none yet, or already has exactly them."""
    return folded(word) == word.lower() or word.casefold() == canonical.casefold()


def accented(name):
    """Known phrases with their accents, wherever they are written without (or, for KNOWN_NAMES, with wrong) accents.

    Idempotent: a phrase already written with its accents is left as the source wrote it, case included. A word
    with other accents ("Quận" where the table says "Quán") stops the phrase: that is another name.
    """
    name = unicodedata.normalize("NFC", name)
    out, last = [], 0
    for match in PHRASE_PATTERN.finditer(folded(name)):
        key = " ".join(match.group(0).split())
        canonical, span = CANONICAL[key], name[match.start():match.end()]
        if span.casefold() == canonical.casefold():
            continue
        words, wanted = span.split(), canonical.split()
        unaccented = folded(span) == span.lower()  # "CaPhe": one word written for two
        if key in KNOWN_NAMES or unaccented or (len(words) == len(wanted) and all(map(word_fits, words, wanted))):
            out += [name[last:match.start()], canonical]
            last = match.end()
    return "".join(out) + name[last:]


# "My Khe Beach Park" -> "Bãi biển Mỹ Khê": chỉ khi phần tên riêng đã biết dấu (không thì giữ tên tiếng Anh,
# không đoán "Chợ Han").
ENGLISH_KINDS = [(re.compile(r"^(.+?)\s+beach(?:\s+park)?$", re.I), "Bãi biển {}"),
                 (re.compile(r"^(.+?)\s+museum$", re.I), "Bảo tàng {}"),
                 (re.compile(r"^(.+?)\s+art\s+(?:foundation|center|centre)$", re.I), "Trung tâm Nghệ thuật {}"),
                 (re.compile(r"^(.+?)\s+pagoda$", re.I), "Chùa {}"), (re.compile(r"^(.+?)\s+peninsula$", re.I), "Bán đảo {}"),
                 (re.compile(r"^(.+?)\s+market$", re.I), "Chợ {}")]


def display_name(name, tags=None):
    """The name to show: OSM's Vietnamese name when tagged, ALL-CAPS names in title case, known phrases accented,
    and "<Vietnamese name> Beach/Museum/…" said in Vietnamese."""
    vi = (tags or {}).get("name:vi")
    name = (vi if isinstance(vi, str) and vi.strip() else name).strip()
    if name.isupper() and len(name.split()) > 1:
        name = " ".join(w.capitalize() for w in name.split())
    name = accented(name)
    for pattern, vietnamese in ENGLISH_KINDS:
        if (m := pattern.match(name)) and not m.group(1).isascii():
            return vietnamese.format(m.group(1))
    return name


# Viết thường, bỏ dấu (kể cả chữ Đ).
def normalized(value):
    # GeoNames also uses Latin eth (Ð/ð) for Vietnamese Đ in some names.
    value = unicodedata.normalize("NFD", value.casefold().replace("đ", "d").replace("ð", "d"))
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Mn").split())


# Chuỗi an toàn để đưa vào câu truy vấn Overpass.
def ql_string(value):
    return json.dumps(value, ensure_ascii=False)


def aliases(destination):
    # A tiny explicit alias table, not inferred administrative/geographic equivalence.
    key = normalized(destination).replace(" ", "")
    if key == "sapa":
        return ["Sa Pa", "Sapa"]
    if key == "danang":
        return ["Đà Nẵng", "Da Nang"]
    return [destination.strip()]


def distance_m(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, math.radians(b[1] - a[1])
    x = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(x)))


# Thông tin thêm của một nơi ở, chỉ từ tag OSM có thật: hạng sao (stars=3, 3S), wifi (internet_access), xe lăn
# (wheelchair) và khu vực của địa chỉ (phường/quận do Photon ghi). Tag thiếu hoặc lạ thì bỏ, không đoán.
def stay_tags(tags, area=None):
    out = {}
    stars = re.fullmatch(r"\s*(\d(?:\.5)?)\s*S?\s*", str(tags.get("stars") or ""), re.IGNORECASE)
    if stars and 0 < float(stars.group(1)) <= 7:
        out["stars"] = float(stars.group(1))
    access = str(tags.get("internet_access") or "").lower()
    if access in {"wlan", "wifi", "yes"}:
        out["wifi"] = True
    elif access == "no":
        out["wifi"] = False
    if tags.get("wheelchair") in {"yes", "limited", "no"}:
        out["wheelchair"] = tags["wheelchair"]
    if isinstance(area, str) and area.strip():
        out["area"] = area.strip()
    return out


# Chỉ nhận địa chỉ web http(s) hợp lệ.
def safe_web_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        return None
    url = urlsplit(value)
    if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password:
        return None
    return value


def address_from(tags):
    parts = [
        tags.get(key)
        for key in ("addr:housenumber", "addr:street", "addr:suburb", "addr:city", "addr:province")
    ]
    return ", ".join(dict.fromkeys(p for p in parts if isinstance(p, str) and p.strip()))


# Nguồn OSM: tìm địa danh, tìm địa điểm, xem chi tiết.
class OSMPlaceProvider:
    def __init__(
        self,
        endpoint="https://overpass-api.de/api/interpreter",
        *,
        transport=None,
        cache_ttl=600,
        min_interval=1.0,
    ):
        url = urlsplit(endpoint)
        if url.scheme not in {"https", "http"} or not url.hostname:
            raise ValueError("Invalid server-configured Overpass endpoint")
        if not 0 < cache_ttl <= 3600 or min_interval < 0:
            raise ValueError("Invalid provider cache/rate settings")
        self.endpoint, self.transport = endpoint, transport
        self.cache_ttl, self.min_interval = cache_ttl, min_interval
        self._lock = asyncio.Lock()
        self._cache = {}
        self._last_request = 0.0
        self._cooldown_until = 0.0

    async def _query(self, query):
        # One in-flight query per provider instance; same-query cache coalesces callers.
        async with self._lock:
            now = time.monotonic()
            self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
            if query in self._cache:
                _, payload, fetched = self._cache[query]
                return payload, fetched
            if now < self._cooldown_until:
                raise AgentError("Provider cooldown active; try later")
            delay = self.min_interval - (now - self._last_request)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last_request = time.monotonic()
            try:
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=22,
                    headers={"User-Agent": "TravelMate-Graduation/0.1 (local research)"},
                ) as client:
                    response = await client.post(self.endpoint, data={"data": query})
                    if response.status_code in {429, 406}:
                        self._cooldown_until = time.monotonic() + 30
                    response.raise_for_status()
                if len(response.content) > 3_000_000:
                    raise ValueError("Provider response too large")
                payload = response.json()
                if not isinstance(payload, dict) or payload.get("remark"):
                    raise ValueError("Overpass reported partial results/error")
                elements = payload["elements"]
                if not isinstance(elements, list) or len(elements) > 101:
                    raise ValueError("Invalid element collection")
            except httpx.TimeoutException:
                raise TimeoutError("OpenStreetMap query timed out") from None
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                raise AgentError("OpenStreetMap provider unavailable or invalid response") from None
            fetched = datetime.now(UTC)
            if len(self._cache) >= 128:
                self._cache.pop(next(iter(self._cache)))
            self._cache[query] = (time.monotonic() + self.cache_ttl, elements, fetched)
            return elements, fetched

    async def resolve_locations(self, destination):
        if not 2 <= len(destination.strip()) <= 200:
            raise ValueError("Invalid destination length")
        pattern = "^(" + "|".join(re.escape(name) for name in aliases(destination)) + ")$"
        selects = "".join(
            f'node["place"~"^(city|town|village|suburb)$"][{ql_string(tag)}~{ql_string(pattern)},i](area.vn);'
            for tag in ["name", "name:vi", "name:en"]
        )
        raw, _ = await self._query(PREFIX + "(" + selects + ");out body 11;")
        candidates = {}
        for item in raw:
            try:
                tags = item["tags"]
                if item["type"] != "node" or type(item["id"]) is not int or item["id"] <= 0:
                    raise ValueError("Bad locality identity")
                if tags.get("place") not in {"city", "town", "village", "suburb"}:
                    continue
                candidate = LocationCandidate(
                    id=f"osm:node/{item['id']}",
                    name=display_name(tags["name"], tags),
                    latitude=item["lat"],
                    longitude=item["lon"],
                    locality_type=tags["place"],
                    address=address_from(tags),
                    source_url=f"https://www.openstreetmap.org/node/{item['id']}",
                )
                candidates[candidate.id] = candidate
            except (KeyError, TypeError, ValueError):
                continue
        if raw and not candidates:
            raise AgentError("Locality records have no usable coordinates")
        return list(candidates.values())[:10]

    async def search_places(self, query):
        locations = await self.resolve_locations(query.destination)
        if query.location_id:
            matches = [p for p in locations if p.id == query.location_id]
        else:
            matches = locations if len(locations) == 1 else []
        if len(matches) != 1:
            raise LocationChoiceRequired(locations, "Chọn địa danh cụ thể; không tự chọn kết quả đầu tiên.")
        location = matches[0]
        region = f"(area.vn)(around:{query.radius_m},{location.latitude},{location.longitude})"
        raw, fetched = await self._query(
            PREFIX + f"nwr{CATEGORIES[query.category]}{region};out body center 101;"
        )
        places, seen, fingerprints = [], set(), set()
        usable = 0
        warnings = [
            ATTRIBUTION,
            "Dữ liệu cộng đồng có thể thiếu hoặc cũ; không xác nhận phòng trống, giá hoặc giờ mở cửa.",
            "Tìm trong bán kính quanh tâm địa danh đã chọn, không đại diện toàn bộ tỉnh.",
        ]
        if len(raw) >= 101:
            warnings.append(
                "Đã chạm giới hạn ứng viên; kết quả không phải danh sách đầy đủ hoặc gần nhất toàn khu vực."
            )
        for item in raw[:100]:
            try:
                place = self._place(item, fetched)
                usable += 1
                if place.id in seen:
                    continue
                seen.add(place.id)
                if (
                    distance_m((location.latitude, location.longitude), (place.latitude, place.longitude))
                    > query.radius_m
                ):
                    continue
                keyword = normalized(query.keyword.strip())
                haystack = normalized(f"{place.name} {place.address} " + " ".join(place.types))
                if keyword and keyword not in haystack:
                    continue
                fingerprint = (
                    normalized(place.name),
                    normalized(place.address),
                    round(place.latitude, 5),
                    round(place.longitude, 5),
                )
                if fingerprint in fingerprints:
                    warnings.append("Đã gộp bản ghi trùng tên/địa chỉ và gần như cùng tọa độ.")
                    continue
                fingerprints.add(fingerprint)
                places.append(place)
            except (ValueError, KeyError, TypeError):
                warnings.append("Bỏ qua bản ghi thiếu tên/tọa độ hoặc không hợp lệ.")
        if raw and not usable:
            raise AgentError("Place provider returned no valid records")
        places.sort(
            key=lambda p: (
                distance_m((location.latitude, location.longitude), (p.latitude, p.longitude)),
                p.id,
            )
        )
        if not places:
            warnings.append(
                "Không có ứng viên phù hợp trong dữ liệu nguồn; không chứng minh ngoài thực tế không có."
            )
        return PlaceResult(places=places[: query.limit], warnings=list(dict.fromkeys(warnings)))

    def _place(self, item, fetched):
        kind, identity = item["type"], item["id"]
        if kind not in {"node", "way", "relation"} or type(identity) is not int or identity <= 0:
            raise ValueError("Bad OSM identity")
        tags = item["tags"]
        if not isinstance(tags, dict):
            raise ValueError("Invalid tags")
        coordinates = item if kind == "node" else item["center"]
        source = f"https://www.openstreetmap.org/{kind}/{identity}"
        image_ref = tags.get("image") or tags.get("wikimedia_commons")
        website = safe_web_url(tags.get("website") or tags.get("contact:website"))
        fields = {"name": source, "latitude": source, "longitude": source}
        if address_from(tags):
            fields["address"] = source
        if tags.get("opening_hours"):
            fields["opening_hours_raw"] = source
        if website:
            fields["website_url"] = source
        if image_ref:
            fields["image_reference"] = source
        return Place(
            id=f"osm:{kind}/{identity}",
            name=display_name(tags["name"], tags),
            address=address_from(tags),
            latitude=coordinates["lat"],
            longitude=coordinates["lon"],
            source="openstreetmap",
            source_url=source,
            attribution=ATTRIBUTION,
            fetched_at=fetched,
            coordinate_kind="point" if kind == "node" else "geometry_center",
            opening_hours_raw=tags.get("opening_hours"),
            website_url=website,
            image_reference=image_ref,
            field_sources=fields,
            types=[str(tags[key]) for key in ["tourism", "amenity", "cuisine"] if tags.get(key)],
        )

    async def get_details(self, place_id):
        match = re.fullmatch(r"osm:(node|way|relation)/([1-9][0-9]{0,19})", place_id)
        if not match:
            raise AgentError("Invalid OSM place ID")
        kind, identity = match.groups()
        raw, fetched = await self._query(PREFIX + f"{kind}({identity})(area.vn);out body center 1;")
        if len(raw) != 1:
            raise AgentError("Place not found in the Vietnam data scope")
        try:
            result = self._place(raw[0], fetched)
            if result.id != place_id:
                raise ValueError("Identity mismatch")
            return result
        except (KeyError, TypeError, ValueError, ValidationError):
            raise AgentError("Invalid place details") from None


# Bọc việc tìm địa danh thành agent.
class OSMLocationTool(BaseAgent[LocationQuery, LocationResult]):
    name, input_schema, output_schema = "osm_locations", LocationQuery, LocationResult

    def __init__(self, provider):
        self.provider = provider

    async def execute(self, data, context):
        return LocationResult(
            candidates=await self.provider.resolve_locations(data.destination),
            warnings=[
                ATTRIBUTION,
                "Chỉ tìm city/town/village/suburb; không tự chọn tỉnh hoặc địa danh đầu tiên.",
            ],
        )


# Bọc việc tìm địa điểm thành agent.
class OSMSearchTool(BaseAgent[PlaceSearchRequest, PlaceDiscoveryResult]):
    name, input_schema, output_schema = "osm_places", PlaceSearchRequest, PlaceDiscoveryResult

    def __init__(self, provider):
        self.provider = provider

    async def execute(self, data, context):
        try:
            result = await self.provider.search_places(data)
        except LocationChoiceRequired as exc:
            return PlaceDiscoveryResult(
                status="needs_location", location_options=exc.candidates, warnings=[ATTRIBUTION, exc.reason]
            )
        return PlaceDiscoveryResult(
            status="candidates" if result.places else "no_results",
            places=result.places,
            warnings=result.warnings,
        )
