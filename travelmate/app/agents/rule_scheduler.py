"""Rule-based itinerary used when the itinerary LLM is unavailable (quota, outage, timeout).

It builds a schedule that satisfies the same self-check rules the LLM is held to:
stated wishes first, then the well-known sights (one place per site, best-known first),
lunch between 10:30 and 14:30, meals at least three hours apart, at most one outdoor stop on a rainy day,
no place repeated while unused ones remain, every place from the ranked candidates. It is
a sensible default, not a route optimisation: travel times between stops are not known.
"""

# Xếp lịch theo luật, không cần LLM. Dùng khi Gemini lỗi (hết hạn mức, mất kết nối, quá giờ) để người dùng
# vẫn nhận được lịch.

from datetime import timedelta

from app.agents.self_check import (
    BREAKFAST_FROM,
    BREAKFAST_TO,
    DINNER_FROM,
    DINNER_TO,
    LUNCH_FROM,
    LUNCH_TO,
    MEAL_TYPES,
    OUTDOOR_TYPES,
    RAIN_CODES,
)
from app.core.models import Activity, Day, Draft
from app.tools.prices.ticket_prices import fame_rank

CAFE_TYPES = {"cafe", "coffee_shop", "bakery"}
STAY_TYPES = {"hotel", "lodging", "hostel", "guest_house", "motel", "resort", "camp_site"}
# (start, end, kind): breakfast, two sights in the morning, lunch, two sights, a cafe break, dinner.
SLOTS = [
    (7 * 60 + 30, 8 * 60 + 15, "meal"),
    (8 * 60 + 45, 10 * 60, "sight"),
    (10 * 60 + 15, 11 * 60 + 30, "sight"),
    (12 * 60, 13 * 60, "meal"),
    (14 * 60, 15 * 60 + 30, "sight"),
    (15 * 60 + 45, 16 * 60 + 30, "cafe"),
    (16 * 60 + 45, 18 * 60, "sight"),
    (18 * 60 + 30, 19 * 60 + 30, "meal"),
]


# Phân loại địa điểm: bữa ăn, cà phê, nơi ở hay tham quan.
def kind_of(place):
    types = set(place.types)
    if types & MEAL_TYPES:
        return "meal"
    if types & CAFE_TYPES:
        return "cafe"
    if types & STAY_TYPES:
        return "stay"
    return "sight"


# Mỗi ngày đi qua các khung giờ cố định (SLOTS); mỗi khung lấy một địa điểm đúng loại: nơi người dùng yêu
# cầu trước, rồi nơi nổi tiếng. Ngày mưa ưu tiên trong nhà; không lặp địa điểm khi còn nơi chưa dùng.
def rule_draft(trip, places, weather=None, wish_ids=()):
    """A Draft for every trip day from ranked places (best first)."""
    ranked = list(places.places)
    wish_ids = set(wish_ids)
    pools = {kind: [p for p in ranked if kind_of(p) == kind] for kind in ("sight", "meal", "cafe")}
    # Places matching a stated wish go first, so every wish gets scheduled early in the trip;
    # then one place of each well-known site (ticket table), so the trip covers the famous sights.
    famous = {}
    for p in pools["sight"]:
        if p.ticket and p.ticket.group_id not in famous:
            famous[p.ticket.group_id] = p.id
    order = sorted(famous, key=fame_rank)
    famous_rank = {famous[g]: i for i, g in enumerate(order)}
    pools["sight"].sort(key=lambda p: (p.id not in wish_ids, famous_rank.get(p.id, len(famous_rank))))
    pools["meal"].sort(key=lambda p: p.id not in wish_ids)
    used = set()
    rain = {d.date for d in (weather.days if weather else []) if d.weather_code in RAIN_CODES}
    days = []
    total = (trip.end_date - trip.start_date).days + 1
    for index in range(total):
        day = trip.start_date + timedelta(days=index)
        rainy, outdoor_today, today, sites_today = day in rain, 0, set(), set()
        activities = []
        for start, end, slot in SLOTS:
            pool = pools[slot]
            if not pool or (slot == "meal" and start < LUNCH_FROM and len(pool) < BREAKFAST_NEEDS):
                continue  # too few restaurants: keep them for lunch and dinner

            def allowed(place):
                if place.id in today or (place.ticket and place.ticket.group_id in sites_today):
                    return False  # nor a second stop at the same site (Ngọ Môn after Đại Nội)
                return not (rainy and slot == "sight" and outdoor_today >= 1 and OUTDOOR_TYPES & set(place.types))

            fresh = [p for p in pool if p.id not in used and allowed(p)]
            if rainy and slot == "sight":
                # Indoor first when it rains, but a stated wish (a beach) still comes first: the day's one
                # outdoor stop goes to what the traveller asked for.
                fresh.sort(key=lambda p: (p.id not in wish_ids, bool(OUTDOOR_TYPES & set(p.types))))
            choice = fresh[0] if fresh else next((p for p in pool if allowed(p)), None)
            if choice is None:
                continue
            if slot == "sight" and OUTDOOR_TYPES & set(choice.types):
                outdoor_today += 1
            used.add(choice.id)
            today.add(choice.id)
            if choice.ticket:
                sites_today.add(choice.ticket.group_id)
            activities.append(Activity(place_id=choice.id, start_minute=start, end_minute=end))
        if not activities:  # only stays found: still return a valid day
            activities.append(Activity(place_id=ranked[index % len(ranked)].id, start_minute=540, end_minute=660))
        days.append(Day(date=day, activities=activities))
    return Draft(days=days)


# Khung bữa ăn cố định: (bắt đầu, kết thúc, khung giờ được tính là bữa đó). Lịch của LLM được ép theo khung này.
# Thứ tự là thứ tự ưu tiên khi ít quán: trưa, tối, rồi mới sáng.
MEAL_FRAMES = [
    (12 * 60, 13 * 60, LUNCH_FROM, LUNCH_TO),
    (18 * 60 + 30, 19 * 60 + 30, DINNER_FROM, DINNER_TO),
    (7 * 60 + 30, 8 * 60 + 15, BREAKFAST_FROM, BREAKFAST_TO),
]
BREAKFAST_NEEDS = 3  # a day cannot eat twice at one place: breakfast only when lunch and dinner still differ
MAX_ACTIVITIES = 8  # ScheduleConstraints.max_activities_per_day


# Mỗi ngày có đủ bữa sáng, trưa, tối ở quán ăn. Thiếu bữa nào thì dời quán ăn đang xếp sai giờ vào khung đó, hoặc
# chèn quán ăn mới; điểm tham quan hay quán cà phê trùng giờ bữa ăn bị bỏ (không xếp tham quan xuyên giờ ăn).
def with_meals(draft, places):
    """Every day gets lunch, dinner and (with three or more restaurants) breakfast, in fixed frames.

    The itinerary LLM is asked for meals but does not always keep them (a Huế plan had no lunch on any
    day), so the frames are enforced in code, as rule_draft does. A meal already in its window stays.
    A missing one takes the day's restaurant that sits outside every meal window (moved, so the LLM's
    choice is kept), or else a restaurant not yet eaten at (on the trip if possible, never twice a day).
    Whatever overlapped the frame gives way.
    """
    by_id = {p.id: p for p in places.places}
    meals = [p for p in places.places if kind_of(p) == "meal"]
    if not meals:
        return draft
    frames = [f for f in MEAL_FRAMES if f[2] != BREAKFAST_FROM or len(meals) >= BREAKFAST_NEEDS]

    def is_meal(activity):
        return activity.place_id in by_id and kind_of(by_id[activity.place_id]) == "meal"

    def in_window(activity, frame):
        return is_meal(activity) and frame[2] <= activity.start_minute <= frame[3]

    eaten = {a.place_id for d in draft.days for a in d.activities if is_meal(a)}
    days = []
    for day in draft.days:
        acts, displaced = list(day.activities), []
        for frame in frames:
            if any(in_window(a, frame) for a in acts):
                continue
            start, end = frame[0], frame[1]
            stray = next((a for a in acts if is_meal(a) and not any(in_window(a, f) for f in frames)), None)
            if stray is not None:
                acts.remove(stray)
                pick = stray.place_id
            else:
                today = {a.place_id for a in acts}
                choices = [p.id for p in meals if p.id not in today]
                if not choices:
                    continue
                pick = next((i for i in choices if i not in eaten), choices[0])
            displaced += [a for a in acts if not (a.end_minute <= start or a.start_minute >= end) and not is_meal(a)]
            acts = [a for a in acts if a.end_minute <= start or a.start_minute >= end]
            acts.append(Activity(place_id=pick, start_minute=start, end_minute=end))
            eaten.add(pick)
        for a in displaced:  # a sight pushed out by a meal moves to the first free gap of the day
            moved = moved_to_gap(a, acts)
            if moved is not None:
                acts.append(moved)
        acts.sort(key=lambda a: a.start_minute)
        while len(acts) > MAX_ACTIVITIES:  # make room by dropping the latest sight, never a meal
            acts.remove(next(a for a in reversed(acts) if not is_meal(a)))
        days.append(day.model_copy(update={"activities": acts}))
    return without_repeated_food(draft.model_copy(update={"days": days}), places)


# Một quán ăn / quán cà phê chỉ xuất hiện một lần trong cả chuyến khi còn quán cùng loại chưa dùng.
def without_repeated_food(draft, places):
    """A restaurant or cafe seen earlier in the trip is swapped for an unused one of its kind, if any."""
    by_id = {p.id: p for p in places.places}
    pools = {k: [p.id for p in places.places if kind_of(p) == k] for k in ("meal", "cafe")}
    used = {a.place_id for d in draft.days for a in d.activities}
    seen, days = set(), []
    for day in draft.days:
        acts = []
        for a in day.activities:
            kind = kind_of(by_id[a.place_id]) if a.place_id in by_id else None
            if kind in pools and a.place_id in seen:
                spare = next((i for i in pools[kind] if i not in used), None)
                if spare is not None:
                    used.add(spare)
                    a = a.model_copy(update={"place_id": spare})
            seen.add(a.place_id)
            acts.append(a)
        days.append(day.model_copy(update={"activities": acts}))
    return draft.model_copy(update={"days": days})


DAY_FROM, DAY_TO, GAP = 8 * 60 + 30, 21 * 60, 15


def moved_to_gap(activity, acts):
    """The activity, same length, at the earliest time from 08:30 that leaves 15 minutes around it; else None."""
    length = activity.end_minute - activity.start_minute
    for start in range(DAY_FROM, DAY_TO - length + 1, GAP):
        if all(start + length + GAP <= a.start_minute or start >= a.end_minute + GAP for a in acts):
            return Activity(place_id=activity.place_id, start_minute=start, end_minute=start + length)
    return None
