"""Round 13: the live test of 30/12, four messages in one session through the background chat endpoint the page uses.

On AWS the first message ended in "Failed to fetch" (one 1–2 minute HTTP request), the page never got the session id,
so "thêm bữa tối ngày 2" started a new conversation and asked for the destination again, and "đổi sang Đà Nẵng"
had lost the wish for a beach. Now the session id comes back at once and the turn runs in the background.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from test_accounts import signup
from test_chat_round12 import service

from app.agents.concierge import ChatService
from app.main import Settings, create_app
from app.memory.store import Store

HUE = "Tôi muốn đi Huế 3 ngày, thích biển và ăn uống"


def client_for(tmp_path, chat):
    store = Store(tmp_path / "chat.sqlite3", admin_email="admin@example.com")
    return TestClient(create_app(Settings(_env_file=None), chat=chat, store=store)), store


def turn(client, headers, message, session_id=None):
    started = client.post("/api/v1/chat/jobs", json={"session_id": session_id, "message": message}, headers=headers)
    assert started.status_code == 202, started.text
    job = started.json()
    assert job["session_id"]  # known before the answer, so a lost answer keeps the conversation
    for _ in range(500):
        view = client.get(f"/api/v1/chat/jobs/{job['job_id']}", headers=headers).json()
        if view["status"] != "running":
            return job["session_id"], view
        time.sleep(0.02)
    raise AssertionError("chat job still running")


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    chat, _ = service()
    client, _ = client_for(tmp_path_factory.mktemp("round13"), chat)
    with client:
        headers, _ = signup(client)
        yield {"client": client, "headers": headers, "chat": chat, "session": None}


def clean(text):
    """Round 14: a chat answer, not a report: no reasons, no self-check, no mechanics; one line per stop."""
    for word in ("Vì sao chọn", "tự kiểm tra", "tiêu chí", "giả định", "dữ liệu", "Chuyển theo"):
        assert word not in text, word
    assert all(len(line) <= 160 for line in text.splitlines()), text
    return True


def say(live, message):
    sid, view = turn(live["client"], live["headers"], message, live["session"])
    assert live["session"] in (None, sid)
    live["session"] = sid
    assert view["status"] == "done", view
    return view["result"]["reply"], live["chat"].store.sessions[sid]


def test_1_hue_beach_and_food_gets_a_plan_and_the_unmet_beach(live):
    reply, session = say(live, HUE)
    assert reply["agent"] == "trip_planner" and reply["plan"] and "Failed to fetch" not in reply["text"]
    assert "Huế không có biển; bạn có thể thay bằng" in reply["text"] and clean(reply["text"])
    assert reply["text"].count("Huế không có biển") == 1  # one sentence, not a list of five
    assert len(reply["plan"]["draft"]["days"]) == 3


def test_2_dinner_on_day_two_keeps_hue_and_changes_only_that_meal(live):
    before = live["chat"].store.sessions[live["session"]].last_plan.draft.model_copy(deep=True)
    reply, session = say(live, "Thêm bữa tối ngày 2")
    assert "đi đâu" not in reply["text"] and "điểm đến" not in reply["text"]  # no question about what is known
    assert session.last_trip.destination == "Huế"
    after = session.last_plan.draft
    assert any(1110 <= a.start_minute <= 1260 for a in after.days[1].activities)  # dinner on day 2
    assert after.days[0] == before.days[0] and after.days[2] == before.days[2]
    assert clean(reply["text"]) and "Ngày 2" in reply["text"] and "Ngày 1" not in reply["text"]


def test_3_da_nang_keeps_the_beach_wish_and_schedules_a_real_beach(live):
    reply, session = say(live, "Đổi sang Đà Nẵng")
    assert reply["trip"]["destination"] == "Đà Nẵng" and "biển" in reply["trip"]["interests"]
    assert len(reply["plan"]["draft"]["days"]) == 3
    names = {p["id"]: p["name"] for p in reply["plan"]["places"]}
    scheduled = {names[a["place_id"]] for d in reply["plan"]["draft"]["days"] for a in d["activities"]}
    assert "Bãi biển Mỹ Khê" in scheduled and "không có biển" not in reply["text"]
    assert "Bãi biển Mỹ Khê – tắm biển" in reply["text"] and clean(reply["text"])


def test_4_off_topic_is_refused(live):
    reply, session = say(live, "Giải phương trình x+1=2")
    assert reply["agent"] == "concierge" and reply["plan"] is None
    assert reply["text"].count(".") + reply["text"].count("?") == 1 and "du lịch" in reply["text"]  # one sentence
    assert session.last_trip.destination == "Đà Nẵng"  # the trip is still there


class Flaky:
    """Fails the first `fails` plans (as the dropped request did), then plans normally."""

    def __init__(self, inner, error, fails=2):
        self.inner, self.error, self.calls, self.fails = inner, error, 0, fails

    async def plan(self, trip):
        self.calls += 1
        if self.calls <= self.fails:
            if self.error == "hang":
                await asyncio.sleep(30)
            raise self.error
        return await self.inner.plan(trip)


def test_one_failure_is_retried_once_and_the_plan_still_comes(tmp_path):
    base, provider = service()
    flaky = Flaky(base.orchestrator, RuntimeError("gemini timeout"), fails=1)
    client, _ = client_for(tmp_path, ChatService(flaky, provider))
    with client:
        headers, _ = signup(client)
        _, view = turn(client, headers, HUE)
        assert view["result"]["reply"]["plan"] and flaky.calls == 2


def test_a_failed_first_turn_keeps_the_conversation_and_the_beach(tmp_path):
    base, provider = service()
    chat = ChatService(Flaky(base.orchestrator, RuntimeError("osm down")), provider)
    client, store = client_for(tmp_path, chat)
    with client:
        headers, user = signup(client)
        sid, view = turn(client, headers, HUE)
        reply = view["result"]["reply"]
        assert view["status"] == "done" and reply["failed"] and "thử lại" in reply["text"]
        chat.store.sessions.clear()  # as after a restart: only the database has it
        assert store.chat(user["id"], sid)["state"]["slots"]["destination"] == "Huế"
        same, view = turn(client, headers, "Thêm bữa tối ngày 2", sid)
        reply = view["result"]["reply"]
        assert same == sid and reply["trip"]["destination"] == "Huế" and "biển" in reply["trip"]["interests"]
        assert len(reply["plan"]["draft"]["days"]) == 3


def test_a_turn_that_hangs_ends_in_vietnamese_and_keeps_the_session(tmp_path, monkeypatch):
    import app.api.chat as chat_api

    monkeypatch.setattr(chat_api, "CHAT_TIMEOUT_S", 0.2)
    base, provider = service()
    chat = ChatService(Flaky(base.orchestrator, "hang"), provider)
    client, store = client_for(tmp_path, chat)
    with client:
        headers, user = signup(client)
        sid, view = turn(client, headers, HUE)
        assert view["status"] == "failed" and view["error_status"] == 504
        assert "quá chậm" in view["error"] and "Cuộc trò chuyện vẫn được giữ" in view["error"]
        assert store.chat(user["id"], sid)["state"]["slots"]["destination"] == "Huế"
        assert client.get("/api/v1/me/usage", headers=headers).json()["chat"]["used"] == 0
        assert client.get("/api/v1/chat/jobs/nope", headers=headers).status_code == 404


def test_an_interest_the_planner_left_out_is_still_searched_and_a_seafood_name_is_no_beach():
    from datetime import date
    from types import SimpleNamespace as NS

    from app.agents.planning import default_plan, with_interest_searches
    from app.agents.self_check import check_wishes
    from app.core.models import TripRequest

    trip = TripRequest(destination="Đà Nẵng", start_date=date(2027, 1, 6), end_date=date(2027, 1, 8), travelers=2,
                       budget_vnd=9_000_000, interests=["biển", "ăn uống"])
    llm = default_plan(trip.model_copy(update={"interests": ["ăn uống"]}))  # the planner forgot the beach
    plan = with_interest_searches(llm, trip)
    assert [t.inputs.keyword for t in plan.of("place_search")] == ["biển", "ăn uống"]
    assert with_interest_searches(plan, trip) == plan

    places = {"r": NS(name="Hải Sản Bé Biển", types=["restaurant"]), "b": NS(name="Bãi biển Mỹ Khê", types=["beach"])}
    day = lambda *ids: NS(days=[NS(activities=[NS(place_id=i) for i in ids])])  # noqa: E731
    assert not check_wishes(day("r"), places, [("“biển”", "biển", {"b"})])[0].passed
    assert check_wishes(day("r", "b"), places, [("“biển”", "biển", {"b"})])[0].passed
