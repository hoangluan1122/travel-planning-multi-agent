"""OpenStreetMap opening_hours, common forms only: is a place open at a given minute of a given day?

Same rules as frontend/travelmate-v2/open-hours.js: "24/7", "Mo-Su 07:00-22:00",
"Mo-Fr 08:00-12:00,13:30-17:00; Sa,Su off", spans past midnight. Anything else (months, public
holidays, sunrise...) is not understood and gives None, so nothing is decided on a guess.
shortcut: common opening_hours forms only, upgrade to a full parser if planning needs more.
"""

# Đọc giờ mở cửa OpenStreetMap (các dạng phổ biến) để biết một nơi có mở cửa vào phút nào đó của một ngày không.

import re

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]  # Python's weekday(): Monday is 0
DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su)"
RULE = re.compile(rf"^({DAY}(?:-{DAY})?(?:,{DAY}(?:-{DAY})?)*)?\s*(.*)$")
SPAN = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$")


def week(raw):
    """{weekday: [(from, to) minutes]} or None when the form is not understood. A day missing is not covered."""
    text = (raw or "").strip()
    if not text:
        return None
    if text == "24/7":
        return {d: [(0, 1440)] for d in range(7)}
    by_day = {}
    for rule in filter(None, (r.strip() for r in text.split(";"))):
        match = RULE.match(rule)
        days = set()
        for part in (match.group(1) or "Mo-Su").split(","):
            ends = [DAYS.index(d) for d in part.split("-")]
            d = ends[0]
            while True:
                days.add(d)
                if d == ends[-1]:
                    break
                d = (d + 1) % 7
        times = match.group(2).strip()
        if times.lower() in {"off", "closed"}:
            ranges = []
        else:
            ranges = []
            for span in times.split(","):
                t = SPAN.match(span.strip())
                if not t:
                    return None
                start, end = int(t[1]) * 60 + int(t[2]), int(t[3]) * 60 + int(t[4])
                ranges.append((start, end + 1440 if end <= start else end))  # 18:00-02:00 runs past midnight
        for d in days:
            by_day[d] = ranges  # a later rule replaces an earlier one for its days
    return by_day


def open_at(raw, weekday, minute):
    """True/False whether open at that minute of that weekday; None when unknown."""
    hours = week(raw)
    if hours is None:
        return None
    spill = [(0, to - 1440) for _, to in hours.get((weekday - 1) % 7, []) if to > 1440]
    if weekday not in hours and not spill:
        return None
    return any(start <= minute < end for start, end in spill + hours.get(weekday, []))


def opens_after(raw, weekday, minute):
    """First opening minute later that day, or None."""
    hours = week(raw) or {}
    later = sorted(start for start, _ in hours.get(weekday, []) if start > minute)
    return later[0] if later else None
