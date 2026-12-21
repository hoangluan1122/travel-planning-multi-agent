"""Metacognition: rule-based self-check of a draft, then LLM revision with feedback."""

from datetime import date, timedelta

import pytest
from test_planning import payload

from app.agents.budget import BudgetAgent
from app.agents.itinerary import PlannerAgent
from app.agents.place import PlaceAgent
from app.agents.planning import PlanningOrchestrator
from app.agents.recommendation import RecommendationAgent
from app.agents.self_check import feedback_from, review_draft
from app.agents.weather import WeatherAgent
from app.core.base import Registry
from app.core.models import (
    Activity,
    Day,
    Draft,
    Place,
    PlaceResult,
    TravelPlan,
    TripRequest,
    WeatherDay,
    WeatherResult,
)
from app.memory.preferences import MemoryAgent
from app.tools.places.providers import DemoProvider

D1 = date.today() + timedelta(days=2)
D2 = D1 + timedelta(days=1)


def place(ident, name, kind):
    return Place(id=ident, name=name, address="a", latitude=16.4, longitude=107.6, source="t", types=[kind])


PLACES = PlaceResult(places=[
    place("m", "Bảo tàng", "museum"), place("p1", "Công viên A", "park"), place("p2", "Công viên B", "park"),
    place("r", "Quán Cơm", "restaurant"), place("v", "Quán Chay", "restaurant"), place("t", "Lăng Tự Đức", "tomb"),
    place("g", "Phòng tranh", "gallery"), place("p3", "Công viên C", "park"),  # p3 stays unused
])


def act(pid, start, end):
    return Activity(place_id=pid, start_minute=start, end_minute=end)


def ids(checks, passed):
    return {c.id for c in checks if c.passed is passed}


def test_good_draft_passes_every_check():
    draft = Draft(days=[
        Day(date=D1, activities=[act("m", 540, 660), act("v", 690, 780), act("t", 840, 960), act("r", 1110, 1200)]),
        Day(date=D2, activities=[act("g", 540, 660), act("r", 690, 780), act("p1", 840, 900), act("v", 1110, 1200)]),
    ])
    weather = WeatherResult(days=[WeatherDay(date=D1, weather_code=63)])
    checks = review_draft(draft, PLACES, weather, [("“chay”", "chay", {"v"})])
    assert ids(checks, False) == set() and {"wish:chay", "meals", "dinner", "rain", "repeats"} <= ids(checks, True)


def test_failures_are_specific_and_become_feedback():
    draft = Draft(days=[
        Day(date=D1, activities=[act("p1", 540, 660), act("p2", 690, 780), act("m", 840, 960)]),
        Day(date=D2, activities=[act("m", 540, 660), act("p1", 690, 800)]),
    ])
    weather = WeatherResult(days=[WeatherDay(date=D1, weather_code=81)])
    checks = review_draft(draft, PLACES, weather, [("“chay”", "chay", {"v"}), ("“lăng”", "lăng", {"t"})])
    assert ids(checks, False) == {"wish:chay", "wish:lang", "meals", "dinner", "rain", "repeats"}
    feedback = feedback_from(checks)
    assert any("chay" in f for f in feedback) and any(D1.isoformat() in f for f in feedback)


def test_checks_never_demand_the_impossible():
    only_sights = PlaceResult(places=[place("p1", "Công viên A", "park"), place("p2", "Công viên B", "park")])
    draft = Draft(days=[Day(date=D1, activities=[act("p1", 540, 700), act("p2", 720, 900)])])
    rainy = WeatherResult(days=[WeatherDay(date=D1, weather_code=63)])
    # no meal candidates, no indoor alternative, single day, wish without candidates: nothing applies
    assert review_draft(draft, only_sights, rainy, [("“chay”", "chay", set())]) == []


# --- revision loop in the orchestrator --------------------------------------------------


class ScriptedLLM:
    """Stands in for the itinerary LLM: returns drafts in order and records the feedback seen."""

    def __init__(self, drafts):
        self.drafts, self.feedback = list(drafts), []

    async def plan(self, data, context):
        self.feedback.append(list(data.feedback))
        return self.drafts.pop(0)(data)


def draft_with(*days):
    """Each day is a list of (place_id, start, end). Meal frames are added by PlannerAgent itself."""
    def build(data):
        start = data.trip.start_date
        return Draft(days=[Day(date=start + timedelta(days=i), activities=[act(*a) for a in acts])
                           for i, acts in enumerate(days)])
    return build


# Sights only, kept clear of the lunch (12:00) and dinner (18:30) frames the code enforces.
def sights(*day_ids):
    return draft_with(*[[(pid, 540 + j * 300, 660 + j * 300) for j, pid in enumerate(pids)] for pids in day_ids])


class Provider(DemoProvider):
    async def search(self, trip):
        return PlaceResult(places=[place("m", "Bảo tàng", "museum"), place("r", "Quán Cơm", "restaurant"),
                                   place("b", "Quán Bún", "restaurant")])

    async def search_places(self, query):
        return PlaceResult(places=[place("v", "Làng hương Thủy Xuân", "attraction")])


class OnePlan:
    async def plan(self, trip, context, previous=None, observations=()):
        from test_planning_pattern import plan_dict

        return TravelPlan.model_validate(plan_dict([("attraction", "làng hương")]))


def orchestrator(llm):
    registry = Registry()
    provider = Provider()
    for agent in [MemoryAgent(), PlaceAgent(provider), WeatherAgent(provider), RecommendationAgent(),
                  PlannerAgent(llm), BudgetAgent()]:
        registry.register(agent)
    return PlanningOrchestrator(registry, provider, OnePlan())


@pytest.fixture
def no_gap_filling(monkeypatch):
    # These tests drive the revision loop; gap filling would schedule the wished place itself.
    monkeypatch.setattr("app.agents.planning.fill_gaps", lambda draft, places, weather=None: draft)


@pytest.mark.asyncio
async def test_failed_check_is_fed_back_and_the_fixed_draft_is_kept(no_gap_filling):
    llm = ScriptedLLM([sights(["m"], ["m"]), sights(["m"], ["v"])])
    result = await orchestrator(llm).plan(TripRequest(**payload()))
    report = result.self_check
    assert llm.feedback[0] == [] and any("làng hương" in f for f in llm.feedback[1])
    assert report.revisions == 1 and report.chosen_round == 2 and report.final_passed
    assert any(a.place_id == "v" for d in result.draft.days for a in d.activities)


@pytest.mark.asyncio
async def test_a_worse_revision_does_not_replace_a_better_draft(no_gap_filling):
    bad = sights(["m"], ["m"])
    llm = ScriptedLLM([bad, bad, bad])
    result = await orchestrator(llm).plan(TripRequest(**payload()))
    assert result.self_check.revisions == 2 and result.self_check.chosen_round == 1
    assert not result.self_check.final_passed


@pytest.mark.asyncio
async def test_invalid_revision_is_discarded():
    def invented(data):
        return Draft(days=[Day(date=data.trip.start_date, activities=[act("nowhere", 540, 600)]),
                           Day(date=data.trip.end_date, activities=[act("m", 540, 600)])])

    llm = ScriptedLLM([sights(["m"], ["m"]), invented])
    result = await orchestrator(llm).plan(TripRequest(**payload()))
    assert result.self_check.chosen_round == 1 and len(result.self_check.rounds) == 1


@pytest.mark.asyncio
async def test_demo_planner_reports_checks_without_revising():
    registry = Registry()
    provider = Provider()
    for agent in [MemoryAgent(), PlaceAgent(provider), WeatherAgent(provider), RecommendationAgent(),
                  PlannerAgent(), BudgetAgent()]:
        registry.register(agent)
    result = await PlanningOrchestrator(registry, provider, OnePlan()).plan(TripRequest(**payload()))
    assert result.self_check.revisions == 0 and result.self_check.rounds


def test_feedback_names_what_to_keep_and_wishes_outrank_other_failures():
    from app.agents.self_check import draft_score
    from app.core.models import CheckResult

    def c(ident, passed):
        return CheckResult(id=ident, label=ident, passed=passed, detail=f"{ident} detail")

    misses_wish = [c("wish:lang", False), c("meals", True), c("repeats", True)]
    two_minor = [c("wish:lang", True), c("meals", False), c("repeats", False)]
    assert draft_score(two_minor) < draft_score(misses_wish)  # the user's stated wish comes first
    feedback = feedback_from(misses_wish)
    assert feedback[0].startswith("Cần sửa") and "meals" in feedback[-1] and "repeats" in feedback[-1]


@pytest.mark.asyncio
async def test_a_revision_that_errors_keeps_the_best_draft():
    class Quota(Exception):
        code = 429

    def quota(data):
        raise Quota("rate limited")

    llm = ScriptedLLM([sights(["m"], ["m"]), quota])
    result = await orchestrator(llm).plan(TripRequest(**payload()))
    assert result.self_check.chosen_round == 1 and result.draft.days


def test_a_cafe_is_not_dinner():
    places = PlaceResult(places=[*PLACES.places, place("c", "Cà phê Muối", "cafe")])
    cafe_evening = Draft(days=[Day(date=D1, activities=[
        act("m", 540, 660), act("r", 690, 780), act("t", 840, 960), act("c", 1110, 1170)])])
    dinner = next(c for c in review_draft(cafe_evening, places, WeatherResult()) if c.id == "dinner")
    assert not dinner.passed and D1.isoformat() in dinner.detail
    with_dinner = cafe_evening.model_copy(update={"days": [Day(date=D1, activities=[
        *cafe_evening.days[0].activities[:3], act("v", 1110, 1200)])]})
    assert "dinner" in ids(review_draft(with_dinner, places, WeatherResult()), True)
    # a half day (morning only) needs no dinner
    morning = Draft(days=[Day(date=D1, activities=[act("m", 540, 660)])])
    assert "dinner" in ids(review_draft(morning, places, WeatherResult()), True)


def test_a_wish_is_met_by_the_word_with_its_accents_only():
    places = PlaceResult(places=[place("x", "Biên Hòa Café", "cafe"), place("b", "Bãi biển Mỹ Khê", "beach"),
                                 place("y", "Bảo tàng", "museum")])
    wish = [("“biển”", "biển", {"z"})]  # the targeted search found a beach not on the plan

    def wish_check(*pids):
        draft = Draft(days=[Day(date=D1, activities=[act(p, 540 + 120 * i, 600 + 120 * i) for i, p in enumerate(pids)])])
        return next(c for c in review_draft(draft, places, WeatherResult(), wish) if c.id.startswith("wish"))

    assert not wish_check("x", "y").passed  # "Biên" is not "biển"
    assert wish_check("b", "y").passed


# --- meal frames enforced in code (a Huế plan on AWS had no lunch on any day) ---------------


def test_meals_are_enforced_on_an_llm_draft_with_none():
    from app.agents.rule_scheduler import with_meals

    three = PlaceResult(places=[*PLACES.places, place("b", "Quán Bún", "restaurant")])
    # Sightseeing straight through lunch and dinner, no restaurant at all.
    llm_draft = Draft(days=[
        Day(date=D1, activities=[act("m", 540, 780), act("t", 840, 1200)]),
        Day(date=D2, activities=[act("g", 540, 660), act("p1", 1080, 1260)]),
    ])
    fixed = with_meals(llm_draft, three)
    checks = review_draft(fixed, three, WeatherResult(days=[]))
    assert {"breakfast", "meals", "dinner"} <= ids(checks, True), [c for c in checks if not c.passed]
    for day in fixed.days:
        meals = [a for a in day.activities if a.place_id in {"r", "v", "b"}]
        assert [a.start_minute for a in meals] == [450, 720, 1110]  # 07:30, 12:00, 18:30
        assert len({a.place_id for a in meals}) == 3
        for a, b in zip(day.activities, day.activities[1:]):
            assert a.end_minute <= b.start_minute  # no sight runs across a meal


def test_a_meal_at_the_wrong_hour_is_moved_not_duplicated():
    from app.agents.rule_scheduler import with_meals

    draft = Draft(days=[Day(date=D1, activities=[act("m", 540, 660), act("r", 960, 1020), act("t", 1050, 1200)])])
    fixed = with_meals(draft, PLACES)  # two restaurants: lunch and dinner, no breakfast
    starts = {a.place_id: a.start_minute for a in fixed.days[0].activities}
    assert starts["r"] in {720, 1110} and starts["v"] in {720, 1110} and len(starts) == 4  # t moved, not lost


def test_check_meals_names_the_day_without_dinner_and_breakfast():
    three = PlaceResult(places=[*PLACES.places, place("b", "Quán Bún", "restaurant")])
    draft = Draft(days=[
        Day(date=D1, activities=[act("b", 450, 495), act("m", 540, 660), act("v", 720, 780),
                                 act("t", 840, 960), act("r", 1110, 1170)]),
        Day(date=D2, activities=[act("g", 540, 660), act("r", 720, 780), act("p1", 840, 1020)]),
    ])
    checks = {c.id: c for c in review_draft(draft, three, WeatherResult(days=[]))}
    assert checks["meals"].passed
    assert not checks["dinner"].passed and D2.isoformat() in checks["dinner"].detail
    assert D1.isoformat() not in checks["dinner"].detail
    assert not checks["breakfast"].passed and D2.isoformat() in checks["breakfast"].detail


def test_draft_score_prefers_fewer_days_missing_meals():
    from app.agents.self_check import draft_score
    from app.core.models import CheckResult

    def miss(ident, days):
        return CheckResult(id=ident, label=ident, passed=False, detail="x", misses=days)

    lunch_gone_three_days = [miss("meals", 3)]
    two_small_problems = [miss("dinner", 1), miss("repeats", 1)]
    assert draft_score(two_small_problems) < draft_score(lunch_gone_three_days)
    assert "misses" not in miss("meals", 3).model_dump()  # internal only, the API shape is unchanged


def test_place_names_prefer_vietnamese_and_lose_shouting_capitals():
    from app.tools.places.osm_places import display_name

    tags = {"name": "Holy Cannons of the Citadel of Hue", "name:vi": "Cửu Vị Thần Công"}
    assert display_name(tags["name"], tags) == "Cửu Vị Thần Công"
    assert display_name("COM TAM DAN DA") == "Cơm Tấm Dân Dã"  # title case, then the phrases that are certain
    assert display_name("Bún bò Huế O Cương") == "Bún bò Huế O Cương"  # normal names are left alone
    assert display_name("KFC") == "KFC"  # a one-word brand stays as written


def test_a_sight_across_lunch_moves_to_the_afternoon_instead_of_vanishing():
    from app.agents.rule_scheduler import with_meals

    draft = Draft(days=[Day(date=D1, activities=[act("m", 540, 630), act("t", 660, 840), act("v", 1110, 1170)])])
    acts = with_meals(draft, PLACES).days[0].activities
    tomb = next(a for a in acts if a.place_id == "t")
    assert tomb.start_minute >= 13 * 60 + 15 and tomb.end_minute - tomb.start_minute == 180
    assert all(a.end_minute <= b.start_minute for a, b in zip(acts, acts[1:]))


# --- no restaurant or cafe twice on the trip (a Huế plan ate at one place three times) --------


def hue_food():
    return PlaceResult(places=[
        place("dn", "Hoàng Thành Huế", "museum"), place("td", "Lăng Tự Đức", "tomb"),
        place("kd", "Bún bò Huế Kim Đồng", "fast_food"), place("ct", "Com Tam Dan Da", "restaurant"),
        place("cz", "Cozy Restaurant", "restaurant"), place("lh", "Liên Hoa", "restaurant"),
        place("ni", "Nina's Cafe", "restaurant"), place("hn", "Hạnh", "restaurant"),
        place("lg", "Lago Coffee House", "cafe"), place("nq", "Nhà Quìn", "cafe"),
    ])


def test_a_restaurant_eaten_at_three_times_fails_the_repeat_check():
    repeats = Draft(days=[
        Day(date=D1, activities=[act("kd", 450, 495), act("dn", 540, 690), act("ct", 720, 780),
                                 act("lg", 900, 960), act("cz", 1110, 1170)]),
        Day(date=D2, activities=[act("kd", 450, 495), act("td", 540, 690), act("ct", 720, 780),
                                 act("lg", 900, 960), act("kd", 1110, 1170)]),
    ])
    check = next(c for c in review_draft(repeats, hue_food(), WeatherResult(days=[])) if c.id == "repeats")
    assert not check.passed and check.misses == 3
    assert "Bún bò Huế Kim Đồng (3 lần)" in check.detail and "Lago Coffee House (2 lần)" in check.detail


def test_meal_frames_swap_a_repeated_restaurant_for_an_unused_one():
    from app.agents.rule_scheduler import with_meals

    llm = Draft(days=[
        Day(date=D1, activities=[act("kd", 450, 495), act("dn", 540, 690), act("ct", 720, 780), act("lg", 900, 960),
                                 act("cz", 1110, 1170)]),
        Day(date=D2, activities=[act("kd", 450, 495), act("td", 540, 690), act("ct", 720, 780), act("lg", 900, 960),
                                 act("cz", 1110, 1170)]),
    ])
    fixed = with_meals(llm, hue_food())
    food = [a.place_id for d in fixed.days for a in d.activities if a.place_id not in {"dn", "td"}]
    assert len(food) == len(set(food)) == 8  # 6 meals and 2 cafes, all different
    check = next(c for c in review_draft(fixed, hue_food(), WeatherResult(days=[])) if c.id == "repeats")
    assert check.passed


def test_a_repeat_with_no_other_place_left_passes_and_says_why():
    two = PlaceResult(places=[place("m", "Bảo tàng", "museum"), place("t", "Lăng Tự Đức", "tomb"),
                              place("r", "Quán Cơm", "restaurant")])
    draft = Draft(days=[Day(date=D1, activities=[act("m", 540, 660), act("r", 720, 780)]),
                        Day(date=D2, activities=[act("t", 540, 660), act("r", 720, 780)])])
    check = next(c for c in review_draft(draft, two, WeatherResult(days=[])) if c.id == "repeats")
    assert check.passed and "không còn chỗ cùng loại khác" in check.detail and "Quán Cơm (2 lần)" in check.detail


def test_open_data_keeps_enough_restaurants_for_three_meals_a_day():
    import inspect

    from app.tools.places.open_data_provider import OpenDataProvider

    defaults = inspect.signature(OpenDataProvider).parameters
    assert defaults["meals"].default >= 9 and defaults["cafes"].default >= 3  # 3 days x 3 meals, 1 cafe a day
