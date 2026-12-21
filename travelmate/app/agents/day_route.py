"""Shorter days that fit opening hours: reorder the sights between two meals.

An order where every sight is open on arrival (OpenStreetMap hours, when known) beats one that is not,
then the shorter path wins.

Meals keep their place and time (lunch stays at lunchtime). Between them, every order of the
sights is tried (a stretch has a handful of stops) and the shortest path from the stop before
to the stop after wins. Each sight keeps its own visit length and the gaps between visits are
kept in order, so the stretch starts and ends exactly when it did and nothing else moves.
Distances are straight-line (no network needed); the day map shows the road route.

Then each day gets travel time between consecutive stops (see travel_minutes): a stop that starts
too soon after the previous one moves later; a sight before a meal is shortened, or dropped if
too little of it is left, since meals keep their frames.
"""

# Tối ưu quãng đường trong ngày: giữ nguyên bữa ăn và giờ của chúng, chỉ đổi thứ tự các điểm tham quan nằm
# giữa hai bữa để đi ngắn nhất. Mỗi điểm giữ thời lượng của nó, nên khoảng giữa hai bữa bắt đầu và kết thúc
# đúng như cũ.

import math
from itertools import permutations

from app.tools.places.opening_hours import open_at, opens_after
from app.tools.places.place_media import FOOD_TYPES, distance_km

MAX_STRETCH = 7  # 7! = 5040 orders: instant; a longer stretch is left as planned
MIN_GAIN = 0.05  # reorder only for a real saving, not to shuffle near-equal routes
# Giả định thời gian di chuyển trong đô thị: đường thực tế dài hơn đường chim bay 1,3 lần, đi xe máy/taxi
# trung bình 25 km/h, thêm 5 phút lên xe, gửi xe; làm tròn lên bội số 5 phút.
ROAD_FACTOR, CITY_KMH, OVERHEAD_MIN = 1.3, 25, 5
MIN_VISIT = 30  # a sight shortened below this (or below half its planned length, if shorter) is dropped
LAST_END = 22 * 60


def is_meal(place):
    return place is not None and bool(set(place.types or []) & FOOD_TYPES)


def path_km(stops):
    return sum(distance_km(a.latitude, a.longitude, b.latitude, b.longitude) for a, b in zip(stops, stops[1:]))


def day_km(day, by_id):
    """Straight-line km of a day in its order (stops with unknown places are skipped)."""
    return path_km([by_id[a.place_id] for a in day.activities if a.place_id in by_id])


def retime(stretch, order):
    """The new order in the stretch's time window: own durations, original gaps."""
    gaps = [b.start_minute - a.end_minute for a, b in zip(stretch, stretch[1:])]
    t, out = stretch[0].start_minute, []
    for i, activity in enumerate(order):
        t += gaps[i - 1] if i else 0
        length = activity.end_minute - activity.start_minute
        out.append(activity.model_copy(update={"start_minute": t, "end_minute": t + length}))
        t += length
    return out


def closed_on_arrival(activities, by_id, weekday):
    """Activities whose place is known to be closed at their start (unknown hours do not count)."""
    return [a for a in activities if a.place_id in by_id
            and open_at(by_id[a.place_id].opening_hours_raw, weekday, a.start_minute) is False]


def shorten_day(day, by_id):
    weekday = day.date.weekday()
    activities = list(day.activities)
    i = 0
    while i < len(activities):
        if is_meal(by_id.get(activities[i].place_id)):
            i += 1
            continue
        j = i
        while j < len(activities) and not is_meal(by_id.get(activities[j].place_id)):
            j += 1
        stretch = activities[i:j]
        if 2 <= len(stretch) <= MAX_STRETCH and all(a.place_id in by_id for a in stretch):
            ends = ([by_id[activities[i - 1].place_id]] if i and activities[i - 1].place_id in by_id else [],
                    [by_id[activities[j].place_id]] if j < len(activities) and activities[j].place_id in by_id else [])

            def length(order):
                return path_km(ends[0] + [by_id[a.place_id] for a in order] + ends[1])

            def cost(order):  # fewest sights reached while closed, then the shortest path
                return len(closed_on_arrival(order, by_id, weekday)), length(order)

            best = min((retime(stretch, order) for order in permutations(stretch)), key=cost)
            (closed_best, km_best), (closed_now, km_now) = cost(best), cost(stretch)
            if closed_best < closed_now or (closed_best == closed_now and km_best < km_now * (1 - MIN_GAIN)):
                activities[i:j] = best
        i = j
    return day.model_copy(update={"activities": activities})


def shorten_routes(draft, places):
    """Each day's sights in the shortest order between meals, then travel time between all stops."""
    by_id = {p.id: p for p in places}
    return draft.model_copy(update={"days": [with_travel(shorten_day(day, by_id), by_id) for day in draft.days]})


# Thời gian đi giữa hai điểm (phút). Không biết toạ độ thì trả 0: giữ lịch như cũ, không bịa số.
def travel_minutes(a, b):
    """Estimated minutes from place a to b (assumptions above); 0 when either place is unknown."""
    if a is None or b is None:
        return 0
    km = distance_km(a.latitude, a.longitude, b.latitude, b.longitude) * ROAD_FACTOR
    return 5 * math.ceil((km / CITY_KMH * 60 + OVERHEAD_MIN) / 5)


# Chèn thời gian di chuyển: điểm đến quá sát thì dời muộn lại; bữa ăn giữ nguyên giờ nên điểm tham quan ngay
# trước bữa bị rút ngắn, còn quá ít thì bỏ.
def with_travel(day, by_id):
    """The day with room to travel between consecutive stops; meals keep their times."""
    out = []
    for act in day.activities:
        here = by_id.get(act.place_id)
        fixed = is_meal(here) and "cafe" not in (here.types or [])
        while out:
            prev = out[-1]
            need = prev.end_minute + travel_minutes(by_id.get(prev.place_id), here)
            if act.start_minute >= need:
                break
            if not fixed:  # a sight or cafe moves later, same length
                length = act.end_minute - act.start_minute
                act = act.model_copy(update={"start_minute": need, "end_minute": need + length})
                break
            prev_place = by_id.get(prev.place_id)
            if is_meal(prev_place) and "cafe" not in (prev_place.types or []):
                break  # two meals: frames stay as set
            end = act.start_minute - travel_minutes(prev_place, here)
            if end - prev.start_minute >= min(MIN_VISIT, (prev.end_minute - prev.start_minute) // 2):
                out[-1] = prev.model_copy(update={"end_minute": end})
                break
            out.pop()  # too little left of it: drop it and check the stop before
        if act.end_minute <= LAST_END:
            out.append(act)
    return day.model_copy(update={"activities": out or day.activities[:1]})


def closed_warnings(draft, places):
    """One line per stop still planned while the place is closed, for the plan's notes."""
    by_id = {p.id: p for p in places}
    out = []
    for day in draft.days:
        for a in closed_on_arrival(day.activities, by_id, day.date.weekday()):
            place = by_id[a.place_id]
            opens = opens_after(place.opening_hours_raw, day.date.weekday(), a.start_minute)
            when = f"{a.start_minute // 60:02d}:{a.start_minute % 60:02d} ngày {day.date:%d/%m}"
            status = f"mở lúc {opens // 60:02d}:{opens % 60:02d}" if opens is not None else "không mở cửa giờ đó"
            out.append(f"{place.name}: lịch đến lúc {when}, nhưng theo giờ trên OpenStreetMap nơi này {status}.")
    return out


LONG_GAP = 90  # minutes of nothing planned (travel excluded) that need filling or a reason
FILL_MIN, MAX_EXTRA = 45, 60  # shortest visit worth adding; how much longer a sight may be made


def free_minutes(a, b, by_id):
    return b.start_minute - a.end_minute - travel_minutes(by_id.get(a.place_id), by_id.get(b.place_id))


# Lấp khoảng trống dài (> 90 phút, đã trừ thời gian đi): thêm điểm chưa dùng gần nhất (không lặp, mưa thì tránh
# ngoài trời), không có thì kéo dài điểm tham quan liền trước tối đa 60 phút. Bữa ăn và thời gian đi giữ nguyên.
def fill_gaps(draft, places, weather=None):
    """Long empty stretches get an unused nearby sight (or cafe), else the sight before runs longer."""
    from app.agents.rule_scheduler import MAX_ACTIVITIES, kind_of
    from app.agents.self_check import OUTDOOR_TYPES, RAIN_CODES

    by_id = {p.id: p for p in places}
    used = {a.place_id for d in draft.days for a in d.activities}
    rain = {d.date for d in (weather.days if weather else []) if d.weather_code in RAIN_CODES}
    days = []
    for day in draft.days:
        acts, i = list(day.activities), 0
        while i < len(acts) - 1:
            a, b = acts[i], acts[i + 1]
            if free_minutes(a, b, by_id) <= LONG_GAP or a.place_id not in by_id or b.place_id not in by_id:
                i += 1
                continue
            has_cafe = any(kind_of(by_id[x.place_id]) == "cafe" for x in acts if x.place_id in by_id)
            here, there = by_id[a.place_id], by_id[b.place_id]
            choices = sorted(
                (p for p in places if p.id not in used and (kind_of(p) == "sight" or kind_of(p) == "cafe" and not has_cafe)
                 and not (day.date in rain and OUTDOOR_TYPES & set(p.types))),
                key=lambda p: travel_minutes(here, p) + travel_minutes(p, there))
            added = None
            for c in choices if len(acts) < MAX_ACTIVITIES else []:
                start = a.end_minute + travel_minutes(here, c)
                length = min(90 if kind_of(c) == "sight" else 60, b.start_minute - travel_minutes(c, there) - start)
                if length >= FILL_MIN:
                    added = a.model_copy(update={"place_id": c.id, "start_minute": start, "end_minute": start + length})
                    break
            if added is not None:
                acts.insert(i + 1, added)
                used.add(added.place_id)
            elif kind_of(here) == "sight":  # nothing to add: stay longer where you are
                end = min(b.start_minute - travel_minutes(here, there), a.end_minute + MAX_EXTRA)
                acts[i] = a.model_copy(update={"end_minute": end})
                i += 1
            else:
                i += 1
        days.append(day.model_copy(update={"activities": acts}))
    return draft.model_copy(update={"days": days})


# Khoảng trống còn lại sau khi đã lấp: nói rõ đó là thời gian tự do và vì sao, không để trống không lời giải thích.
FREE_LABEL = 60  # a stretch this long (travel excluded) is shown on the day with its reason
DINNER_FROM, LUNCH_UNTIL = 17 * 60, 15 * 60


def free_reason(before, after, next_start):
    if is_meal(after) and next_start >= DINNER_FROM:
        return "Nghỉ ngơi / về khách sạn trước bữa tối"
    if is_meal(before) and next_start <= LUNCH_UNTIL:
        return "Nghỉ trưa sau bữa trưa"
    return "Thời gian tự do, nghỉ ngơi (gần đó không còn điểm phù hợp chưa đi)"


def free_time(draft, places):
    """Every stretch of FREE_LABEL minutes or more with nothing planned (travel excluded), with its reason."""
    from app.core.models import FreeTime

    by_id = {p.id: p for p in places}
    out = []
    for day in draft.days:
        for a, b in zip(day.activities, day.activities[1:]):
            if a.place_id in by_id and b.place_id in by_id and free_minutes(a, b, by_id) >= FREE_LABEL:
                start = a.end_minute + travel_minutes(by_id[a.place_id], by_id[b.place_id])
                out.append(FreeTime(date=day.date, start_minute=start, end_minute=b.start_minute,
                                    reason=free_reason(by_id[a.place_id], by_id[b.place_id], b.start_minute)))
    return out
