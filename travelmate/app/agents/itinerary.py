"""Itinerary agent: places into a day-by-day schedule (LLM when configured, else a demo schedule)."""

# Agent xếp lịch: dùng LLM (Gemini) khi đã cấu hình, không thì xếp lịch mẫu cho chế độ demo.

from datetime import timedelta

from app.agents.rule_scheduler import with_meals
from app.core.base import AgentError, BaseAgent
from app.core.models import Activity, Day, Draft, PlannerInput

NO_PLACES = "Không tìm thấy địa điểm phù hợp ở điểm đến này. Hãy kiểm tra tên điểm đến hoặc bớt yêu cầu rồi thử lại."


class PlannerAgent(BaseAgent[PlannerInput, Draft]):
    name, input_schema, output_schema = "planner", PlannerInput, Draft

    def __init__(self, llm=None):
        self.llm = llm

    async def execute(self, data, context):
        if not data.places.places:
            raise AgentError(NO_PLACES)
        if self.llm is not None:
            # The LLM places sights; breakfast, lunch and dinner frames are enforced in code.
            return with_meals(await self.llm.plan(data, context), data.places)
        # Explicitly demo-only schedule, not a real route optimization.
        return Draft(
            days=[
                Day(
                    date=data.trip.start_date + timedelta(days=i),
                    activities=[
                        Activity(
                            place_id=data.places.places[i % len(data.places.places)].id,
                            start_minute=540,
                            end_minute=660,
                        )
                    ],
                )
                for i in range((data.trip.end_date - data.trip.start_date).days + 1)
            ]
        )
