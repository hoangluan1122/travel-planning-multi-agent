"""Place names shown with their Vietnamese accents, in the pool and in the schedule alike.

Live AWS 21/12 (Huế, "Biển & thiên nhiên"), after round 4: "Cơm Tấm Dan Da", "Bun bò huế", "Lien Hoa" in the
schedule; "Điêm Phùng Thį", "Hùng Vuong inn", "Meliá Vinpearl Hue" in the places list.
"""

from datetime import date, timedelta

import pytest
from test_self_check import ScriptedLLM
from test_self_check_sync import days, spot

from app.agents.budget import BudgetAgent
from app.agents.itinerary import PlannerAgent
from app.agents.place import PlaceAgent
from app.agents.planning import PlanningOrchestrator
from app.agents.recommendation import RecommendationAgent
from app.agents.weather import WeatherAgent
from app.core.base import Registry
from app.core.models import PlaceResult, TravelPlan, TripRequest
from app.memory.preferences import MemoryAgent
from app.tools.places.osm_places import display_name
from app.tools.places.providers import DemoProvider

FIXED = {
    "Cơm Tấm Dan Da": "Cơm Tấm Dân Dã",  # half accented
    "Bun bò huế": "Bún Bò Huế",
    "Lien Hoa": "Liên Hoa",
    "Điêm Phùng Thį": "Điềm Phùng Thị",  # wrong accents and a stray letter (į)
    "Hùng Vuong inn": "Hùng Vương Inn",
    "Meliá Vinpearl Hue": "Meliá Vinpearl Huế",  # the brand keeps its own spelling
    # Royal tombs, spelled as in the sourced ticket table (app/data/ticket_prices.json).
    "Khai Dinh Tomb": "Khải Định Tomb",
    "Lang Khai Dinh": "Lăng Khải Định",
    "Lăng Minh Mang": "Lăng Minh Mạng",
    "LANG TU DUC": "Lăng Tự Đức",
    "Lang Gia Long": "Lăng Gia Long",
    "Dai Noi": "Đại Nội",
}
ALREADY_RIGHT = ["Bún bò Huế Kim Đồng", "Hoàng Thành Huế", "Cầu Trường Tiền", "Lăng Tự Đức", "Lăng Khải Định",
                 "Cà phê Muối", "Quận An Hải"]  # "Quận" is not "Quán": other accents, another name
BRANDS = ["Hotel Saigon Morin", "The Coffee House", "Meliá Hanoi", "Vinpearl Resort", "KFC", "Lang Co Beach"]


@pytest.mark.parametrize("raw,shown", FIXED.items())
def test_known_unaccented_names_get_their_accents(raw, shown):
    assert display_name(raw) == shown


@pytest.mark.parametrize("name", ALREADY_RIGHT + BRANDS)
def test_names_already_right_and_foreign_brands_are_left_alone(name):
    assert display_name(name) == name


@pytest.mark.parametrize("name", [*FIXED, *FIXED.values(), *ALREADY_RIGHT, *BRANDS, "COM TAM DAN DA"])
def test_accenting_twice_changes_nothing(name):
    once = display_name(name)
    assert display_name(once) == once


# --- the whole plan: pool, schedule, stays and notes ---------------------------------------------------

HUE = [
    spot("thanh", "Hoàng Thành Huế", "museum", lat=16.47, lon=107.58),
    spot("diem", "Điêm Phùng Thį", "museum", lat=16.47, lon=107.58),
    spot("r1", "Bun bò huế", "restaurant", lat=16.47, lon=107.58),
    spot("r2", "Cơm Tấm Dan Da", "restaurant", lat=16.47, lon=107.58),
    spot("r3", "Lien Hoa", "restaurant", lat=16.47, lon=107.58),
    spot("r4", "Bún bò Huế Kim Đồng", "restaurant", lat=16.465, lon=107.59),  # apart from r1: no dedupe
]
STAYS = [spot("h1", "Hùng Vuong inn", "guest_house", lat=16.47, lon=107.58),
         spot("h2", "Meliá Vinpearl Hue", "hotel", lat=16.47, lon=107.58)]


class Provider(DemoProvider):
    async def search(self, trip):  # a cached or older result: names as the source wrote them
        return PlaceResult(places=HUE, stays=STAYS)

    async def search_places(self, query):
        return PlaceResult(places=[])  # Huế has no beach


class BeachPlan:
    async def plan(self, trip, context, previous=None, observations=()):
        from test_planning_pattern import plan_dict

        return TravelPlan.model_validate(plan_dict([("attraction", "biển")]))


async def test_names_are_accented_in_the_pool_the_schedule_the_stays_and_the_notes():
    registry = Registry()
    llm = ScriptedLLM([days([("thanh", 540, 660), ("r2", 720, 780)], [("diem", 540, 660), ("r3", 720, 780)])] * 3)
    for agent in [MemoryAgent(), PlaceAgent(Provider()), WeatherAgent(Provider()), RecommendationAgent(),
                  PlannerAgent(llm), BudgetAgent()]:
        registry.register(agent)
    start = date.today() + timedelta(days=2)
    trip = TripRequest(destination="Huế", start_date=start, end_date=start + timedelta(days=1), travelers=2,
                       budget_vnd=5_000_000, interests=["Biển & thiên nhiên"])
    result = await PlanningOrchestrator(registry, Provider(), BeachPlan()).plan(trip)

    pool = {p.id: p.name for p in result.places}
    assert {i: pool[i] for i in ("diem", "r1", "r2", "r3")} == {
        "diem": "Điềm Phùng Thị", "r1": "Bún Bò Huế", "r2": "Cơm Tấm Dân Dã", "r3": "Liên Hoa"}
    assert pool["thanh"] == "Hoàng Thành Huế" and pool["r4"] == "Bún bò Huế Kim Đồng"  # right ones untouched
    shown = [pool[a.place_id] for d in result.draft.days for a in d.activities]
    assert "Điềm Phùng Thị" in shown and not set(shown) & set(FIXED)  # the schedule reads the same names
    assert [s.name for s in result.stays] == ["Hùng Vương Inn", "Meliá Vinpearl Huế"]
    text = " ".join(result.warnings) + " ".join(c.detail for r in result.self_check.rounds for c in r.checks)
    assert "Điềm Phùng Thị" in text and not any(bad in text for bad in FIXED)  # "gợi ý thay thế" included
    assert {p.id for p in result.places} == {p.id for p in HUE}  # ids never change (order is the ranking's)
