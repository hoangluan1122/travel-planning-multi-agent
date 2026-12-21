"""What makes a place search full and fair: synonyms, distance, a ranking with its reasons, alternatives.

Used by the open-data provider (Explore, the planner's targeted searches, the trip pool) and the
recommendation agent. No network here: only rules over places already found.
"""

# Mở rộng từ khoá bằng từ đồng nghĩa, ghi khoảng cách, chấm điểm xếp hạng kèm lý do, nhận ra nhiều điểm đến.

import math
import re
import unicodedata

from app.tools.places.osm_places import distance_m

# Bán kính nới dần khi ít kết quả (mét). Kết quả ngoài bán kính gốc được đánh dấu "lân cận".
RADIUS_TIERS = (15_000, 30_000)
# Dưới số này thì nới bán kính (tìm theo từ khoá) và báo "ít kết quả".
MIN_RESULTS = 5
# Pool cho một chuyến: tối thiểu mỗi nhóm trước khi xếp hạng chung (tham quan, ăn uống, lưu trú).
POOL_QUOTA = {"sights": 15, "food": 10, "stays": 5}
ALTERNATIVES = 5

# Từ đồng nghĩa (tiếng Việt + tiếng Anh) cho từ khoá/sở thích thường gặp. Khoá viết có dấu; chỉ thêm khoá
# không dấu khi đọc được một cách ("bai bien"), không thêm "lang" (làng hay lăng?) hay "bien" (biên hay biển?).
_SEA = ["biển", "bãi biển", "beach", "bờ biển", "đảo", "vịnh"]
_FOOD = ["ẩm thực", "quán ăn", "nhà hàng", "đặc sản", "chợ đêm", "cà phê", "restaurant"]
_NATURE = ["thiên nhiên", "công viên", "thác", "hồ", "núi", "park", "waterfall", "lake"]
_HISTORY = ["di tích", "lăng", "chùa", "đền", "bảo tàng", "museum", "temple", "pagoda"]
SYNONYMS = {
    "biển": _SEA, "bãi biển": _SEA, "beach": _SEA, "bai bien": _SEA, "bờ biển": _SEA,
    "ẩm thực": _FOOD, "ăn uống": _FOOD, "am thuc": _FOOD, "an uong": _FOOD, "đặc sản": ["đặc sản", *_FOOD],
    "cà phê": ["cà phê", "cafe", "coffee"], "ca phe": ["cà phê", "cafe", "coffee"], "cafe": ["cà phê", "cafe", "coffee"],
    "chay": ["chay", "đồ chay", "vegetarian", "vegan"], "đồ chay": ["đồ chay", "chay", "vegetarian", "vegan"],
    "hải sản": ["hải sản", "seafood"], "hai san": ["hải sản", "seafood"], "seafood": ["hải sản", "seafood"],
    "chợ": ["chợ", "chợ đêm", "market", "night market"], "chợ đêm": ["chợ đêm", "chợ", "night market", "market"],
    "cho dem": ["chợ đêm", "chợ", "night market", "market"],
    "thiên nhiên": _NATURE, "thien nhien": _NATURE, "nature": _NATURE,
    "lịch sử": _HISTORY, "lich su": _HISTORY, "văn hóa": _HISTORY, "văn hoá": _HISTORY, "di tích": _HISTORY,
    "chùa": ["chùa", "pagoda", "temple"], "lăng": ["lăng", "lăng tẩm", "tomb"], "lăng tẩm": ["lăng tẩm", "lăng", "tomb"],
    "bảo tàng": ["bảo tàng", "museum"], "bao tang": ["bảo tàng", "museum"], "museum": ["bảo tàng", "museum"],
}
# Không có kết quả cho các từ này thì gợi ý cảnh sông nước gần nhất (sông, hồ, đầm phá, điểm ngắm cảnh).
WATER_WORDS = set(_SEA)


def key(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def expanded(keyword):
    """The keyword first, then its synonyms; a keyword without an entry stands alone."""
    first = key(keyword)
    return list(dict.fromkeys([first, *SYNONYMS.get(first, ())])) if first else []


def km(meters):
    return f"{meters / 1000:.1f}".replace(".", ",") + " km"


def with_distance(places, latitude, longitude, nearby_beyond=None):
    """Places with their distance from the centre; past nearby_beyond (metres) they are marked "lân cận"."""
    out = []
    for place in places:
        meters = round(distance_m((latitude, longitude), (place.latitude, place.longitude)))
        update = {"distance_m": meters}
        if nearby_beyond is not None and meters > nearby_beyond:
            update["nearby"] = True
        out.append(place.model_copy(update=update))
    return out


VAGUE_TYPES = {"building", "yes", "attraction", "?"}


def score(place, terms=()):
    """(score, reasons): match with the wish first, then rating, a clear Vietnamese record, distance.

    Junk names (notes, "Family home") get -100 so they sink to the end, with the reason said.
    """
    # Imported here: open_data_provider imports this module.
    from app.tools.places.open_data_provider import (
        KEYWORD_TYPES,
        MEAL_TYPES,
        SIGHT_AREA_WORDS,
        attraction_rank,
        keyword_matches,
        plausible_name,
        words,
    )

    points, reasons = 0.0, []
    name = words(place.name)
    # The keyword by name or kind; a synonym only by name ("Nhà hàng …" for "ẩm thực", not every café).
    matched = [t for i, t in enumerate(terms) if (keyword_matches(place, t) if i == 0 else
                                                   any(name[j:j + len(words(t))] == words(t) for j in range(len(name))))]
    kinds = KEYWORD_TYPES.get(key(terms[0]), set()) if terms else set()  # the keyword's own kind, not a synonym's
    if kinds & {t.casefold() for t in place.types}:
        points += 13  # the kind asked for (a beach for "biển"), above a name that only contains the word
        reasons.append(f"đúng loại “{terms[0]}”")
    elif matched:
        points += 10 if matched[0] == terms[0] else 7
        reasons.append(f"khớp “{matched[0]}”")
    if place.rating is not None and (place.rating_count or 0) >= 5:
        points += place.rating - 3  # 1★ -2 … 5★ +2
        reasons.append(f"{place.rating:g}★ ({place.rating_count} đánh giá)")
    types = set(place.types or ["?"])
    if not types & (MEAL_TYPES | {"cafe", "hotel", "hostel", "guest_house", "resort", "motel", "camp_site"}):
        points += max(0, 3 - attraction_rank(place)) * 0.5  # landmarks (tombs, citadels, museums) first
        if any(word in place.name.casefold() for word in SIGHT_AREA_WORDS):
            points += 1  # "Khu du lịch … Tràng An", the site itself, before a namesake park or its gate
    if not place.name.isascii():
        points += 0.5
        reasons.append("có tên tiếng Việt")
    if not types <= VAGUE_TYPES:
        points += 0.5
    if place.distance_m is not None:
        points -= min(1.0, place.distance_m / 10_000)
        reasons.append(("lân cận, " if place.nearby else "") + f"cách trung tâm {km(place.distance_m)}")
    if place.nearby:
        points -= 2
    if not plausible_name(place.name):
        points -= 100
        reasons = ["tên chung chung hoặc không phải tên địa điểm, xếp cuối"]
    return points, reasons


def ranked(places, terms=()):
    """Highest score first (stable on ties), each place with the reasons in rank_note."""
    scored = [(score(p, terms), i, p) for i, p in enumerate(places)]
    scored.sort(key=lambda item: (-item[0][0], item[1]))
    return [p.model_copy(update={"rank_note": "; ".join(reasons)[:300] or None}) for (_, reasons), _, p in scored]


SEPARATORS = re.compile(r"\s+(?:và|and|với|rồi|đến|tới|->|→)\s+|\s*[,;&+/]\s*|\s+-\s+", re.IGNORECASE)


def destination_parts(destination):
    """'Huế và Đà Nẵng' -> ['Huế', 'Đà Nẵng']; one name -> [] (nothing to split)."""
    parts = [p.strip() for p in SEPARATORS.split(destination) if p and p.strip()]
    return parts if 2 <= len(parts) <= 5 and all(len(p) >= 2 for p in parts) else []


def nearest_first(places):
    return sorted(places, key=lambda p: p.distance_m if p.distance_m is not None else math.inf)
