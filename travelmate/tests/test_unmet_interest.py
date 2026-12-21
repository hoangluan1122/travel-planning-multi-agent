"""A stated interest the destination has no place for is reported, never swapped for another wish.

Live AWS 21/12: Huế with "Biển & thiên nhiên". The search for "biển" found nothing, the planner searched
"quán" instead, and the self-check then checked "quán", with no word to the traveller about the beach.
"""

from datetime import date, timedelta

from test_self_check import ScriptedLLM
from test_self_check_sync import days, spot

from app.agents.budget import BudgetAgent
from app.agents.itinerary import PlannerAgent
from app.agents.place import PlaceAgent
from app.agents.planning import PlanningOrchestrator, unmet_interests
from app.agents.recommendation import RecommendationAgent
from app.agents.weather import WeatherAgent
from app.core.base import Registry
from app.core.models import PlaceResult, TravelPlan, TripRequest
from app.memory.preferences import MemoryAgent
from app.tools.places.providers import DemoProvider

HUE = [
    spot("thanh", "Hoàng Thành Huế", "museum", lat=16.47, lon=107.58),
    spot("lang", "Lăng Tự Đức", "tomb", lat=16.46, lon=107.57),
    spot("r1", "Bún bò Huế Kim Đồng", "restaurant", lat=16.47, lon=107.58),
    spot("r2", "Cơm hến Hoa Đông", "restaurant", lat=16.47, lon=107.58),
    spot("r3", "Bánh bèo Bà Đỏ", "restaurant", lat=16.47, lon=107.58),
]


class Provider(DemoProvider):
    async def search(self, trip):
        return PlaceResult(places=HUE)

    async def search_places(self, query):  # Huế has no beach in the data; "quán" finds a restaurant
        return PlaceResult(places=[] if "biển" in query.keyword else [HUE[3]])


class BeachThenFood:
    """The live planner: "biển" first; once it comes back empty, "quán" instead."""

    async def plan(self, trip, context, previous=None, observations=()):
        from test_planning_pattern import plan_dict

        return TravelPlan.model_validate(plan_dict([("attraction", "biển")] if previous is None
                                                   else [("restaurant", "quán")]))


async def plan_hue(interests):
    registry = Registry()
    for agent in [MemoryAgent(), PlaceAgent(Provider()), WeatherAgent(Provider()), RecommendationAgent(),
                  PlannerAgent(ScriptedLLM([days([("thanh", 540, 660)], [("lang", 540, 660)])] * 3)), BudgetAgent()]:
        registry.register(agent)
    start = date.today() + timedelta(days=2)
    trip = TripRequest(destination="Huế", start_date=start, end_date=start + timedelta(days=1),
                       travelers=2, budget_vnd=5_000_000, interests=interests)
    return await PlanningOrchestrator(registry, Provider(), BeachThenFood()).plan(trip)


async def test_hue_with_the_beach_says_the_beach_is_not_met_and_keeps_the_wish():
    result = await plan_hue(["Biển & thiên nhiên"])
    report = result.self_check
    for rnd in report.rounds:  # every draft is marked: no revision could have added a beach
        beach = next(c for c in rnd.checks if c.id == "wish:bien")
        assert not beach.passed and "Chưa đáp ứng sở thích “Biển”" in beach.detail and "Huế" in beach.detail
    assert not report.final_passed
    assert not any(c.passed and "Biển" in c.label for r in report.rounds for c in r.checks)
    note = result.warnings[0]
    assert note.startswith("Huế không có địa điểm cho “Biển” trong dữ liệu nên lịch này chưa xếp biển; gợi ý thay thế:")
    assert "Hoàng Thành Huế" in note and "Bún bò" not in note  # the plan's sights, not its meals
    assert result.status == "draft_unverified"


async def test_an_interest_the_data_answers_is_not_reported():
    result = await plan_hue(["Ẩm thực"])
    assert not any(c.id == "wish:bien" for r in result.self_check.rounds for c in r.checks)
    assert not any("không có địa điểm cho" in w for w in result.warnings)


def test_only_interest_parts_with_nothing_but_empty_searches_are_unmet():
    assert unmet_interests(["Biển & thiên nhiên", "Văn hóa"], ["thiên nhiên", "quán"], ["biển", "nature"]) \
        == [("Biển", "biển")]  # "thiên nhiên" was found; "Văn hóa" was never searched, so nothing is claimed
    assert unmet_interests(["Biển & thiên nhiên"], ["bãi biển"], ["biển"]) == []  # another search found a beach
    assert unmet_interests(["Biển & thiên nhiên"], [], ["Biển & thiên nhiên"]) \
        == [("Biển", "Biển & thiên nhiên"), ("thiên nhiên", "Biển & thiên nhiên")]
