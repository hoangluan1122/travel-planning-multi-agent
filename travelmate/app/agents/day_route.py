"""Shorter days: reorder the sights between two meals so a day does not zig-zag across town.

Meals keep their place and time (lunch stays at lunchtime). Between them, every order of the
sights is tried (a stretch has a handful of stops) and the shortest path from the stop before
to the stop after wins. Each sight keeps its own visit length and the gaps between visits are
kept in order, so the stretch starts and ends exactly when it did and nothing else moves.
Distances are straight-line (no network needed); the day map shows the road route.
"""

# Tối ưu quãng đường trong ngày: giữ nguyên bữa ăn và giờ của chúng, chỉ đổi thứ tự các điểm tham quan nằm
# giữa hai bữa để đi ngắn nhất. Mỗi điểm giữ thời lượng của nó, nên khoảng giữa hai bữa bắt đầu và kết thúc
# đúng như cũ.

from itertools import permutations

from app.tools.places.place_media import FOOD_TYPES, distance_km

MAX_STRETCH = 7  # 7! = 5040 orders: instant; a longer stretch is left as planned
MIN_GAIN = 0.05  # reorder only for a real saving, not to shuffle near-equal routes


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


def shorten_day(day, by_id):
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

            best = min(permutations(stretch), key=length)
            if length(best) < length(stretch) * (1 - MIN_GAIN):
                activities[i:j] = retime(stretch, best)
        i = j
    return day.model_copy(update={"activities": activities})


def shorten_routes(draft, places):
    """The draft with each day's sights in the shortest order between meals; same places and times frame."""
    by_id = {p.id: p for p in places}
    return draft.model_copy(update={"days": [shorten_day(day, by_id) for day in draft.days]})
