"""Edits to the itinerary being discussed in the chat, done in code (no model call).

"thêm bữa tối ngày 2", "bỏ bữa sáng", "đổi bữa trưa ngày 1", "thêm Chùa Thiên Mụ vào ngày 3", "bỏ Đại Nội",
"đổi Đại Nội sang Lăng Tự Đức ngày 2". Only the named day (or place) changes; every other activity keeps its
place and time. A new place must come from the plan's places or a real search result whose name matches.
"""

# Sửa lịch đang bàn trong chat bằng code: chỉ đổi đúng phần được yêu cầu, địa điểm mới phải có trong dữ liệu thật.

import re

from app.agents.budget import BudgetAgent
from app.agents.rule_scheduler import MEAL_FRAMES, kind_of, moved_to_gap
from app.agents.self_check import review_draft
from app.core.models import (
    Activity,
    BudgetInput,
    Context,
    PlaceResult,
    PlaceSearchRequest,
    SelfCheckReport,
    SelfCheckRound,
)
from app.tools.places.place_media import plain

MEALS = {"trua": 0, "toi": 1, "sang": 2}  # index into MEAL_FRAMES
MEAL_NAMES = {0: "bữa trưa", 1: "bữa tối", 2: "bữa sáng"}
VERB = r"(thêm|bổ sung|bỏ|xoá|xóa|đổi|thay)"
MEAL_EDIT = re.compile(VERB + r"\s+(?:một\s+)?(?:bữa|ăn)\s*(sáng|trưa|tối)", re.I)
DAY_PART = r"(?:\s+(?:ở|vào|trong|cho|của|khỏi)?\s*(?:ngày\s*\d{1,2}|ngày\s+(?:đầu|cuối))).*$"
ADD = re.compile(r"(?:thêm|bổ sung)\s+(.+?)(?:\s+(?:vào|cho|trong))?\s+(?:ngày\s*\d{1,2}|ngày\s+(?:đầu|cuối))", re.I)
REPLACE = re.compile(r"(?:đổi|thay)\s+(.+?)\s+(?:thành|sang|bằng)\s+(.+?)(?:" + DAY_PART + r"|\s*(?:giúp|nhé|nha|đi)\b.*$|$)", re.I)
REMOVE = re.compile(r"(?:bỏ|xoá|xóa)\s+(.+?)(?:" + DAY_PART + r"|\s*(?:giúp|nhé|nha|đi)\b.*$|$)", re.I)
DAY = re.compile(r"ngày\s*(\d{1,2})|ngày\s+(đầu|cuối)", re.I)
CHEAPER = re.compile(r"rẻ hơn|tiết kiệm hơn|(?:bớt|giảm)\s+(?:chi phí|tiền)|đỡ tốn", re.I)
# "đi 4 người thì sao" changes the trip; "nếu đi 4 người thì sao" stays a what-if for the cost advisor.
PEOPLE = re.compile(r"^(?!.*\bnếu\b).*?\b(?:đi|cho|thành)\s+(\d{1,2})\s+người", re.I)
CAFE = re.compile(r"^(?:một\s+)?(?:quán\s+)?(?:cà phê|cafe|cafè|coffee)(?:\s+(sáng|chiều))?$", re.I)
FILLER = re.compile(r"\b(giúp tôi|giúp mình|giùm|nhé|nha|với|ra|khỏi lịch|trong lịch|địa điểm|điểm)\b", re.I)


def hhmm(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def day_index(text, total):
    """0-based day the message names, or None; out of range gives -1."""
    match = DAY.search(text)
    if not match:
        return None
    if match.group(2):
        return 0 if match.group(2).casefold() == "đầu" else total - 1
    n = int(match.group(1))
    return n - 1 if 1 <= n <= total else -1


def cleaned(name):
    return FILLER.sub(" ", name).strip(" ,.!?\"“”'") if name else ""


def parse(text):
    """The edit a message asks for, or None: (kind, details)."""
    if CHEAPER.search(text):
        return "cheaper", {}
    if (m := PEOPLE.search(text)) and 1 <= int(m.group(1)) <= 50:
        return "people", {"n": int(m.group(1))}
    if m := MEAL_EDIT.search(text):
        verb = plain(m.group(1))
        action = "add" if verb.startswith(("them", "bo sung")) else "change" if verb in ("doi", "thay") else "remove"
        return "meal", {"action": action, "meal": MEALS[plain(m.group(2))]}
    if m := ADD.search(text):
        return "add", {"name": cleaned(m.group(1))}
    if m := REPLACE.search(text):
        return "replace", {"old": cleaned(m.group(1)), "new": cleaned(m.group(2))}
    if m := REMOVE.search(text):
        return "remove", {"name": cleaned(m.group(1))}
    return None


def price_band(place):
    """'low', 'high' or None from the source's price level or per-person range."""
    rng = place.price_range
    if place.price_level in ("free", "inexpensive") or (rng and rng.high_vnd is not None and rng.high_vnd <= 100_000):
        return "low"
    if place.price_level in ("expensive", "very_expensive") or (rng and rng.low_vnd is not None and rng.low_vnd >= 200_000):
        return "high"
    return None


def same_name(query, name):
    q, n = plain(query), plain(name)
    return bool(q) and (q in n or n in q)


# Từ chỉ một loại địa điểm ("bỏ bảo tàng"): khớp theo loại của nguồn bản đồ, không chỉ theo tên.
KINDS = {"bảo tàng": {"museum", "gallery"}, "chùa": {"temple", "buddhist"}, "đền": {"temple"}, "lăng": {"tomb"},
         "nhà thờ": {"church", "cathedral"}, "chợ": {"marketplace", "market"}, "biển": {"beach"},
         "bãi biển": {"beach"}, "công viên": {"park"}, "cà phê": {"cafe"}, "quán cà phê": {"cafe"}}
KIND_KEYS = {plain(k): k for k in KINDS}  # "bo bao tang" typed without accents still names museums
# Nơi nguồn gắn nhãn "museum" nhưng tên nói rõ là loại khác (Hoàng Thành Huế, Điện Thái Hòa): không tính.
OTHER_KIND = re.compile(r"\b(hoang thanh|dai noi|kinh thanh|dien|cung|lang|chua|den|nha tho|thap|thanh co)\b")


def kind_word(text):
    """The kind a removal names ("bảo tàng" in "bỏ bảo tàng"), or None."""
    return KIND_KEYS.get(plain(cleaned(text)))


def is_kind(place, kind):
    """The place is of that kind: its name says so (same accents), or the source's type does and the name
    names no other kind."""
    if re.search(rf"(?<!\w){re.escape(kind)}(?!\w)", place.name.casefold()):
        return True
    return bool(KINDS[kind] & {t.casefold() for t in place.types}) and not OTHER_KIND.search(plain(place.name))


def what_to_do(place, minute):
    """A few words for one stop: 'ăn tối', 'tắm biển', 'tham quan'."""
    kind = kind_of(place)
    if kind == "meal":
        return "ăn sáng" if minute < 10 * 60 + 30 else "ăn trưa" if minute < 16 * 60 else "ăn tối"
    if kind == "cafe":
        return "cà phê"
    if kind == "stay":
        return "nghỉ"
    if {"beach"} & set(place.types) or re.search(r"\bbiển\b|beach", place.name, re.I):
        return "tắm biển, dạo biển"
    return "tham quan"


def schedule_text(draft, places, only=None):
    """Each day as a short block: 'Ngày 1 (20/12)' then one line per stop, '07:30 Quán A – ăn sáng'."""
    by_id = {p.id: p for p in places}

    def line(a):
        place = by_id.get(a.place_id)
        if place is None:
            return f"{hhmm(a.start_minute)} {a.place_id}"
        return f"{hhmm(a.start_minute)} {place.name} – {what_to_do(place, a.start_minute)}"
    return "\n\n".join(
        f"Ngày {i + 1} ({d.date:%d/%m})\n" + "\n".join(line(a) for a in d.activities)
        for i, d in enumerate(draft.days) if only is None or i in only)


class ChatEditor:
    """Applies one parsed edit to a plan; returns (new plan or None, Vietnamese message)."""

    def __init__(self, provider):
        self.provider = provider

    async def apply(self, text, plan, trip):
        edit = parse(text)
        if edit is None:
            return None, HELP
        kind, info = edit
        draft = plan.draft.model_copy(deep=True)
        places = list(plan.places)
        index = day_index(text, len(draft.days))
        if index == -1:
            return None, f"Lịch chỉ có {len(draft.days)} ngày; bạn chọn ngày từ 1 đến {len(draft.days)} nhé."
        days = [index] if index is not None else range(len(draft.days))
        if kind == "meal":
            done = [await self.meal(draft, places, trip, i, info) for i in days]
            changed = [m for m in done if m and not m.startswith("!")]
            notes = [m.lstrip("!") for m in done if m]
            if not changed:
                return None, " ".join(notes) or "Không có gì để đổi."
            message = " ".join(notes)
        else:
            if kind in ("add",) and index is None:
                return None, "Bạn muốn thêm vào ngày nào? Ví dụ: “thêm Chùa Thiên Mụ vào ngày 2”."
            message = await getattr(self, kind)(draft, places, trip, list(days), info)
            if message.startswith("!"):
                return None, message[1:]
        for day in draft.days:
            day.activities.sort(key=lambda a: a.start_minute)
        new_plan = await self.recheck(plan, trip, draft, places)
        untouched = " Các ngày khác giữ nguyên." if index is not None and len(draft.days) > 1 else ""
        shown = [i for i, (a, b) in enumerate(zip(plan.draft.days, draft.days, strict=True)) if a != b]  # changed days only
        return new_plan, f"{message}{untouched}\n\n{schedule_text(draft, new_plan.places, shown)}"

    # --- one edit each ------------------------------------------------------------------------------

    async def meal(self, draft, places, trip, i, info):
        start, end, low, high = MEAL_FRAMES[info["meal"]]
        label, day = MEAL_NAMES[info["meal"]], draft.days[i]
        by_id = {p.id: p for p in places}

        def is_meal(a):
            return a.place_id in by_id and kind_of(by_id[a.place_id]) == "meal"

        current = next((a for a in day.activities if is_meal(a) and low <= a.start_minute <= high), None)
        where = f"Ngày {i + 1}"
        if info["action"] == "add" and current is not None:
            return f"!{where} đã có {label} lúc {hhmm(current.start_minute)} ở {by_id[current.place_id].name}."
        if info["action"] == "remove":
            if current is None:
                return f"!{where} không có {label}."
            day.activities.remove(current)
            return f"Đã bỏ {label} ngày {i + 1} ({by_id[current.place_id].name})."
        if current is not None:  # change: same time, another restaurant
            start, end = current.start_minute, current.end_minute
            day.activities.remove(current)
        place = await self.restaurant(draft, places, trip, i, exclude={current.place_id} if current else set())
        if place is None:
            if current is not None:
                day.activities.append(current)
            return f"!Mình không tìm thấy quán ăn thật nào khác ở {trip.destination} trong dữ liệu cho {label} ngày {i + 1}."
        dropped = self.insert(day, Activity(place_id=place.id, start_minute=start, end_minute=end), by_id | {place.id: place})
        verb = "Đã đổi" if current is not None else "Đã thêm"
        return f"{verb} {label} ngày {i + 1}: {hhmm(start)} {place.name}.{dropped}"

    async def add(self, draft, places, trip, days, info):
        if cafe := CAFE.match(info["name"]):
            return await self.add_cafe(draft, places, trip, days[0], cafe.group(1))
        place = await self.find(info["name"], places, trip)
        if place is None:
            return f"!Mình không tìm thấy “{info['name']}” ở {trip.destination} trong dữ liệu, nên chưa thêm (mình không tự đặt tên địa điểm)."
        day, i = draft.days[days[0]], days[0]
        if any(a.place_id == place.id for a in day.activities):
            return f"!{place.name} đã có trong ngày {i + 1}."
        length = 60 if kind_of(place) in ("meal", "cafe") else 90
        slot = moved_to_gap(Activity(place_id=place.id, start_minute=0, end_minute=length), day.activities)
        if slot is None:
            return f"!Ngày {i + 1} đã kín lịch; bạn bỏ bớt một điểm rồi thêm {place.name} nhé."
        day.activities.append(slot)
        return f"Đã thêm {place.name} vào ngày {i + 1} lúc {hhmm(slot.start_minute)}."

    async def remove(self, draft, places, trip, days, info):
        names = {p.id: p.name for p in places}
        by_id = {p.id: p for p in places}
        key = kind_word(info["name"])
        hits = [(i, a) for i in days for a in draft.days[i].activities
                if (is_kind(by_id[a.place_id], key) if key and a.place_id in by_id
                    else same_name(info["name"], names.get(a.place_id, "")))]
        if not hits:
            return f"!Lịch hiện tại không có “{info['name']}”."
        for i, a in hits:
            draft.days[i].activities.remove(a)
        # "bỏ bảo tàng" names a kind: every museum goes, each one said.
        return "Đã bỏ " + ", ".join(f"{names[a.place_id]} (ngày {i + 1})" for i, a in hits) + "."

    async def replace(self, draft, places, trip, days, info):
        names = {p.id: p.name for p in places}
        hits = [(i, a) for i in days for a in draft.days[i].activities if same_name(info["old"], names.get(a.place_id, ""))]
        if not hits:
            return f"!Lịch hiện tại không có “{info['old']}”."
        place = await self.find(info["new"], places, trip)
        if place is None:
            return f"!Mình không tìm thấy “{info['new']}” ở {trip.destination} trong dữ liệu, nên giữ nguyên {names[hits[0][1].place_id]}."
        for i, a in hits:
            if any(x.place_id == place.id for x in draft.days[i].activities):
                return f"!{place.name} đã có trong ngày {i + 1}."
            a.place_id = place.id
        old = names[hits[0][1].place_id] if hits[0][1].place_id in names else info["old"]
        return f"Đã đổi {old} sang {place.name}, giữ nguyên giờ."

    async def add_cafe(self, draft, places, trip, i, part):
        """A real café not on the trip yet, in a free gap of that morning ("sáng") or afternoon."""
        used = {a.place_id for d in draft.days for a in d.activities}
        cafes = [p for p in places if kind_of(p) == "cafe" and p.id not in used]
        if not cafes:
            result = await self.provider.search_places(PlaceSearchRequest(
                destination=trip.destination, category="restaurant", keyword="cà phê", limit=10, radius_m=5000))
            cafes = [p for p in result.places if kind_of(p) == "cafe" and p.id not in used]
            places.extend(cafes[:1])
        if not cafes:  # every café is on the trip already: one from another day
            today = {a.place_id for a in draft.days[i].activities}
            cafes = [p for p in places if kind_of(p) == "cafe" and p.id not in today]
        if not cafes:
            return f"!Mình không tìm thấy quán cà phê thật nào khác ở {trip.destination} trong dữ liệu."
        place, day = cafes[0], draft.days[i]
        start = 9 * 60 + 30 if (part or "").casefold() == "sáng" else 15 * 60
        # Block the other half of the day so the earliest free gap is in the half asked for.
        other = (Activity(place_id="-", start_minute=12 * 60, end_minute=23 * 60) if start < 12 * 60
                 else Activity(place_id="-", start_minute=0, end_minute=13 * 60))
        free = moved_to_gap(Activity(place_id=place.id, start_minute=0, end_minute=60), [*day.activities, other])
        if free is None:  # no gap then: take the usual time, unless that pushes a visit into the evening
            free, before = Activity(place_id=place.id, start_minute=start, end_minute=start + 60), list(day.activities)
            dropped = self.insert(day, free, {p.id: p for p in places})
            if dropped or any(a not in before and a != free and a.start_minute >= 17 * 60 + 30 for a in day.activities):
                day.activities = before
                half = "Sáng" if start < 12 * 60 else "Chiều"
                return f"!{half} ngày {i + 1} đã kín lịch; bạn bỏ bớt một điểm rồi mình thêm cà phê nhé."
        else:
            day.activities.append(free)
        return f"Đã thêm {place.name} vào ngày {i + 1} lúc {hhmm(free.start_minute)}."

    async def cheaper(self, plan, trip):
        """(plan, trip, swaps): spending level 'tiết kiệm' and pricey meals swapped for cheap unused ones; the route stays."""
        draft, places = plan.draft.model_copy(deep=True), list(plan.places)
        by_id = {p.id: p for p in places}
        used = {a.place_id for d in draft.days for a in d.activities}
        cheap = [p for p in places if kind_of(p) == "meal" and price_band(p) == "low" and p.id not in used]
        swaps = []
        for i, day in enumerate(draft.days):
            for a in day.activities:
                old = by_id.get(a.place_id)
                if old is not None and kind_of(old) == "meal" and price_band(old) == "high" and cheap:
                    a.place_id = cheap.pop(0).id
                    swaps.append(f"{old.name} → {by_id[a.place_id].name} (ngày {i + 1})")
        new_trip = trip.model_copy(update={"travel_style": "budget"})
        return await self.recheck(plan, new_trip, draft, places), new_trip, swaps

    async def people(self, plan, trip, n):
        """(plan, trip): the same route for n travellers, its cost recomputed."""
        new_trip = trip.model_copy(update={"travelers": n})
        return await self.recheck(plan, new_trip, plan.draft.model_copy(deep=True), list(plan.places)), new_trip

    # --- helpers --------------------------------------------------------------------------------------

    @staticmethod
    def insert(day, activity, by_id):
        """Put the activity in; whatever overlaps moves to the day's first free gap (or is dropped, and said)."""
        overlapping = [a for a in day.activities if not (a.end_minute <= activity.start_minute or a.start_minute >= activity.end_minute)]
        day.activities = [a for a in day.activities if a not in overlapping] + [activity]
        lost = []
        for a in overlapping:
            moved = moved_to_gap(a, day.activities)
            if moved is None:
                lost.append(by_id[a.place_id].name if a.place_id in by_id else a.place_id)
            else:
                day.activities.append(moved)
        return f" Không còn chỗ cho {', '.join(lost)} nên đã bỏ." if lost else ""

    async def restaurant(self, draft, places, trip, i, exclude):
        """A restaurant from the plan's places not eaten at yet on the trip (else not today), else a real search hit."""
        eaten = {a.place_id for d in draft.days for a in d.activities} | exclude
        today = {a.place_id for a in draft.days[i].activities} | exclude
        meals = [p for p in places if kind_of(p) == "meal"]
        pick = next((p for p in meals if p.id not in eaten), None)
        if pick is None:
            result = await self.provider.search_places(PlaceSearchRequest(
                destination=trip.destination, category="restaurant", keyword="", limit=10, radius_m=5000))
            pick = next((p for p in result.places if p.id not in eaten and kind_of(p) == "meal"), None)
            if pick is not None:
                places.append(pick)
        return pick or next((p for p in meals if p.id not in today), None)

    async def find(self, name, places, trip):
        """A real place named like the request: from the plan first, then from a search (name must match)."""
        if not name:
            return None
        known = next((p for p in places if same_name(name, p.name)), None)
        if known is not None:
            return known
        for category in ("attraction", "restaurant"):
            result = await self.provider.search_places(PlaceSearchRequest(
                destination=trip.destination, category=category, keyword=name, limit=5, radius_m=10000))
            hit = next((p for p in result.places if same_name(name, p.name)), None)
            if hit is not None:
                places.append(hit)
                return hit
        return None

    @staticmethod
    async def recheck(plan, trip, draft, places):
        """The edited plan with its cost and self-check recomputed, like a manual edit of a saved trip."""
        used = {a.place_id for d in draft.days for a in d.activities}
        kept = [p for p in places if p.id in used or p in plan.places]
        budget = await BudgetAgent().execute(BudgetInput.model_construct(
            trip=trip, draft=draft, places=PlaceResult(places=kept), user_costs=[], lodging_per_night_vnd=None), Context())
        checks = review_draft(draft, PlaceResult(places=kept), plan.weather)
        report = SelfCheckReport(rounds=[SelfCheckRound(round=1, checks=checks)],
                                 final_passed=all(c.passed for c in checks), scheduled_by="manual")
        return plan.model_copy(update={"draft": draft, "places": kept, "budget": budget, "self_check": report})


HELP = ("Mình chưa rõ cần sửa gì trong lịch. Bạn có thể nói: “thêm bữa tối ngày 2”, “đổi bữa trưa ngày 1”, "
        "“thêm Chùa Thiên Mụ vào ngày 3”, “bỏ Đại Nội”, “đổi Đại Nội sang Lăng Tự Đức”, hoặc “đổi sang Đà Nẵng”.")
