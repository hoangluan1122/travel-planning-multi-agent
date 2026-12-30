"""Round 15: the same six messages, with the three faults of the live test of 31/12/2026.

1. "Bỏ bảo tàng" removes every museum, also one whose name does not say "Bảo tàng" (Điềm Phùng Thị), and the
   new city's plan has none either.
2. The Đà Nẵng beach is "Bãi biển Mỹ Khê", not the English "My Khe Beach Park".
3. Waiting shows no internals (model name, retry count).
"""

import pytest
from test_accounts import signup
from test_chat_round12 import CITIES, RulePlanner, place
from test_chat_round13 import clean, client_for, turn
from test_chat_round14 import HUE, Provider14
from test_planning_pattern import orchestrator

from app.agents.chat_edits import KINDS, is_kind, kind_word
from app.agents.concierge import ChatService
from app.agents.itinerary import PlannerAgent
from app.agents.plan_jobs import STAGES, PlanJob
from app.tools.places.osm_places import display_name
from app.tools.places.place_media import plain

HUE15 = HUE + [place("m2", "Điềm Phùng Thị", "museum"), place("m3", "Hoàng Thành Huế", "museum"),
               place("m4", "Bảo tàng Hồ Chí Minh", "museum")]
DA_NANG15 = CITIES["Đà Nẵng"] + [
    place("e1", "My Khe Beach Park", "park", 16.061, 108.245), place("e2", "Da Nang Museum", "museum", 16.07, 108.22),
    place("e3", "Bảo tàng Điêu khắc Chăm", "museum", 16.06, 108.22)]


class Provider15(Provider14):
    def city(self, name):
        key = plain(name or "")
        return HUE15 if key == "hue" else DA_NANG15 if key == "da nang" else super().city(name)


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    provider = Provider15()
    planning = orchestrator(provider, None)
    planning.registry._agents["planner"] = PlannerAgent(RulePlanner())
    chat = ChatService(planning, provider)
    client, _ = client_for(tmp_path_factory.mktemp("round15"), chat)
    with client:
        headers, _ = signup(client)
        yield {"client": client, "headers": headers, "chat": chat, "session": None}


def say(live, message):
    sid, view = turn(live["client"], live["headers"], message, live["session"])
    live["session"] = sid
    assert view["status"] == "done", view
    return view["result"]["reply"], live["chat"].store.sessions[sid]


def scheduled(plan):
    by_id = {p.id: p for p in plan.places}
    return [by_id[a.place_id] for d in plan.draft.days for a in d.activities]


def museums(plan):
    return [p.name for p in scheduled(plan) if is_kind(p, "bảo tàng")]


def test_1_hue(live):
    reply, session = say(live, "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống")
    assert len(reply["plan"]["draft"]["days"]) == 3 and clean(reply["text"])
    assert museums(session.last_plan)  # there is something to remove in message 4


def test_2_dinner(live):
    reply, session = say(live, "Thêm bữa tối ngày 2")
    assert session.last_trip.destination == "Huế" and clean(reply["text"])


def test_3_cheaper(live):
    before = live["chat"].store.sessions[live["session"]].last_plan.budget.total_high_vnd
    reply, session = say(live, "Rẻ hơn được không")
    assert session.last_plan.budget.total_high_vnd < before and session.last_trip.travel_style == "budget"


def test_4_remove_every_museum(live):
    reply, session = say(live, "Bỏ bảo tàng")
    assert museums(session.last_plan) == [] and reply["text"].startswith("Đã bỏ ")
    names = [p.name for p in scheduled(session.last_plan)]
    assert "Điềm Phùng Thị" not in names  # a museum by its type, though its name does not say so
    assert session.slots.avoid == ["bảo tàng"] and session.last_trip.avoid == ["bảo tàng"]


def test_5_da_nang_has_no_museum_and_the_beach_in_vietnamese(live):
    reply, session = say(live, "Đổi sang Đà Nẵng")
    assert reply["trip"]["destination"] == "Đà Nẵng" and reply["trip"]["avoid"] == ["bảo tàng"]
    assert museums(session.last_plan) == []  # "bỏ bảo tàng" holds for the new city
    assert "Bãi biển Mỹ Khê" in reply["text"] and "My Khe" not in reply["text"] and "Museum" not in reply["text"]
    pool = [plain(p.name) for p in session.last_plan.places]
    assert pool.count(plain("Bãi biển Mỹ Khê")) == 1  # the English "beach park" is not a second Mỹ Khê
    assert reply["trip"]["travel_style"] == "budget" and "biển" in reply["trip"]["interests"]


def test_6_off_topic(live):
    reply, session = say(live, "Giải phương trình x+1=2")
    assert reply["agent"] == "concierge" and reply["plan"] is None and "du lịch" in reply["text"]


def test_adding_the_kind_back_lifts_the_rule(live):
    session = live["chat"].store.sessions[live["session"]]
    assert session.slots.avoid == ["bảo tàng"]
    by_id = {p.id: p for p in session.last_plan.places}
    sight = next(by_id[a.place_id].name for a in session.last_plan.draft.days[1].activities
                 if by_id[a.place_id].types[0] not in ("restaurant", "cafe"))
    say(live, f"Bỏ {sight} ngày 2")  # room for one more stop
    reply, session = say(live, "Thêm bảo tàng vào ngày 2")
    assert reply["text"].startswith("Đã thêm Bảo tàng") and session.slots.avoid == []  # lifted once one is added


def test_kinds_by_type_not_only_by_name():
    museum = kind_word("bảo tàng")
    assert museum == kind_word("bao tang") == "bảo tàng" and set(KINDS) >= {"bảo tàng", "chùa", "lăng"}
    assert is_kind(place("x", "Điềm Phùng Thị", "museum"), museum)
    assert is_kind(place("x", "Le Ba Dang Art Foundation", "gallery"), museum)
    assert not is_kind(place("x", "Hoàng Thành Huế", "museum"), museum)  # the source's tag, not what people call it
    assert not is_kind(place("x", "Làng Bích Họa", "attraction"), kind_word("lăng"))  # Làng is not Lăng


def test_english_names_in_vietnamese_only_when_the_accents_are_known():
    assert display_name("My Khe Beach Park") == display_name("My Khe Beach") == "Bãi biển Mỹ Khê"
    assert display_name("Le Ba Dang Art Foundation") == "Trung tâm Nghệ thuật Lê Bá Đảng"
    assert display_name("Son Tra Peninsula") == "Bán đảo Sơn Trà" and display_name("Da Nang Museum") == "Bảo tàng Đà Nẵng"
    assert display_name("Han Market") == "Han Market"  # "Hàn"? not guessed
    assert display_name("Bãi biển Mỹ Khê") == "Bãi biển Mỹ Khê"


def test_waiting_shows_no_internals():
    job = PlanJob(id="j", owner="u")
    for stage in STAGES:
        job.update(stage, {"round": 3})
        label = job.view()["stage_label"]
        assert "Gemini" not in label and "lần" not in label
