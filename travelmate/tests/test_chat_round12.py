"""Round 12: the assistant plans first and asks after, remembers the session, and edits the plan in place."""

import pytest
from test_planning_pattern import orchestrator

from app.agents.chat_edits import parse
from app.agents.concierge import ChatService, ChatSession, rule_decision, style_in
from app.agents.itinerary import PlannerAgent
from app.agents.rule_scheduler import rule_draft
from app.core.models import Place, PlaceResult, WeatherResult
from app.tools.places.providers import DemoProvider


def place(ident, name, kind, lat=16.46, lon=107.58):
    return Place(id=ident, name=name, address="a", latitude=lat, longitude=lon, source="t", types=[kind])


CITIES = {
    "Huế": [place("h1", "Đại Nội", "attraction"), place("h2", "Chùa Thiên Mụ", "place_of_worship"),
            place("h3", "Lăng Tự Đức", "attraction"), place("h4", "Sông Hương", "attraction"),
            place("h5", "Chợ Đông Ba", "marketplace"), place("h6", "Lăng Minh Mạng", "attraction"),
            place("r1", "Bún Bò Mụ Rớt", "restaurant"), place("r2", "Cơm Hến Hoa Đông", "restaurant"),
            place("r3", "Quán Hạnh", "restaurant"), place("r4", "Nhà hàng Ancient", "restaurant"),
            place("r5", "Bánh Canh Nam Phổ", "restaurant"), place("r6", "Chè Hẻm", "restaurant"),
            place("r7", "Quán Lạc Thiện", "restaurant"), place("r8", "Bánh Khoái Thượng Tứ", "restaurant"),
            place("r9", "Quán Bà Đỏ", "restaurant"), place("r10", "Nhà hàng Hàng Me", "restaurant")],
    "Đà Nẵng": [place("d1", "Bãi biển Mỹ Khê", "beach", 16.06, 108.24), place("d2", "Ngũ Hành Sơn", "attraction", 16.0, 108.26),
                place("d3", "Cầu Rồng", "attraction", 16.06, 108.22), place("d4", "Bán đảo Sơn Trà", "attraction", 16.1, 108.27),
                place("q1", "Mì Quảng Bà Mua", "restaurant", 16.06, 108.21), place("q2", "Hải sản Bé Mặn", "restaurant", 16.06, 108.24),
                place("q3", "Bánh xèo Bà Dưỡng", "restaurant", 16.05, 108.21), place("q4", "Bún chả cá 109", "restaurant", 16.07, 108.22),
                place("q5", "Quán Trần", "restaurant", 16.07, 108.21), place("q6", "Bê thui Cầu Mống", "restaurant", 16.05, 108.2)],
}


class Provider(DemoProvider):
    """Real-looking places per city; keyword searches match names, so "biển" finds nothing in Huế."""

    def __init__(self):
        self.searches = []

    def city(self, name):
        return next((v for k, v in CITIES.items() if k.casefold() == (name or "").strip().casefold()), [])

    async def search(self, trip):
        return PlaceResult(places=self.city(trip.destination))

    async def search_places(self, query):
        self.searches.append((query.destination, query.category, query.keyword))
        word = query.keyword.casefold()
        return PlaceResult(places=[p for p in self.city(query.destination) if word and word in p.name.casefold()])

    async def forecast(self, trip):
        return WeatherResult()


class RulePlanner:
    """Stands in for the itinerary LLM: the rule scheduler's draft, then the same meal frames as production."""

    async def plan(self, data, context):
        return rule_draft(data.trip, data.places, data.weather)


def service():
    provider = Provider()
    planning = orchestrator(provider, None)
    planning.registry._agents["planner"] = PlannerAgent(RulePlanner())
    return ChatService(planning, provider), provider


def by_day(plan):
    names = {p.id: p.name for p in plan.places}
    return [[(a.start_minute, names[a.place_id]) for a in d.activities] for d in plan.draft.days]


@pytest.mark.asyncio
async def test_a_trip_wish_gets_a_sample_plan_and_the_unmet_beach_is_said_with_alternatives():
    chat, _ = service()
    session, reply = await chat.handle(None, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống, gợi ý giúp tôi")
    assert reply.agent == "trip_planner" and reply.plan is not None  # a plan, not only questions
    assert len(reply.plan.draft.days) == 3 and "biển" in reply.trip.interests
    assert "Ngày 1" in reply.text and "Ngày 3" in reply.text
    assert "Huế không có biển; bạn có thể thay bằng" in reply.text
    assert "tạm tính" in reply.text  # the missing details are asked for at the end
    for day in reply.plan.draft.days:  # three meals, no restaurant twice
        starts = [a.start_minute for a in day.activities if a.place_id.startswith("r")]
        assert starts == [450, 720, 1110]
    eaten = [a.place_id for d in reply.plan.draft.days for a in d.activities if a.place_id.startswith("r")]
    assert len(eaten) == len(set(eaten))


@pytest.mark.asyncio
async def test_adding_dinner_on_day_two_changes_only_day_two():
    chat, _ = service()
    session, first = await chat.handle(None, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống, gợi ý giúp tôi")
    session, removed = await chat.handle(session.id, "Bỏ bữa tối ngày 2")
    without = by_day(removed.plan)
    assert all(start != 1110 for start, _ in without[1])
    session, added = await chat.handle(session.id, "Thêm bữa tối ngày 2 giúp tôi")
    after = by_day(added.plan)
    assert any(start == 1110 for start, _ in after[1]) and "Đã thêm bữa tối ngày 2" in added.text
    assert after[0] == without[0] and after[2] == without[2]  # the rest is unchanged
    assert [x for x in after[1] if x[0] != 1110] == [x for x in without[1] if x[0] != 1110]
    eaten = [a.place_id for d in added.plan.draft.days for a in d.activities if a.place_id.startswith("r")]
    assert len(eaten) == len(set(eaten))  # a restaurant not eaten at yet
    assert added.trip == first.trip and "Ngày 2" in added.text and "Ngày 3" not in added.text  # only the changed day


@pytest.mark.asyncio
async def test_dinner_already_there_is_said_not_duplicated():
    chat, _ = service()
    session, first = await chat.handle(None, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống, gợi ý giúp tôi")
    session, reply = await chat.handle(session.id, "Thêm bữa tối ngày 2 giúp tôi")
    assert reply.plan is None and "đã có bữa tối lúc 18:30" in reply.text
    assert session.last_plan.draft == first.plan.draft


@pytest.mark.asyncio
async def test_switching_to_da_nang_keeps_three_days_and_the_interests():
    chat, _ = service()
    session, first = await chat.handle(None, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống, gợi ý giúp tôi")
    session, moved = await chat.handle(session.id, "Đổi sang Đà Nẵng")
    assert moved.trip.destination == "Đà Nẵng" and len(moved.plan.draft.days) == 3
    assert moved.trip.interests == first.trip.interests and moved.trip.budget_vnd == first.trip.budget_vnd
    assert "Bãi biển Mỹ Khê" in moved.text and "gợi ý thay thế" not in moved.text  # a real beach now


@pytest.mark.asyncio
async def test_places_are_edited_only_with_real_names():
    chat, provider = service()
    session, _ = await chat.handle(None, "Tôi muốn đi Huế 2 ngày, thích lịch sử, gợi ý giúp tôi")
    scheduled = {n for day in by_day(session.last_plan) for _, n in day}
    gone = next(n for n in ["Đại Nội", "Chùa Thiên Mụ", "Lăng Tự Đức"] if n in scheduled)
    day = next(i for i, d in enumerate(by_day(session.last_plan)) if gone in [n for _, n in d])
    session, reply = await chat.handle(session.id, f"Bỏ {gone}")
    assert gone not in {n for day in by_day(reply.plan) for _, n in day}
    session, reply = await chat.handle(session.id, "Thêm Cung An Định vào ngày 1")  # not in the data
    assert reply.plan is None and "không tìm thấy" in reply.text and "Cung An Định" not in str(session.last_plan)
    session, reply = await chat.handle(session.id, f"Thêm {gone} vào ngày {day + 1}")  # back where it was freed
    assert reply.plan is not None and gone in [n for _, n in by_day(reply.plan)[day]]


def test_off_topic_messages_are_not_planned_again():
    session = ChatSession()
    session.active_agent, session.last_plan = "trip_planner", object()
    assert rule_decision(session, "Viết giúp tôi một bài thơ về tình yêu").action == "reply"


def test_edit_parsing_and_the_word_sang():
    assert parse("Thêm bữa tối ngày 2 giúp tôi") == ("meal", {"action": "add", "meal": 1})
    assert parse("đổi Đại Nội sang Lăng Tự Đức ngày 2") == ("replace", {"old": "Đại Nội", "new": "Lăng Tự Đức"})
    assert parse("Đổi sang Đà Nẵng") is None
    assert style_in("Đổi sang Đà Nẵng") is None and style_in("khách sạn sang trọng") == "high"
