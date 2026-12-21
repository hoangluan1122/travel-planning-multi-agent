"""Shorter days (sights between meals reordered) and the day route API used by the day map."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.agents.day_route import day_km, shorten_routes
from app.core.models import Activity, Day, Draft, Place, PlaceResult, TripRequest
from app.main import Settings, create_app


def place(ident, lon, types=("attraction",)):
    return Place(id=ident, name=ident, address="Huế", latitude=16.46, longitude=lon, source="osm", types=list(types))


# West to east along one street: a(0.00) b(0.01) c(0.02) d(0.03); lunch at the far east end.
PLACES = [place("a", 107.50), place("b", 107.51), place("c", 107.52), place("d", 107.53),
          place("lunch", 107.54, ["restaurant"])]
BY_ID = {p.id: p for p in PLACES}


TRIP_DAY = date.today() + timedelta(days=2)  # a trip may not start in the past: never a fixed date


def day(*stops):
    return Day(date=TRIP_DAY, activities=[Activity(place_id=i, start_minute=s, end_minute=e) for i, s, e in stops])


def test_zigzag_morning_is_straightened_and_lunch_keeps_its_time():
    # Planned c, a, d, b (back and forth) with a 15-minute gap between visits, then lunch at 12:00.
    zigzag = day(("c", 480, 540), ("a", 555, 645), ("d", 660, 690), ("b", 705, 715), ("lunch", 720, 780))
    out = shorten_routes(Draft(days=[zigzag]), PLACES).days[0]
    assert [a.place_id for a in out.activities] == ["a", "b", "c", "d", "lunch"]
    assert day_km(out, BY_ID) < day_km(zigzag, BY_ID)
    # Each sight keeps its own visit length; the stretch starts at 08:00. d, 1 km from lunch, would end at
    # 11:55 with lunch at 12:00: it ends 10 minutes earlier so there is time to get there.
    lengths = {a.place_id: a.end_minute - a.start_minute for a in out.activities}
    assert lengths == {"a": 90, "b": 10, "c": 60, "d": 25, "lunch": 60}
    assert out.activities[0].start_minute == 480 and out.activities[3].end_minute == 710
    assert out.activities[-1].start_minute == 720  # lunch untouched
    assert all(x.end_minute <= y.start_minute for x, y in zip(out.activities, out.activities[1:]))


def test_meals_are_never_moved_and_a_good_order_is_left_alone():
    # Already shortest: west to east up to lunch at the east end, then back west in the afternoon.
    planned = day(("a", 480, 540), ("b", 560, 620), ("lunch", 720, 780), ("d", 840, 900), ("c", 920, 980))
    assert shorten_routes(Draft(days=[planned]), PLACES).days[0] == planned
    # The afternoon the other way round would be fixed, and lunch would still not move.
    swapped = day(("a", 480, 540), ("b", 560, 620), ("lunch", 720, 780), ("c", 840, 900), ("d", 920, 980))
    out = shorten_routes(Draft(days=[swapped]), PLACES).days[0]
    assert [a.place_id for a in out.activities] == ["a", "b", "lunch", "d", "c"] and out.activities[2] == swapped.activities[2]


def test_unknown_places_are_left_as_planned():
    planned = day(("c", 480, 540), ("ghost", 560, 620), ("a", 640, 700))
    assert shorten_routes(Draft(days=[planned]), PLACES).days[0] == planned


AUTH = {"Authorization": "Bearer route-token"}
STOPS = {"stops": [{"latitude": 16.4698, "longitude": 107.5786}, {"latitude": 16.4537, "longitude": 107.5446}]}


def test_route_api_draws_straight_lines_in_demo_mode():
    with TestClient(create_app(Settings(_env_file=None, travelmate_api_token="route-token"))) as c:
        r = c.post("/api/v1/route", json=STOPS, headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["source"] == "straight" and 3500 < body["distance_m"] < 4500 and body["duration_s"] is None
        assert body["line"] == [[16.4698, 107.5786], [16.4537, 107.5446]] and len(body["legs"]) == 1
        assert c.post("/api/v1/route", json=STOPS).status_code == 401
        assert c.post("/api/v1/route", json={"stops": STOPS["stops"][:1]}, headers=AUTH).status_code == 422
        assert c.post("/api/v1/route", json={"stops": [{"latitude": 99, "longitude": 1}] * 2}, headers=AUTH).status_code == 422


def test_route_api_uses_the_road_route_and_falls_back_when_it_fails():
    from datetime import UTC, datetime

    from app.api.plans import create_plans_router
    from app.core.base import AgentError
    from app.specialists.routing import LineString, RoadPath

    class Roads:
        fail = False

        async def route(self, points, radius_m=200):
            assert radius_m is None  # the map snaps to the nearest road
            if self.fail:
                raise AgentError("down")
            return RoadPath(point_ids=[p.id for p in points], distance_m=5730, duration_seconds=600,
                            geometry=LineString(coordinates=[(107.5786, 16.4698), (107.56, 16.46), (107.5446, 16.4537)]),
                            leg_durations_seconds=[600], leg_distances_m=[5730], fetched_at=datetime.now(UTC),
                            source="https://router.example")

    from fastapi import FastAPI

    from app.api.deps import ApiDeps
    from app.memory.store import Store

    roads = Roads()
    settings = Settings(_env_file=None, travelmate_api_token="route-token")
    app = FastAPI()
    app.include_router(create_plans_router(ApiDeps(settings, Store(":memory:")), None, None, None, None, roads))
    with TestClient(app) as c:
        body = c.post("/api/v1/route", json=STOPS, headers=AUTH).json()
        assert body["source"] == "road" and body["distance_m"] == 5730 and body["duration_s"] == 600
        assert body["line"][1] == [16.46, 107.56] and body["legs"] == [{"distance_m": 5730, "duration_s": 600}]
        roads.fail = True
        assert c.post("/api/v1/route", json=STOPS, headers=AUTH).json()["source"] == "straight"


def test_plans_come_back_with_shortened_days():
    """The demo pipeline goes through plan_response, so every orchestrator's plan is shortened."""
    from app.agents.orchestrator import plan_response
    from app.core.models import BudgetResult, Context, WeatherResult

    zigzag = Draft(days=[day(("c", 480, 540), ("a", 555, 645), ("d", 660, 690), ("b", 705, 715))])
    trip = TripRequest(destination="Huế", start_date=TRIP_DAY, end_date=TRIP_DAY,
                       travelers=2, budget_vnd=5_000_000)
    assert trip  # a valid request for the same day
    response = plan_response(Context(), "demo", zigzag, PlaceResult(places=PLACES), WeatherResult(),
                             BudgetResult.model_construct(total_high_vnd=1))
    assert [a.place_id for a in response.draft.days[0].activities] == ["a", "b", "c", "d"]


# --- Opening hours (OpenStreetMap) -------------------------------------------------------------

def test_opening_hours_common_forms():
    from app.tools.places.opening_hours import open_at, opens_after

    tue, sun = 1, 6
    assert open_at("24/7", tue, 180) is True
    assert open_at("Mo-Su 07:00-22:00", tue, 21 * 60) is True and open_at("Mo-Su 07:00-22:00", tue, 23 * 60) is False
    lunch_break = "Mo-Fr 08:00-12:00,13:30-17:00; Sa,Su off"
    assert open_at(lunch_break, tue, 12 * 60 + 30) is False and opens_after(lunch_break, tue, 12 * 60 + 30) == 13 * 60 + 30
    assert open_at(lunch_break, sun, 10 * 60) is False
    assert open_at("18:00-02:00", 2, 60) is True  # Wednesday 01:00, still Tuesday night's opening
    assert open_at("Mo-Sa 09:00-17:00", sun, 600) is None  # Sunday not covered: no guess
    assert open_at("sunrise-sunset", tue, 600) is None and open_at("", tue, 600) is None


def test_a_sight_is_not_planned_while_it_is_closed():
    """The Huế case: the museum closes for lunch until 13:30 but was planned at 12:30. Swapping with the
    citadel (open all day) makes both open on arrival, even though the path is not shorter."""
    citadel = place("citadel", 107.50).model_copy(update={"opening_hours_raw": "Mo-Su 07:00-17:30"})
    museum = place("museum", 107.51).model_copy(update={"opening_hours_raw": "Tu-Su 07:00-11:30,13:30-17:00"})
    lunch = place("lunch", 107.52, ["restaurant"])
    places = [citadel, museum, lunch]
    tuesday = date(2026, 12, 8)
    planned = Day(date=tuesday, activities=[Activity(place_id="citadel", start_minute=540, end_minute=720),
                                            Activity(place_id="museum", start_minute=750, end_minute=870),
                                            Activity(place_id="lunch", start_minute=900, end_minute=960)])
    out = shorten_routes(Draft(days=[planned]), places).days[0]
    assert [(a.place_id, a.start_minute) for a in out.activities] == [("museum", 540), ("citadel", 690), ("lunch", 900)]

    from app.agents.day_route import closed_warnings

    assert closed_warnings(Draft(days=[out]), places) == []
    stuck = Draft(days=[Day(date=tuesday, activities=[Activity(place_id="museum", start_minute=750, end_minute=870)])])
    assert closed_warnings(stuck, places) == [
        "museum: lịch đến lúc 12:30 ngày 08/12, nhưng theo giờ trên OpenStreetMap nơi này mở lúc 13:30."]


# --- travel time between stops (Huế: the royal tombs are far apart) ---------------------------


def test_two_far_apart_stops_are_not_back_to_back():
    from app.agents.day_route import travel_minutes

    tombs = [place("tu_duc", 107.5627), place("minh_mang", 107.5741), place("noon", 107.5797, ["restaurant"])]
    tombs[1] = tombs[1].model_copy(update={"latitude": 16.3876})  # Lăng Minh Mạng, ~9 km south of Tự Đức
    by_id = {p.id: p for p in tombs}
    planned = day(("tu_duc", 480, 600), ("minh_mang", 605, 700), ("noon", 720, 780))
    out = shorten_routes(Draft(days=[planned]), tombs).days[0].activities
    trip = travel_minutes(by_id["tu_duc"], by_id["minh_mang"])
    assert trip >= 25
    assert {a.place_id for a in out} == {"tu_duc", "minh_mang", "noon"} and out[-1].start_minute == 720
    for here, there in zip(out, out[1:]):  # the tombs 5 minutes apart now have the drive between them
        assert there.start_minute - here.end_minute >= travel_minutes(by_id[here.place_id], by_id[there.place_id])


def test_unknown_places_keep_the_planned_times():
    planned = day(("x", 480, 540), ("y", 545, 600))  # not in the place list: no distance, nothing moves
    assert shorten_routes(Draft(days=[planned]), PLACES).days[0] == planned
