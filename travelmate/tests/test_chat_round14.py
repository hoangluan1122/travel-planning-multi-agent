"""Round 14: six messages in one session, through the background chat endpoint the page uses.

Huế 3 ngày biển + ăn uống / Thêm bữa tối ngày 2 / Rẻ hơn được không / Bỏ bảo tàng / Đổi sang Đà Nẵng /
Giải phương trình x+1=2. Edits change only what was asked; the route stays when only the spending level changes.
"""

from decimal import Decimal

import pytest
from test_accounts import signup
from test_chat_round12 import CITIES, Provider, RulePlanner, place
from test_chat_round13 import clean, client_for, turn
from test_planning_pattern import orchestrator

from app.agents.chat_edits import parse
from app.agents.concierge import ChatService
from app.agents.itinerary import PlannerAgent
from app.agents.rule_scheduler import kind_of
from app.core.models import PriceRange
from app.tools.places.place_media import plain


def priced(p, low, high):
    return p.model_copy(update={"price_range": PriceRange(low_vnd=Decimal(low), high_vnd=Decimal(high))})


RESTAURANTS = [p for p in CITIES["Huế"] if p.id.startswith("r")]
HUE = ([p for p in CITIES["Huế"] if not p.id.startswith("r")]
       + [place("m1", "Bảo tàng Cổ vật Cung đình Huế", "museum"), place("c1", "Nhà Quìn Coffee", "cafe"),
          place("c2", "Lago Coffee House", "cafe"), place("c3", "Cà phê Muối", "cafe"), place("c4", "Cà phê Phố Cổ", "cafe")]
       + [priced(p, 250_000, 500_000) if i % 2 == 0 else priced(p, 30_000, 80_000) for i, p in enumerate(RESTAURANTS)]
       + [priced(place(f"b{i}", f"Quán cơm bình dân {i}", "restaurant"), 25_000, 60_000) for i in range(6)])


class Provider14(Provider):
    def city(self, name):
        return HUE if plain(name or "") == "hue" else super().city(name)


def service():
    provider = Provider14()
    planning = orchestrator(provider, None)
    planning.registry._agents["planner"] = PlannerAgent(RulePlanner())
    return ChatService(planning, provider), provider


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    chat, _ = service()
    client, _ = client_for(tmp_path_factory.mktemp("round14"), chat)
    with client:
        headers, _ = signup(client)
        yield {"client": client, "headers": headers, "chat": chat, "session": None}


def say(live, message):
    sid, view = turn(live["client"], live["headers"], message, live["session"])
    live["session"] = sid
    assert view["status"] == "done", view
    return view["result"]["reply"], live["chat"].store.sessions[sid]


def names(plan):
    return {p.id: p.name for p in plan.places}


def sights(plan):
    by_id = {p.id: p for p in plan.places}
    return [[(a.start_minute, a.place_id) for a in d.activities if kind_of(by_id[a.place_id]) != "meal"]
            for d in plan.draft.days]


def test_1_hue_three_days_three_meals_and_no_beach(live):
    reply, session = say(live, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống")
    assert reply["agent"] == "trip_planner" and len(reply["plan"]["draft"]["days"]) == 3
    assert "Huế không có biển; bạn có thể thay bằng" in reply["text"] and clean(reply["text"])
    plan = session.last_plan
    by_id = {p.id: p for p in plan.places}
    meals = [a for d in plan.draft.days for a in d.activities if kind_of(by_id[a.place_id]) == "meal"]
    assert len(meals) == 9 and len({a.place_id for a in meals}) == 9  # three meals a day, no restaurant twice
    assert all(a.place_id in {p.id for p in HUE} for d in plan.draft.days for a in d.activities)  # nothing invented


def test_2_dinner_on_day_two_keeps_hue(live):
    before = live["chat"].store.sessions[live["session"]].last_plan.draft.model_copy(deep=True)
    reply, session = say(live, "Thêm bữa tối ngày 2")
    assert session.last_trip.destination == "Huế" and "đi đâu" not in reply["text"]
    assert any(1110 <= a.start_minute <= 1260 for a in session.last_plan.draft.days[1].activities)
    assert session.last_plan.draft.days[0] == before.days[0] and session.last_plan.draft.days[2] == before.days[2]


def test_3_cheaper_lowers_the_cost_and_keeps_the_route(live):
    before = live["chat"].store.sessions[live["session"]].last_plan
    reply, session = say(live, "Rẻ hơn được không")
    after = session.last_plan
    assert reply["agent"] == "trip_planner" and session.last_trip.travel_style == "budget"
    assert after.budget.total_high_vnd < before.budget.total_high_vnd
    assert sights(after) == sights(before)  # same sights at the same times; only meals may get cheaper
    assert "mức tiết kiệm" in reply["text"] and "Ngày 1 (" not in reply["text"] and clean(reply["text"])
    assert len(reply["text"]) <= 300 and reply["text"].count("\n") <= 1  # a chat answer, not a cost report


def test_4_remove_museum_changes_only_that_day(live):
    before = live["chat"].store.sessions[live["session"]].last_plan
    had = [i for i, d in enumerate(before.draft.days)
           if any("Bảo tàng" in names(before)[a.place_id] for a in d.activities)]
    assert had  # the museum was on the plan
    reply, session = say(live, "Bỏ bảo tàng")
    after = session.last_plan
    assert not any("Bảo tàng" in names(after)[a.place_id] for d in after.draft.days for a in d.activities)
    for i, day in enumerate(after.draft.days):
        if i not in had:
            assert day == before.draft.days[i]
            assert f"Ngày {i + 1} (" not in reply["text"]  # an untouched day is not printed again
    assert reply["text"].startswith("Đã bỏ Bảo tàng") and clean(reply["text"])


def test_5_da_nang_schedules_my_khe_and_keeps_the_wishes(live):
    reply, session = say(live, "Đổi sang Đà Nẵng")
    assert reply["trip"]["destination"] == "Đà Nẵng" and "biển" in reply["trip"]["interests"]
    assert reply["trip"]["travel_style"] == "budget"  # "rẻ hơn" is remembered
    assert "Bãi biển Mỹ Khê – tắm biển" in reply["text"] and clean(reply["text"])


def test_6_off_topic_is_one_sentence(live):
    reply, session = say(live, "Giải phương trình x+1=2")
    assert reply["agent"] == "concierge" and reply["plan"] is None
    assert reply["text"].count(".") + reply["text"].count("?") == 1 and "du lịch" in reply["text"]
    assert session.last_trip.destination == "Đà Nẵng"


# --- the other follow-ups of the spec -------------------------------------------------------------------


class NoLLM:
    async def decide(self, session, context):
        raise AssertionError("an edit of the plan must not wait for the LLM router")


@pytest.mark.asyncio
async def test_follow_ups_edit_in_place_without_the_llm_router():
    chat, _ = service()
    session, first = await chat.handle(None, "Tôi muốn đi Huế 3 ngày, thích ăn uống")
    chat.concierge = NoLLM()
    session, full = await chat.handle(session.id, "thêm quán cà phê sáng ngày 1")
    assert full.plan is None and "kín lịch" in full.text  # never pushes a museum to 19:45 to make room
    morning = next(a for a in first.plan.draft.days[0].activities if 9 * 60 <= a.start_minute < 11 * 60)
    gone = {p.id: p.name for p in first.plan.places}[morning.place_id]
    session, first = await chat.handle(session.id, f"bỏ {gone} ngày 1")
    session, cafe = await chat.handle(session.id, "thêm quán cà phê sáng ngày 1")
    added = [a for a in cafe.plan.draft.days[0].activities if a not in first.plan.draft.days[0].activities]
    assert len(added) == 1 and added[0].start_minute < 12 * 60
    assert kind_of({p.id: p for p in cafe.plan.places}[added[0].place_id]) == "cafe"
    assert cafe.plan.draft.days[1:] == first.plan.draft.days[1:] and "Ngày 2 (" not in cafe.text
    session, four = await chat.handle(session.id, "đi 4 người thì sao")
    assert four.trip.travelers == 4 and four.plan.draft == cafe.plan.draft  # same route, cost for 4
    assert four.plan.budget.total_high_vnd > cafe.plan.budget.total_high_vnd and "Lịch đi giữ nguyên" in four.text


def test_parse_reads_the_new_follow_ups():
    assert parse("Rẻ hơn được không") == ("cheaper", {})
    assert parse("đi 4 người thì sao") == ("people", {"n": 4})
    assert parse("nếu đi 4 người thì sao") is None  # a what-if stays with the cost advisor
    assert parse("thêm quán cà phê sáng ngày 1") == ("add", {"name": "quán cà phê sáng"})
