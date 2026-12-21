"""The self-check shown is the self-check of the plan returned, and long empty stretches are filled or explained.

Đà Nẵng, "Biển & thiên nhiên": the plan had Mỹ Khê but its self-check said no beach was scheduled. The
targeted search found one map entry of the beach, the broad search a richer one; de-duplication kept the
richer entry, and the wish only accepted the targeted entry's id.
"""

from datetime import timedelta

from test_planning import payload
from test_self_check import ScriptedLLM, act

from app.agents.budget import BudgetAgent
from app.agents.day_route import fill_gaps, free_time, travel_minutes
from app.agents.itinerary import PlannerAgent
from app.agents.place import PlaceAgent
from app.agents.planning import PlanningOrchestrator
from app.agents.recommendation import RecommendationAgent
from app.agents.self_check import review_draft
from app.agents.weather import WeatherAgent
from app.core.base import Registry
from app.core.models import Day, Draft, Place, PlaceResult, TravelPlan, TripRequest, WeatherResult
from app.memory.preferences import MemoryAgent
from app.tools.places.providers import DemoProvider


def spot(ident, name, kind, lat=16.06, lon=108.24, **extra):
    return Place(id=ident, name=name, address="Đà Nẵng", latitude=lat, longitude=lon, source="t", types=[kind], **extra)


BROAD = [
    spot("osm:my-khe", "Bãi biển Mỹ Khê", "beach", opening_hours_raw="24/7"),  # richer: kept by de-duplication
    spot("m", "Bảo tàng Chăm", "museum", lat=16.06, lon=108.223), spot("cau", "Cầu Rồng", "attraction", lon=108.227),
    spot("m2", "Bảo tàng Đà Nẵng", "museum", lon=108.222),
    spot("r1", "Quán Bé Mặn", "restaurant"), spot("r2", "Bún chả cá 109", "restaurant"),
    spot("r3", "Mì Quảng Bà Mua", "restaurant"),
]


class Provider(DemoProvider):
    async def search(self, trip):
        return PlaceResult(places=BROAD)

    async def search_places(self, query):  # the targeted "biển" search: the same beach, another map entry
        return PlaceResult(places=[spot("photon:my-khe", "Bãi biển Mỹ Khê", "beach")])


class BeachPlan:
    async def plan(self, trip, context, previous=None, observations=()):
        from test_planning_pattern import plan_dict

        return TravelPlan.model_validate(plan_dict([("attraction", "biển")]))


def plan_with(llm):
    registry = Registry()
    for agent in [MemoryAgent(), PlaceAgent(Provider()), WeatherAgent(Provider()), RecommendationAgent(),
                  PlannerAgent(llm), BudgetAgent()]:
        registry.register(agent)
    return PlanningOrchestrator(registry, Provider(), BeachPlan()).plan(TripRequest(**payload()))


def days(*stops_per_day):
    def build(data):
        return Draft(days=[Day(date=data.trip.start_date + timedelta(days=i), activities=[act(*s) for s in stops])
                           for i, stops in enumerate(stops_per_day)])
    return build


def chosen(report):
    return next(r for r in report.rounds if r.round == report.chosen_round).checks


async def test_a_plan_with_the_beach_passes_the_beach_wish():
    llm = ScriptedLLM([days([("osm:my-khe", 540, 660)], [("m", 540, 660)])] * 3)
    result = await plan_with(llm)
    assert any(a.place_id == "osm:my-khe" for d in result.draft.days for a in d.activities)
    wish = next(c for c in chosen(result.self_check) if c.id.startswith("wish:"))
    assert wish.passed, wish.detail
    checks = chosen(result.self_check)
    assert result.self_check.final_passed == all(c.passed for c in checks)
    assert [c.model_dump() for c in checks] == [c.model_dump() for c in review_draft(
        result.draft, PlaceResult(places=result.places), result.weather, [("“biển”", "biển", {"osm:my-khe"})])]


async def test_a_plan_without_the_beach_fails_the_beach_wish_and_the_overall_check(monkeypatch):
    monkeypatch.setattr("app.agents.planning.fill_gaps", lambda draft, places, weather=None: draft)
    llm = ScriptedLLM([days([("m", 540, 660)], [("cau", 540, 660)])] * 3)
    result = await plan_with(llm)
    assert not any(a.place_id.endswith("my-khe") for d in result.draft.days for a in d.activities)
    wish = next(c for c in chosen(result.self_check) if c.id.startswith("wish:"))
    assert not wish.passed and not result.self_check.final_passed
    assert result.status == "draft_unverified"


# --- long empty stretches -------------------------------------------------------------------


def test_a_long_gap_is_filled_with_an_unused_place_nearby():
    places = BROAD
    afternoon = Draft(days=[Day(date=payload_date(), activities=[
        act("r1", 720, 780), act("cau", 840, 960), act("r2", 1110, 1170)])])
    out = fill_gaps(afternoon, places).days[0].activities
    by_id = {p.id: p for p in places}
    assert len(out) == 4 and out[2].place_id in {"m", "m2", "osm:my-khe"}  # 16:00-18:30 now has a sight
    for a, b in zip(out, out[1:]):
        free = b.start_minute - a.end_minute - travel_minutes(by_id[a.place_id], by_id[b.place_id])
        assert 0 <= free <= 90


def test_no_gap_of_60_minutes_or_more_is_left_without_a_reason():
    only_food = [spot("r1", "Quán Bé Mặn", "restaurant"), spot("r2", "Bún chả cá 109", "restaurant")]
    lunch_to_dinner = Draft(days=[Day(date=payload_date(), activities=[act("r1", 720, 780), act("r2", 1110, 1170)])])
    out = fill_gaps(lunch_to_dinner, only_food)  # nothing left to add, and a meal is not stretched
    assert out == lunch_to_dinner
    [note] = free_time(out, only_food)
    assert (note.start_minute, note.end_minute) == (13 * 60 + 5, 18 * 60 + 30)
    assert note.reason == "Nghỉ ngơi / về khách sạn trước bữa tối"
    filled = fill_gaps(lunch_to_dinner, BROAD)
    by_id = {p.id: p for p in BROAD}
    labelled = {(n.start_minute, n.end_minute) for n in free_time(filled, BROAD)}
    for a, b in zip(filled.days[0].activities, filled.days[0].activities[1:]):
        start = a.end_minute + travel_minutes(by_id[a.place_id], by_id[b.place_id])
        assert b.start_minute - start < 60 or (start, b.start_minute) in labelled


def test_an_hour_and_a_half_before_dinner_is_labelled():
    """Live AWS 21/12: 17:00-18:30 before dinner was blank (not over 90 minutes, so no note)."""
    stops = [spot("m", "Bảo tàng Cổ vật", "museum"), spot("r2", "Bún chả cá 109", "restaurant"),
             spot("r1", "Quán Bé Mặn", "restaurant")]
    by_id = {p.id: p for p in stops}
    end = 18 * 60 + 30 - 90 - travel_minutes(by_id["m"], by_id["r2"])
    day_plan = Draft(days=[Day(date=payload_date(), activities=[act("r1", 720, 780), act("m", 810, end),
                                                                 act("r2", 1110, 1170)])])
    [note] = free_time(day_plan, stops)
    assert note.end_minute - note.start_minute == 90 and note.reason == "Nghỉ ngơi / về khách sạn trước bữa tối"
    assert free_time(day_plan, stops)[0].date == day_plan.days[0].date


def payload_date():
    return TripRequest(**payload()).start_date


def test_rain_keeps_the_filler_indoors():
    from app.core.models import WeatherDay

    rainy = WeatherResult(days=[WeatherDay(date=payload_date(), weather_code=63)])
    gap = Draft(days=[Day(date=payload_date(), activities=[act("r1", 720, 780), act("r2", 1110, 1170)])])
    added = {a.place_id for a in fill_gaps(gap, BROAD, rainy).days[0].activities} - {"r1", "r2"}
    assert added and "osm:my-khe" not in added


async def test_a_worse_last_revision_does_not_speak_for_the_plan(monkeypatch):
    # Round 2 has the beach (one other problem), round 3 drops it: round 2 is returned and its checks are shown.
    monkeypatch.setattr("app.agents.planning.fill_gaps", lambda draft, places, weather=None: draft)
    llm = ScriptedLLM([
        days([("m", 540, 660)], [("cau", 540, 660)]),
        days([("osm:my-khe", 540, 660), ("m", 840, 960)], [("m", 540, 660)]),  # m twice, m2 unused: repeats fails
        days([("m", 540, 660)], [("cau", 540, 660)]),
    ])
    result = await plan_with(llm)
    report = result.self_check
    assert report.chosen_round == 2 and report.rounds[-1].round == 3
    last = {c.id: c.passed for c in report.rounds[-1].checks}
    assert last["wish:bien"] is False  # history keeps what round 3 got wrong ...
    shown = {c.id: c.passed for c in chosen(report)}
    assert shown["wish:bien"] is True  # ... but the plan returned, and its checks, are round 2's
    assert any(a.place_id == "osm:my-khe" for d in result.draft.days for a in d.activities)
    assert report.final_passed == all(shown.values())
