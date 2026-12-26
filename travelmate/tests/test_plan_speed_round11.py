"""Round 11: fewer Gemini calls per plan, stages side by side, caches, clear failures, real stages."""

import asyncio
import json
import time

import pytest
from test_accounts import signup, trip_payload
from test_plan_jobs import app_client, wait
from test_planning import payload
from test_planning_pattern import Provider, orchestrator, plan_dict

from app.agents.budget import BudgetAgent
from app.agents.itinerary import PlannerAgent
from app.agents.place import PlaceAgent
from app.agents.planning import PlanningAgent, PlanningOrchestrator
from app.agents.recommendation import RecommendationAgent
from app.agents.weather import WeatherAgent
from app.core.base import Registry
from app.core.models import TripRequest, WeatherDay, WeatherResult
from app.memory.preferences import MemoryAgent
from app.tools.places.provider_wrappers import CachingProvider

pytest.importorskip("agent_framework")
from scripted_llm import ScriptedClient  # noqa: E402

from app.core.llm.maf_adapter import MafPlanner  # noqa: E402

GEMINI_CALLS_PER_PLAN = 2  # round 10 baseline: 4–11 (5 typical); now 1 planning + 1 scheduling call


class Counting:
    """A new scripted client per model call; counts the calls of each agent."""

    def __init__(self, script):
        self.script, self.calls = script, 0

    def __call__(self):
        self.calls += 1
        return ScriptedClient(self.script())


def live_orchestrator(provider):
    def draft_for(data_holder):
        return lambda: [{"name": "submit_itinerary", "args": {"draft_json": json.dumps(data_holder["draft"])}}]

    holder = {}
    planning = Counting(lambda: [{"name": "submit_plan", "args": {"plan_json": json.dumps(plan_dict())}}])
    scheduling = Counting(draft_for(holder))

    class Planner(MafPlanner):
        async def plan(self, data, context):
            holder["draft"] = {"days": [
                {"date": str(day), "activities": [
                    {"place_id": data.places.places[0].id, "start_minute": 540, "end_minute": 660}]}
                for day in _days(data.trip)]}
            return await super().plan(data, context)

    registry = Registry()
    for agent in [MemoryAgent(), PlaceAgent(provider), WeatherAgent(provider), RecommendationAgent(),
                  PlannerAgent(Planner(scheduling)), BudgetAgent()]:
        registry.register(agent)
    return PlanningOrchestrator(registry, provider, PlanningAgent(planning), "live"), planning, scheduling


def _days(trip):
    from datetime import timedelta

    return [trip.start_date + timedelta(days=i) for i in range((trip.end_date - trip.start_date).days + 1)]


@pytest.mark.asyncio
async def test_one_plan_stays_under_the_gemini_call_cap_and_a_repeat_reuses_the_plan():
    orch, planning, scheduling = live_orchestrator(Provider())
    trip = TripRequest(**payload())
    result = await orch.plan(trip)
    assert result.planning.planner == "llm" and result.self_check.scheduled_by == "llm"
    assert planning.calls + scheduling.calls <= GEMINI_CALLS_PER_PLAN
    # Same destination and interests, no notes: the plan comes from the cache, only scheduling asks Gemini.
    await orch.plan(TripRequest(**payload()))
    assert planning.calls == 1 and scheduling.calls == 2


@pytest.mark.asyncio
async def test_notes_and_other_interests_are_never_served_another_plan():
    orch, planning, _ = live_orchestrator(Provider())
    await orch.plan(TripRequest(**payload()))
    await orch.plan(TripRequest(**{**payload(), "notes": "muốn ăn chay"}))  # free text: never cached
    await orch.plan(TripRequest(**{**payload(), "interests": ["biển"]}))
    assert planning.calls == 3


class Slow(Provider):
    """Places and weather each take 0.2 s."""

    def __init__(self):
        super().__init__()
        self.forecasts = 0

    async def search(self, trip):
        await asyncio.sleep(0.2)
        return await super().search(trip)

    async def forecast(self, trip):
        self.forecasts += 1
        await asyncio.sleep(0.2)
        return WeatherResult(days=[WeatherDay(date=trip.start_date, weather_code=1)])


@pytest.mark.asyncio
async def test_places_weather_and_planning_run_side_by_side_without_changing_the_result():
    slow = Slow()
    started = time.perf_counter()
    side_by_side = await orchestrator(slow, None).plan(TripRequest(**payload()))
    elapsed = time.perf_counter() - started
    assert elapsed < 0.38  # 0.2 + 0.2 one after the other
    again = await orchestrator(Provider(), None).plan(TripRequest(**payload()))
    assert [d.date for d in side_by_side.draft.days] == [d.date for d in again.draft.days]
    assert side_by_side.weather.days and side_by_side.places


@pytest.mark.asyncio
async def test_a_cached_forecast_is_not_fetched_again():
    slow = Slow()
    cached = CachingProvider(slow, store=None, name="t")
    trip = TripRequest(**payload())
    await cached.forecast(trip)
    await cached.forecast(TripRequest(**{**payload(), "destination": f"  {payload()['destination'].upper()} "}))  # same place, other spelling
    assert slow.forecasts == 1
    cached.weather = {k: (0, v) for k, (_, v) in cached.weather.items()}  # past the TTL
    await cached.forecast(trip)
    assert slow.forecasts == 2


def test_a_plan_that_hangs_ends_with_a_vietnamese_message_and_saves_nothing(tmp_path, monkeypatch):
    import app.api.plans as plans

    monkeypatch.setattr(plans, "PLAN_TIMEOUT_S", 0.2)

    class Hanging:
        async def plan(self, trip):
            await asyncio.sleep(30)

    with app_client(tmp_path, orchestrator=Hanging(), travelmate_daily_plans=1) as (c, _):
        headers, _ = signup(c, "treo@example.com", "An")
        job_id = c.post("/api/v1/plans/jobs", json=trip_payload(), headers=headers).json()["job_id"]
        view = wait(c, job_id, headers)
        assert view["status"] == "failed" and view["error_status"] == 504
        assert "quá chậm" in view["error"] and "vẫn được giữ" in view["error"]
        assert c.get("/api/v1/me/trips", headers=headers).json() == []
        assert c.get("/api/v1/me/usage", headers=headers).json()["plan"]["used"] == 0


def test_the_job_passes_through_the_real_stages_in_order(tmp_path):
    from app.agents import plan_jobs

    seen = []
    original = plan_jobs.PlanJob.update

    def record(self, stage, info):
        if not seen or seen[-1] != stage:
            seen.append(stage)
        original(self, stage, info)

    plan_jobs.PlanJob.update = record
    try:
        with app_client(tmp_path, travelmate_orchestrator="planning") as (c, _):
            headers, _ = signup(c, "buoc@example.com", "An")
            job_id = c.post("/api/v1/plans/jobs", json=trip_payload(), headers=headers).json()["job_id"]
            view = wait(c, job_id, headers)
    finally:
        plan_jobs.PlanJob.update = original
    assert view["status"] == "done"
    assert [s for s in seen if s != "searching"] == ["places", "ranking", "scheduling", "budget", "saving"]
    stages = view["stats"]["stages"]
    assert {"places", "weather", "ranking", "schedule", "budget", "save_db"} <= set(stages)
