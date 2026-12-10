"""What the AI assistant says: places near a landmark, weather with temperatures and what to bring,
opening hours from OpenStreetMap, and passages looked up before the guide's model starts."""

from datetime import date, datetime, timedelta

import httpx
import pytest
from test_chat import FixedConcierge, Orchestrator, Provider
from test_weather_met import met_transport

from app.agents.concierge import (
    NEAR_WORDS,
    ChatService,
    Decision,
    HandOff,
    PlaceQuery,
    TripSlots,
    forecast_day,
    packing_tip,
    past_weather,
)
from app.agents.guide import KnowledgeBase, hours_text
from app.core.models import Place, TypicalWeather, WeatherDay, WeatherResult
from app.tools.weather_met import MetNorway

DAI_NOI = (16.4698, 107.5786)


def at(ident, name, metres_north, kind="cafe"):
    """A place this many metres north of Đại Nội (1° latitude ≈ 111 km)."""
    return Place(id=ident, name=name, address="a", latitude=DAI_NOI[0] + metres_north / 111_000,
                 longitude=DAI_NOI[1], source="t", types=[kind])


class NearProvider(Provider):
    def __init__(self):
        super().__init__()
        self.found = {
            "Đại Nội": [at("osm:way/1", "Đại Nội Huế", 0, "attraction")],
            "cà phê": [at("c3", "Cà phê xa", 4000), at("c1", "Cà phê sát cổng", 200), at("c2", "Cà phê Thành Nội", 900)],
        }


def hand(agent, **extra):
    return Decision(action="hand_off", hand_off=HandOff(agent=agent, reason="test.", **extra))


async def test_near_a_landmark_sorts_by_distance_and_drops_far_places():
    concierge = FixedConcierge(hand("place_finder", slots=TripSlots(destination="Huế"), place_query=PlaceQuery(
        category="restaurant", keyword="cà phê gần Đại Nội", near="Đại Nội")))
    provider = NearProvider()
    _, reply = await ChatService(Orchestrator(), provider, concierge).handle(None, "gần Đại Nội có quán cà phê nào")
    assert [p.name for p in reply.places] == ["Cà phê sát cổng", "Cà phê Thành Nội"]  # 4 km away is not "gần"
    assert "quán cà phê gần Đại Nội Huế" in reply.text and "(~200 m)" in reply.text
    assert ("Huế", "restaurant", "cà phê") in provider.queries  # "gần Đại Nội" never reaches the keyword


def test_location_words_are_cut_from_the_keyword():
    assert NEAR_WORDS.sub(" ", "cà phê gần Đại Nội").strip() == "cà phê"
    assert NEAR_WORDS.sub(" ", "hải sản").strip() == "hải sản"


async def test_unknown_landmark_still_answers_and_says_so():
    concierge = FixedConcierge(hand("place_finder", slots=TripSlots(destination="Huế"), place_query=PlaceQuery(
        category="restaurant", keyword="cà phê", near="Chỗ Không Có")))
    _, reply = await ChatService(Orchestrator(), NearProvider(), concierge).handle(None, "cà phê gần chỗ không có")
    assert len(reply.places) == 3 and "không tìm thấy vị trí “Chỗ Không Có”" in reply.text


def test_forecast_day_shows_temperature_and_rain_chance():
    day = WeatherDay(date=date(2026, 12, 12), weather_code=61, temp_min_c=22, temp_max_c=27, rain_chance=60)
    assert forecast_day(day) == "12/12: mưa, 22–27°C, khả năng mưa 60%"
    assert forecast_day(WeatherDay(date=date(2026, 12, 12), weather_code=0)) == "12/12: trời quang"


def sapa_january():
    return [TypicalWeather(date=date(2027, 1, d), years=5, rainy_years=1, temp_min_c=7 + d % 3, temp_max_c=16)
            for d in range(8, 22)]


def test_a_long_span_is_one_summary_line_not_fourteen_days():
    text = past_weather(sapa_january(), "Sa Pa")
    assert text.startswith("Cùng kỳ (08/01–21/01) 5 năm trước ở Sa Pa: khoảng 20% số ngày có mưa")
    assert "đêm lạnh nhất khoảng 7°C" in text and "08/01:" not in text


def test_packing_tip_follows_cold_heat_and_rain():
    assert "áo khoác dày" in packing_tip([], sapa_january())
    hot_wet = [WeatherDay(date=date(2027, 6, 1), weather_code=81, temp_min_c=27, temp_max_c=36)]
    tip = packing_tip(hot_wet, [])
    assert "kem chống nắng" in tip and "áo mưa" in tip and "áo khoác" not in tip
    assert packing_tip([WeatherDay(date=date(2027, 3, 1), weather_code=1, temp_min_c=22, temp_max_c=28)], []) is None


class MonthProvider(Provider):
    async def forecast(self, trip):
        self.asked = (trip.start_date, trip.end_date)
        return WeatherResult(typical=sapa_january())


async def test_a_month_question_uses_its_own_dates_and_answers_what_to_bring():
    start = date.today() + timedelta(days=40)
    concierge = FixedConcierge(hand("weather_advisor", slots=TripSlots(destination="Sa Pa"),
                                    period_start=start, period_end=start + timedelta(days=30)))
    provider = MonthProvider()
    session, reply = await ChatService(Orchestrator(), provider, concierge).handle(
        None, "đi Sa Pa tháng 1 có lạnh không, nên mang gì")
    assert provider.asked == (start, start + timedelta(days=13))  # the forecast takes at most 14 days
    assert "Nên mang: áo khoác dày" in reply.text and "không phải dự báo" in reply.text
    assert session.slots.start_date is None  # a weather question does not become the trip's dates


async def test_met_norway_days_carry_temperatures():
    day = date.today() + timedelta(days=1)
    series = []
    for hour_utc, temp in [(0, 18.4), (6, 24.6), (12, 21.0)]:
        t = datetime(day.year, day.month, day.day, hour_utc)
        series.append({"time": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": {
            "instant": {"details": {"air_temperature": temp}},
            "next_6_hours": {"summary": {"symbol_code": "cloudy"}, "details": {"precipitation_amount": 0}}}})
    days = await MetNorway(transport=met_transport(series)).daily(16.46, 107.59)
    assert (days[day].temp_min_c, days[day].temp_max_c) == (18.4, 24.6)


def test_opening_hours_read_in_vietnamese():
    assert hours_text("Mo-Sa 07:30-17:30; Su 06:30-17:30") == "Thứ Hai–Thứ Bảy 07:30–17:30; Chủ nhật 06:30–17:30"
    assert hours_text("Mo-Su 08:00-18:00; PH off") == "Thứ Hai–Chủ nhật 08:00–18:00; ngày lễ nghỉ"


async def test_hours_come_from_openstreetmap_with_a_link():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[
            {"name": "Cổng vé", "osm_type": "node", "osm_id": 1, "extratags": {}},
            {"name": "Chùa Thiên Mụ", "osm_type": "way", "osm_id": 42, "extratags": {"opening_hours": "Mo-Su 08:00-18:00"}},
        ])

    found = await KnowledgeBase(transport=httpx.MockTransport(handler)).search("Chùa Thiên Mụ", "hours", "Huế")
    assert found == [("Giờ mở cửa Chùa Thiên Mụ", "https://www.openstreetmap.org/way/42",
                      "Giờ mở cửa của Chùa Thiên Mụ theo OpenStreetMap: Thứ Hai–Chủ nhật 08:00–18:00 (dữ liệu cộng "
                      "đồng, nên kiểm tra lại trước khi đi).", "hours")]
    assert seen[0].url.params["q"] == "Chùa Thiên Mụ, Huế"


async def test_hours_source_down_gives_nothing_not_an_error():
    base = KnowledgeBase(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    assert await base.search("Lăng Tự Đức", "hours", "Huế") == []


class CountingBase:
    def __init__(self):
        self.queries = []

    async def search(self, query, source, destination=None):
        self.queries.append((query, source))
        return [(f"{source} {query}", "https://x", f"{source} nói về {query}.", source)]


async def test_guide_looks_up_the_named_place_before_the_model_starts():
    pytest.importorskip("agent_framework")
    import json

    from scripted_llm import ScriptedClient

    from app.agents.guide import KnowledgeAgent
    from app.core.base import Context

    answer = {"status": "answered", "text": "Có nói về lăng.", "citations": ["w2"]}
    client = ScriptedClient([{"name": "submit_answer", "args": {"answer_json": json.dumps(answer)}}])
    base = CountingBase()
    result = await KnowledgeAgent(base, lambda: client).ask("Lăng Tự Đức mấy giờ mở cửa?", Context(), "Huế")
    assert sorted(base.queries) == [("Lăng Tự Đức", "hours"), ("Lăng Tự Đức", "tickets"), ("Lăng Tự Đức", "wikipedia")]
    assert result.answered_by == "llm" and result.citations[0].source == "wikipedia"



def test_without_the_model_where_to_go_asks_the_guide_and_a_month_gets_its_dates():
    from app.agents.concierge import ChatSession, month_period, rule_decision

    decision = rule_decision(ChatSession(), "tôi muốn đi biển 3 ngày, đi đâu được?")
    assert decision.hand_off.agent == "guide_advisor"
    weather = rule_decision(ChatSession(), "đi Sa Pa tháng 1 có lạnh không, nên mang gì").hand_off
    start, end = month_period("tháng 1")
    assert weather.agent == "weather_advisor" and (weather.period_start, weather.period_end) == (start, end)
    assert (start.month, start.day, (end - start).days) == (1, 8, 13) and start > date.today()
    assert month_period("tháng 12 này") == month_period("tháng 12") and month_period("hôm nay") == (None, None)


async def test_where_to_go_suggests_destinations_with_sources():
    concierge = FixedConcierge(hand("guide_advisor", question="tôi muốn đi biển 3 ngày, đi đâu được?"))
    _, reply = await ChatService(Orchestrator(), Provider(), concierge).handle(None, "tôi muốn đi biển 3 ngày, đi đâu được?")
    assert reply.text.startswith("Gợi ý cho chuyến đi biển 3 ngày: Nha Trang")
    assert all(c.url.startswith("https://en.wikivoyage.org/wiki/") for c in reply.citations) and len(reply.citations) == 4


def test_every_idea_has_a_source_and_suits_at_most_its_days():
    from app.agents.concierge import destination_ideas, load_ideas

    assert all(d["source"].startswith("https://en.wikivoyage.org/wiki/") and d["kinds"] for d in load_ideas())
    one_day = destination_ideas("đi 1 ngày đi đâu")
    assert "Phú Quốc" not in one_day.text and "Hội An" in one_day.text


class LandmarkBase:
    async def landmark(self, name, destination):
        return ("Hoàng Thành Huế", *DAI_NOI)


async def test_a_landmark_the_place_search_misses_is_found_on_the_map():
    from types import SimpleNamespace

    concierge = FixedConcierge(hand("place_finder", slots=TripSlots(destination="Huế"), place_query=PlaceQuery(
        category="restaurant", keyword="cà phê", near="Đại Nội")))
    provider = NearProvider()
    provider.found.pop("Đại Nội")  # the place search does not know the name
    service = ChatService(Orchestrator(), provider, concierge, guide=SimpleNamespace(base=LandmarkBase()))
    _, reply = await service.handle(None, "gần Đại Nội có quán cà phê nào")
    assert [p.name for p in reply.places] == ["Cà phê sát cổng", "Cà phê Thành Nội"]
    assert "gần Hoàng Thành Huế" in reply.text


async def test_weather_reads_the_place_from_the_question_when_the_model_leaves_it_out():
    start = date.today() + timedelta(days=40)
    concierge = FixedConcierge(hand("weather_advisor", period_start=start, period_end=start + timedelta(days=13)))
    provider = MonthProvider()
    session, reply = await ChatService(Orchestrator(), provider, concierge).handle(
        None, "đi Sa Pa tháng 1 có lạnh không, nên mang gì")
    assert session.slots.destination == "Sa Pa" and "Nên mang: áo khoác dày" in reply.text


def test_without_the_model_the_place_after_weather_and_a_plan_with_a_budget_are_understood():
    from app.agents.concierge import ChatSession, rule_decision

    weather = rule_decision(ChatSession(), "Thời tiết Đà Lạt ngày 20/12?").hand_off
    assert weather.agent == "weather_advisor" and weather.slots.destination == "Đà Lạt"
    plan = rule_decision(ChatSession(), "Lên lịch 3 ngày ở Đà Lạt cho 2 người, ngân sách 5 triệu")
    assert plan.hand_off.agent == "trip_planner" and plan.hand_off.slots.budget_vnd == 5_000_000
    cost = rule_decision(ChatSession(), "lịch trình này chi phí bao nhiêu")
    assert cost.hand_off.agent == "budget_advisor"


@pytest.mark.parametrize("question", [
    "Thời tiết Đà Lạt ngày 20/12 thế nào?",
    "thời tiết đà lạt ngày 20/12 thế nào",
    "Đà Lạt ngày 20/12 thời tiết thế nào?",
    "Cho mình hỏi thời tiết ở Đà Lạt ngày 20/12",
])
async def test_demo_weather_question_with_a_place_never_asks_where(question):
    # Old bug: the demo chat answered "Bạn muốn xem thời tiết ở đâu?" although the question named the place.
    _, reply = await ChatService(Orchestrator(), Provider()).handle(None, question)
    assert reply.agent == "weather_advisor" and "ở đâu" not in reply.text
    from app.agents.concierge import extract_slots

    assert extract_slots(question).destination == "Đà Lạt"


@pytest.mark.parametrize(("question", "agent"), [
    # Old bug: the word "ngân sách" sent a request for a plan to the budget advisor.
    ("Ngân sách 5 triệu, đi Đà Lạt 3 ngày cho 2 người", "trip_planner"),
    ("Lịch trình Đà Lạt 3 ngày ngân sách 5 triệu", "trip_planner"),
    ("Với ngân sách 5 triệu, lên kế hoạch đi Đà Lạt 3 ngày tiết kiệm", "trip_planner"),
    ("Lên lịch 3 ngày ở Đà Lạt cho 2 người, ngân sách 5 triệu", "trip_planner"),
    # Questions about money still go to the budget advisor.
    ("Ngân sách 5 triệu có đủ không?", "budget_advisor"),
    ("Đi Đà Lạt 3 ngày ngân sách 5 triệu có đủ không?", "budget_advisor"),
    ("lịch trình này chi phí bao nhiêu", "budget_advisor"),
    # And other specialists keep their questions.
    ("Đi Đà Lạt 3 ngày thời tiết thế nào?", "weather_advisor"),
])
def test_demo_router_reads_a_budget_as_a_plan_detail(question, agent):
    from app.agents.concierge import ChatSession, rule_decision

    assert rule_decision(ChatSession(), question).hand_off.agent == agent
