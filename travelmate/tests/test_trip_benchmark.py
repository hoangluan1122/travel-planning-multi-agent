"""The benchmark's scoring catches each fault on a hand-made bad plan, and the runner works end to end."""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from test_chat_round12 import place
from test_chat_round15 import Provider15
from test_planning_pattern import orchestrator

from app.agents.itinerary import PlannerAgent
from app.core.models import Activity, BudgetResult, Day, Draft, PlanResponse, WeatherResult
from app.evaluation.trip_benchmark import COMMONSENSE, HARD, rescore, run, score, trip_of

CASES = Path(__file__).parents[1] / "evaluation" / "trip-benchmark" / "cases.json"


def case(**kw):
    return {"id": "t", "destination": "Huế", "days": 1, "travelers": 2, "travel_style": "mid", "interests": [],
            "avoid": [], "budget_vnd": None} | kw


def plan_of(places, acts, budget_low=1_000_000, verdict="fits", warnings=()):
    day = Day(date=date.today() + timedelta(days=14), activities=[Activity(place_id=i, start_minute=s, end_minute=e)
                                                                    for i, s, e in acts])
    budget = BudgetResult(known_subtotal=Decimal(0), unknown_items=[], status="within_budget",
                          total_low_vnd=Decimal(budget_low), total_high_vnd=Decimal(budget_low), verdict=verdict)
    return PlanResponse(request_id="00000000-0000-0000-0000-000000000000", mode="demo", draft=Draft(days=[day]),
                        places=places, weather=WeatherResult(days=[]), budget=budget, warnings=list(warnings))


PLACES = [place("r1", "Quán A", "restaurant"), place("r2", "Quán B", "restaurant"), place("s1", "Chùa Thiên Mụ", "temple"),
          place("m1", "Điềm Phùng Thị", "museum")]


def test_a_good_day_passes_everything():
    trip = trip_of(case(interests=["chùa"]), date.today() + timedelta(days=14))
    places = PLACES + [place("r3", "Quán C", "restaurant")]
    checks, measures = score(trip, plan_of(places, [("r1", 420, 480), ("s1", 540, 660), ("r2", 720, 780),
                                                    ("r3", 1110, 1170)]))
    assert all(ok for ok, _ in checks.values()), checks
    assert measures["interests_met"] == (1, 1) and measures["within_budget"]


def test_each_fault_is_caught():
    trip = trip_of(case(interests=["biển"], avoid=["bảo tàng"], budget_vnd=500_000), date.today() + timedelta(days=14))
    bad = plan_of(PLACES, [("r1", 420, 480), ("ghost", 500, 560), ("m1", 540, 700), ("r1", 690, 760), ("s1", 1300, 1400)],
                  budget_low=900_000, verdict="fits")
    checks, _ = score(trip, bad)
    failed = {name for name, (ok, _) in checks.items() if not ok}
    assert failed == {"no_invented", "three_meals", "no_repeat_restaurant", "no_overlap", "day_hours",
                      "budget_reported", "interests_handled", "avoid_respected"}
    assert set(checks) == set(COMMONSENSE + HARD)


def test_a_theme_is_met_by_the_kind_of_place():
    trip = trip_of(case(interests=["lịch sử"]), date.today() + timedelta(days=14))
    tomb = place("t1", "Lăng Tự Đức", "tomb")
    checks, measures = score(trip, plan_of(PLACES + [tomb], [("t1", 540, 660)]))
    assert measures["interests_met"] == (1, 1)


def test_an_honest_warning_is_not_a_silent_miss():
    trip = trip_of(case(interests=["biển"], budget_vnd=500_000), date.today() + timedelta(days=14))
    checks, _ = score(trip, plan_of(PLACES, [("r1", 420, 480)], budget_low=900_000, verdict="over",
                                    warnings=["Huế không có địa điểm cho “biển”"]))
    assert checks["interests_handled"][0] and checks["budget_reported"][0]


@pytest.mark.asyncio
async def test_the_runner_scores_and_resumes(tmp_path):
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({"cases": [case(id="01", days=2, interests=["biển"]),
                                           case(id="02", destination="Đà Nẵng", avoid=["bảo tàng"])]}), encoding="utf-8")
    planning = orchestrator(Provider15(), None)
    from test_chat_round12 import RulePlanner
    planning.registry._agents["planner"] = PlannerAgent(RulePlanner())
    out = tmp_path / "results.json"
    result = await run(cases, out, planning, pause_s=0)
    s = result["summary"]
    assert s["trips"] == 2 and s["delivery_rate"] == 1 and s["invented_places"] == 0
    assert result["rows"][1]["checks"]["avoid_respected"][0]
    assert "| Số chuyến | 2 |" in out.with_suffix(".md").read_text(encoding="utf-8")
    again = await run(cases, out, planning, pause_s=0)  # nothing left to do: same rows
    assert [r["id"] for r in again["rows"]] == ["01", "02"]
    assert rescore(cases, out)["summary"] == again["summary"]  # the saved plans score the same again


def test_the_fixed_cases():
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 50 and len({c["destination"] for c in cases}) == 10
    for c in cases:
        trip_of(c, date.today() + timedelta(days=14))  # every case is a valid trip
