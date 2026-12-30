"""Trip benchmark: 50 fixed trip requests, each plan scored by rules that do not use the planner's own self-check.

The metrics follow TravelPlanner (Xie et al., 2024): delivery rate, commonsense constraints (micro: share of checks
passed, macro: share of trips passing all), hard constraints (the user's own: budget, interests, "bỏ …"), and the
final pass rate (a trip passing both). Plus what the defence will ask about: invented places, km per day, seconds
and LLM calls per plan.

    python -m app.evaluation.trip_benchmark evaluation/trip-benchmark/cases.json evaluation/trip-benchmark/results.json

Re-running with the same results file skips the trips already done (a long live run can stop and resume).
"""

import argparse
import asyncio
import json
import math
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from app.agents.chat_edits import KINDS, is_kind
from app.agents.concierge import DAILY_BUDGET
from app.agents.rule_scheduler import kind_of
from app.core import perf
from app.core.models import PlanResponse, TripRequest
from app.tools.places.open_data_provider import keyword_matches
from app.tools.places.place_media import plain

# Meal windows a traveller expects; a full day has all three (minutes after midnight).
MEALS = {"bữa sáng": (360, 570), "bữa trưa": (630, 840), "bữa tối": (1050, 1260)}
DAY_START, DAY_END = 360, 1350  # 06:00-22:30
FOOD_INTERESTS = {"am thuc", "an uong", "dac san"}
# Sở thích chung không bao giờ có trong tên địa điểm ("Lăng Tự Đức" là lịch sử): khớp theo loại của nguồn bản đồ.
THEMES = {"lich su": {"museum", "monument", "memorial", "castle", "tomb", "temple", "archaeological_site", "ruins",
                      "historic", "fort", "place_of_worship"},
          "thien nhien": {"park", "nature_reserve", "beach", "peak", "viewpoint", "waterfall", "cave_entrance",
                          "national_park", "garden", "water", "lake", "island"},
          "hang dong": {"cave_entrance", "cave"}, "nui": {"peak", "viewpoint", "mountain_range"},
          "mua sam": {"marketplace", "mall", "department_store", "shop", "market"}}
# Saved plans keep what scoring reads; photos and source credits only make the file large.
SAVED_WITHOUT = {"planning": True, "places": {"__all__": {"photo", "field_sources", "attribution", "source_url",
                                                         "image_reference", "website_url"}}}
COMMONSENSE = ["no_invented", "three_meals", "no_repeat_restaurant", "no_repeat_place", "no_overlap", "day_hours"]
HARD = ["budget_reported", "interests_handled", "avoid_respected"]


def trip_of(case, start):
    """The TripRequest a case stands for; the budget default is what the chat assistant itself assumes."""
    days, people = case["days"], case["travelers"]
    budget = case["budget_vnd"] or DAILY_BUDGET[case["travel_style"]] * people * days
    return TripRequest(destination=case["destination"], start_date=start, end_date=start + timedelta(days=days - 1),
                       travelers=people, budget_vnd=Decimal(budget), interests=case["interests"],
                       travel_style=case["travel_style"], avoid=case["avoid"])


def km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def interest_met(interest, scheduled):
    key = plain(interest)
    if key in FOOD_INTERESTS:
        return any(kind_of(p) == "meal" for p in scheduled)
    if key in THEMES:
        return any(THEMES[key] & {t.casefold() for t in p.types} for p in scheduled)
    kind = next((k for k in KINDS if plain(k) == key), None)
    return any(keyword_matches(p, interest) or (kind and is_kind(p, kind)) for p in scheduled)


def score(trip, plan):
    """Checks (name -> passed, detail) and measures for one plan. Independent of the planner's self-check."""
    by_id = {p.id: p for p in plan.places}
    days = plan.draft.days
    checks, measures = {}, {}
    acts = [a for d in days for a in d.activities]
    invented = [a.place_id for a in acts if a.place_id not in by_id]
    checks["no_invented"] = (not invented, f"{len(invented)} hoạt động không có trong danh sách địa điểm tìm được")
    known = [[(a, by_id[a.place_id]) for a in d.activities if a.place_id in by_id] for d in days]

    missing = [f"ngày {i + 1} thiếu {meal}" for i, day in enumerate(known) for meal, (lo, hi) in MEALS.items()
               if not any(kind_of(p) == "meal" and lo <= a.start_minute <= hi for a, p in day)]
    checks["three_meals"] = (not missing, "; ".join(missing[:4]))
    meals = [p.id for day in known for a, p in day if kind_of(p) == "meal"]
    others = [p.id for day in known for a, p in day if kind_of(p) != "meal"]
    checks["no_repeat_restaurant"] = (len(meals) == len(set(meals)), f"{len(meals) - len(set(meals))} quán lặp lại")
    checks["no_repeat_place"] = (len(others) == len(set(others)), f"{len(others) - len(set(others))} điểm lặp lại")
    overlaps = sum(1 for d in days for x, y in zip(sorted(d.activities, key=lambda a: a.start_minute),
                                                     sorted(d.activities, key=lambda a: a.start_minute)[1:])
                   if x.end_minute > y.start_minute) + sum(a.end_minute <= a.start_minute for a in acts)
    checks["no_overlap"] = (not overlaps, f"{overlaps} chỗ trùng giờ")
    late = [a for a in acts if a.start_minute < DAY_START or a.end_minute > DAY_END]
    checks["day_hours"] = (not late, f"{len(late)} hoạt động ngoài 06:00-22:30")

    b = plan.budget
    over = b.total_low_vnd is not None and b.total_low_vnd > trip.budget_vnd
    measures["within_budget"] = b.total_low_vnd is not None and not over
    checks["budget_reported"] = (not over or b.verdict == "over", "vượt ngân sách mà không báo" if over and b.verdict != "over"
                                 else ("vượt ngân sách, có báo" if over else ""))
    scheduled = [p for day in known for _, p in day]
    unmet = [i for i in trip.interests if not interest_met(i, scheduled)]
    silent = [i for i in unmet if not any(plain(i) in plain(w) for w in plan.warnings)]
    measures["interests_met"] = (len(trip.interests) - len(unmet), len(trip.interests))
    checks["interests_handled"] = (not silent, f"không xếp và không báo: {', '.join(silent)}" if silent else
                                   (f"không có ở điểm đến, đã báo: {', '.join(unmet)}" if unmet else ""))
    broken = [p.name for p in scheduled for k in trip.avoid if k in KINDS and is_kind(p, k)]
    checks["avoid_respected"] = (not broken, ", ".join(broken))

    legs = [km(x, y) for day in known for (_, x), (_, y) in zip(day, day[1:])]
    measures["km_per_day"] = round(sum(legs) / max(len(days), 1), 1)
    measures["longest_leg_km"] = round(max(legs, default=0), 1)
    measures["stops_per_day"] = round(len(acts) / max(len(days), 1), 1)
    measures["sights_per_day"] = round(sum(kind_of(p) not in ("meal", "cafe") for p in scheduled) / max(len(days), 1), 1)
    measures["planner"] = plan.self_check.scheduled_by if plan.self_check else None
    measures["vietnamese_names"] = sum(not p.name.isascii() for p in scheduled), len(scheduled)
    return checks, measures


def summary(rows):
    """The table numbers: rates over all trips (a trip that failed to plan counts as failing every check)."""
    n = len(rows)
    done = [r for r in rows if r["delivered"]]
    passed = lambda r, names: r["delivered"] and all(r["checks"][c][0] for c in names)  # noqa: E731
    micro = lambda names: sum(r["checks"][c][0] for r in done for c in names) / (n * len(names))  # noqa: E731
    interests = [r["measures"]["interests_met"] for r in done]
    names = [r["measures"]["vietnamese_names"] for r in done]
    secs = sorted(r["seconds"] for r in done)
    pct = lambda q: secs[min(len(secs) - 1, int(q * len(secs)))] if secs else None  # noqa: E731
    return {
        "trips": n, "delivery_rate": len(done) / n,
        "commonsense_micro": micro(COMMONSENSE), "commonsense_macro": sum(passed(r, COMMONSENSE) for r in rows) / n,
        "hard_micro": micro(HARD), "hard_macro": sum(passed(r, HARD) for r in rows) / n,
        "final_pass_rate": sum(passed(r, COMMONSENSE + HARD) for r in rows) / n,
        "per_check": {c: sum(r["checks"][c][0] for r in done) / n for c in COMMONSENSE + HARD},
        "within_budget_rate": sum(r["measures"]["within_budget"] for r in done) / n,
        "interests_met_rate": sum(a for a, _ in interests) / max(sum(b for _, b in interests), 1),
        "vietnamese_name_rate": sum(a for a, _ in names) / max(sum(b for _, b in names), 1),
        "invented_places": sum(not r["checks"]["no_invented"][0] for r in done),
        "km_per_day_mean": round(sum(r["measures"]["km_per_day"] for r in done) / max(len(done), 1), 1),
        "seconds_p50": pct(0.5), "seconds_p95": pct(0.95),
        "llm_calls_mean": round(sum(r["llm_calls"] for r in done) / max(len(done), 1), 1),
        "scheduled_by": {k: sum(r["measures"]["planner"] == k for r in done) for k in ("llm", "rules")},
    }


LABELS = {"no_invented": "Không bịa địa điểm", "three_meals": "Đủ 3 bữa mỗi ngày, đúng khung giờ",
          "no_repeat_restaurant": "Không lặp quán ăn", "no_repeat_place": "Không lặp điểm tham quan/cà phê",
          "no_overlap": "Không trùng giờ", "day_hours": "Trong khung 06:00-22:30",
          "budget_reported": "Vượt ngân sách thì có báo", "interests_handled": "Sở thích được xếp hoặc báo rõ",
          "avoid_respected": "Không xếp loại đã bỏ"}


def markdown(result):
    """The results table for the report, in Vietnamese."""
    s, pc = result["summary"], lambda x: f"{x * 100:.0f}%"  # noqa: E731
    lines = ["| Chỉ số | Kết quả |", "|---|---|",
             f"| Số chuyến | {s['trips']} |", f"| Tỉ lệ trả được lịch (delivery rate) | {pc(s['delivery_rate'])} |",
             f"| Ràng buộc thường thức, micro / macro | {pc(s['commonsense_micro'])} / {pc(s['commonsense_macro'])} |",
             f"| Ràng buộc của người dùng, micro / macro | {pc(s['hard_micro'])} / {pc(s['hard_macro'])} |",
             f"| **Đạt hoàn toàn (final pass rate)** | **{pc(s['final_pass_rate'])}** |",
             f"| Lịch có địa điểm bịa | {s['invented_places']} |",
             f"| Sở thích được xếp vào lịch | {pc(s['interests_met_rate'])} |",
             f"| Trong ngân sách | {pc(s['within_budget_rate'])} |",
             f"| Địa điểm có tên tiếng Việt | {pc(s['vietnamese_name_rate'])} |",
             f"| Quãng đường trung bình mỗi ngày (đường thẳng) | {s['km_per_day_mean']} km |",
             f"| Thời gian lập lịch p50 / p95 | {s['seconds_p50']} s / {s['seconds_p95']} s |",
             f"| Số lần gọi LLM trung bình | {s['llm_calls_mean']} |",
             f"| Xếp lịch bởi LLM / luật dự phòng | {s['scheduled_by']['llm']} / {s['scheduled_by']['rules']} |",
             "", "| Ràng buộc | Tỉ lệ đạt |", "|---|---|"]
    lines += [f"| {LABELS[c]} | {pc(v)} |" for c, v in s["per_check"].items()]
    return "\n".join(lines) + "\n"


async def run(cases_path, out_path, orchestrator, pause_s=3.0):
    cases = json.loads(Path(cases_path).read_text(encoding="utf-8"))["cases"]
    out = Path(out_path)
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"] if out.exists() else []
    done = {r["id"] for r in rows}
    start = date.today() + timedelta(days=14)
    for case in cases:
        if case["id"] in done:
            continue
        trip = trip_of(case, start)
        counters, t = perf.begin(), time.perf_counter()
        row = {"id": case["id"], "destination": case["destination"], "days": case["days"]}
        try:
            plan = await orchestrator.plan(trip)
            checks, measures = score(trip, plan)
            used = {a.place_id for d in plan.draft.days for a in d.activities}
            kept = plan.model_copy(update={"places": [p for p in plan.places if p.id in used], "stays": [],
                                           "free_time": []})  # the scheduled places are enough to score again
            row |= {"delivered": len(plan.draft.days) == case["days"], "checks": checks, "measures": measures,
                    "plan": kept.model_dump(mode="json", exclude=SAVED_WITHOUT)}
        except Exception as exc:  # a failed plan is a result too: it counts against the delivery rate
            row |= {"delivered": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        row |= {"seconds": round(time.perf_counter() - t, 1), "llm_calls": counters.stats().get("llm", 0)}
        rows.append(row)
        out.write_text(json.dumps({"rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: row.get(k) for k in ("id", "destination", "delivered", "seconds", "llm_calls")},
                         ensure_ascii=False), flush=True)
        await asyncio.sleep(pause_s)  # gentle on the free map and LLM sources
    result = {"summary": summary(rows), "rows": rows}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
    return result


def rescore(cases_path, out_path):
    """Score the saved plans again (after a change to the scoring), without planning anything."""
    cases = {c["id"]: c for c in json.loads(Path(cases_path).read_text(encoding="utf-8"))["cases"]}
    out = Path(out_path)
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    for row in rows:
        if row.get("plan"):
            plan = PlanResponse.model_validate(row["plan"])
            trip = trip_of(cases[row["id"]], date.today() + timedelta(days=14))  # scoring does not read the dates
            row["checks"], row["measures"] = score(trip, plan)
    result = {"summary": summary(rows), "rows": rows}
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
    return result


def main():
    from app.memory.store import Store
    from app.services import build_services
    from app.settings import Settings

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases")
    parser.add_argument("out")
    parser.add_argument("--rescore", action="store_true", help="score the saved plans again, plan nothing")
    args = parser.parse_args()
    if args.rescore:
        print(json.dumps(rescore(args.cases, args.out)["summary"], ensure_ascii=False, indent=1))
        return
    settings = Settings()
    services = build_services(settings, place_cache=Store(settings.travelmate_db))
    result = asyncio.run(run(args.cases, args.out, services.orchestrator))
    print(json.dumps(result["summary"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
