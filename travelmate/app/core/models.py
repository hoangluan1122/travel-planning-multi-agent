"""Data shapes shared by agents, tools and the API (Pydantic): trip request, places,
weather, draft days, budget and the final PlanResponse. Every model rejects unknown fields."""

# Mọi dạng dữ liệu đi qua hệ thống, viết bằng Pydantic. Pydantic tự kiểm tra kiểu, độ dài, khoảng giá trị;
# dữ liệu sai bị từ chối ngay ở cửa vào. Đọc file này trước để hiểu agent trao đổi những gì.

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# Chuỗi ngắn: tự cắt khoảng trắng hai đầu, 1-200 ký tự.
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Mức chi tiêu: tiết kiệm / vừa phải / cao cấp.
TravelStyle = Literal["budget", "mid", "high"]


# Lớp cha của mọi model: từ chối trường lạ (extra='forbid') và số vô cực/NaN.
class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# Yêu cầu tạo chuyến đi mà người dùng nhập trên trang.
class TripRequest(Model):
    destination: str = Field(min_length=2, max_length=200)
    start_date: date
    end_date: date
    travelers: int = Field(ge=1, le=50)
    budget_vnd: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    interests: list[ShortText] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=1500)
    # Spending level for the reference lodging/food/transport costs.
    travel_style: TravelStyle = "mid"
    # Kinds of place the traveller asked to leave out ("bảo tàng"); kept across destinations in a chat.
    avoid: list[ShortText] = Field(default_factory=list, max_length=10)

    # Ngày đi không ở quá khứ; chuyến đi dài 1-14 ngày.
    @model_validator(mode="after")
    def validate_dates(self):
        if not self.destination.strip():
            raise ValueError("Destination must not be blank")
        if self.start_date < date.today():
            raise ValueError("Start date must not be in the past")
        if not 0 <= (self.end_date - self.start_date).days <= 13:
            raise ValueError("Trip must last 1 to 14 days")
        return self


# Thông tin đi kèm mỗi yêu cầu; request_id dùng để nối log và trace.
class Context(Model):
    request_id: UUID = Field(default_factory=uuid4)


# Yêu cầu tìm địa điểm theo loại và từ khoá (trang Khám phá, chat).
class PlaceSearchRequest(Model):
    destination: str = Field(min_length=2, max_length=200)
    category: Literal["attraction", "hotel", "restaurant"] = "attraction"
    limit: int = Field(default=12, ge=1, le=20)
    keyword: str = Field(default="", max_length=120)
    location_id: str | None = Field(default=None, pattern=r"^osm:node/[1-9][0-9]*$", max_length=100)
    radius_m: int = Field(default=3000, ge=100, le=10000)

    @model_validator(mode="after")
    def normalize_destination(self):
        self.destination = self.destination.strip()
        if len(self.destination) < 2:
            raise ValueError("Destination must contain at least two characters")
        return self


# Sở thích dùng để xếp hạng: từ yêu cầu, có thể gộp thêm sở thích đã lưu.
class Preferences(Model):
    interests: list[str]
    source: Literal["current_request_only", "request_and_saved_memory"] = "current_request_only"
    warnings: list[str] = Field(default_factory=list)


# Ảnh của một địa điểm kèm ghi công tác giả (bắt buộc với ảnh Wikimedia).
class PlacePhoto(Model):
    """A displayable image: an https URL or a same-origin proxy path, with its credit."""

    url: str = Field(min_length=1, max_length=2000)
    attribution: str = Field(max_length=500)
    source_url: str | None = Field(default=None, max_length=2000)
    # True: a photo of what the place serves (a dish), not of the place itself; shown as such.
    illustration: bool = False


# Khoảng giá mỗi người do nguồn cung cấp.
class PriceRange(Model):
    """Per-person price range reported by the source (e.g. Google Places priceRange)."""

    low_vnd: Decimal | None = Field(default=None, ge=0)
    high_vnd: Decimal | None = Field(default=None, ge=0)


# Giá vé lấy từ bảng giá có nguồn trích dẫn.
class TicketInfo(Model):
    """Entrance fee from the curated, cited table in app/data/ticket_prices.json."""

    group_id: ShortText  # one ticket can cover several places (e.g. the whole Imperial City)
    label: str = Field(max_length=300)
    adult_vnd: Decimal | None = Field(default=None, ge=0)
    low_vnd: Decimal | None = Field(default=None, ge=0)
    high_vnd: Decimal | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=300)
    sources: list[str] = Field(default_factory=list, max_length=5)
    checked: date


# Một địa điểm: điểm tham quan, quán ăn hoặc nơi ở. Trường nào nguồn không có thì để None, không bịa.
class Place(Model):
    id: ShortText
    name: ShortText
    address: str = Field(max_length=2000)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    source: ShortText
    types: list[str] = Field(default_factory=list)
    fetched_at: datetime | None = None
    estimated_visit_cost_vnd: Decimal | None = Field(default=None, ge=0)
    source_url: str | None = None
    attribution: str | None = None
    coordinate_kind: Literal["point", "geometry_center", "unspecified"] = "unspecified"
    opening_hours_raw: str | None = Field(default=None, max_length=2000)
    website_url: str | None = Field(default=None, max_length=2000)
    image_reference: str | None = Field(default=None, max_length=2000)
    field_sources: dict[str, str] = Field(default_factory=dict)
    photo: PlacePhoto | None = None
    rating: float | None = Field(default=None, ge=0, le=5)
    rating_count: int | None = Field(default=None, ge=0)
    price_level: Literal["free", "inexpensive", "moderate", "expensive", "very_expensive"] | None = None
    price_range: PriceRange | None = None
    maps_url: str | None = Field(default=None, max_length=2000)
    ticket: TicketInfo | None = None
    # Khoảng cách tới trung tâm điểm đến; nearby: ngoài bán kính tìm gốc (đã nới rộng vì ít kết quả).
    distance_m: int | None = Field(default=None, ge=0)
    nearby: bool = False
    # Vì sao địa điểm đứng ở vị trí này, hoặc vì sao được gợi ý thay thế (tiếng Việt, cho người dùng đọc).
    rank_note: str | None = Field(default=None, max_length=300)
    # Round 9, nơi ở: chỉ có khi tag OpenStreetMap thật có (stars, internet_access, wheelchair, khu vực của địa
    # chỉ); trống là nguồn không ghi, không phải "không có". Chuyến đã lưu trước đó vẫn đọc được.
    stars: float | None = Field(default=None, ge=0, le=7)
    wifi: bool | None = None
    wheelchair: Literal["yes", "limited", "no"] | None = None
    area: str | None = Field(default=None, max_length=200)


# Kết quả tìm địa điểm: danh sách địa điểm, cảnh báo cho người dùng và nơi ở.
class PlaceResult(Model):
    places: list[Place]
    warnings: list[str] = Field(default_factory=list)
    # Accommodation candidates; shown with the plan, never scheduled as activities.
    stays: list[Place] = Field(default_factory=list)
    # Khi không có kết quả cho từ khoá: địa điểm gần nhất cùng nhóm (rank_note ghi lý do), không thay cho kết quả.
    alternatives: list[Place] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unique_places(self):
        if len({p.id for p in self.places}) != len(self.places):
            raise ValueError("Place IDs must be unique")
        return self


# Thời tiết một ngày; weather_code theo chuẩn WMO của Open-Meteo.
class WeatherDay(Model):
    date: date
    weather_code: int
    temp_min_c: int | None = None
    temp_max_c: int | None = None
    rain_chance: int | None = Field(default=None, ge=0, le=100)  # % (Open-Meteo); MET gives none


class TypicalWeather(Model):
    """What a trip day was like in past years (no forecast that far ahead). Reference only."""

    date: date
    years: int = Field(ge=1, le=10)  # past years with data for this day
    rainy_years: int = Field(ge=0, le=10)  # of those, years with at least 1 mm of rain
    temp_min_c: int | None = None
    temp_max_c: int | None = None


class WeatherResult(Model):
    days: list[WeatherDay] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # Thời tiết cùng kỳ các năm trước cho ngày chưa có dự báo; chỉ để hiển thị, không dùng khi xếp lịch.
    typical: list[TypicalWeather] = Field(default_factory=list)


# Đầu vào agent xếp hạng: địa điểm + sở thích.
class RecommendationInput(Model):
    places: PlaceResult
    preferences: Preferences


# Một hoạt động trong ngày: địa điểm nào, từ phút thứ mấy đến phút thứ mấy (540 = 9:00).
class Activity(Model):
    place_id: str
    start_minute: int = Field(ge=0, le=1439)
    end_minute: int = Field(ge=1, le=1440)

    @model_validator(mode="after")
    def positive_duration(self):
        if self.end_minute <= self.start_minute:
            raise ValueError("Activity must have positive duration")
        return self


# Một ngày trong lịch: 1-8 hoạt động.
class Day(Model):
    date: date
    activities: list[Activity] = Field(min_length=1, max_length=8)


# Bản nháp lịch trình: 1-14 ngày.
class Draft(Model):
    days: list[Day] = Field(min_length=1, max_length=14)


# Mọi thứ planner cần để xếp lịch.
class PlannerInput(Model):
    trip: TripRequest
    places: PlaceResult
    weather: WeatherResult
    constraints: "ScheduleConstraints" = Field(default_factory=lambda: ScheduleConstraints())
    # Merged request + saved interests. Reaches the LLM only as inspect_trip data, never
    # as prompt instructions, so saved text cannot act as a command.
    preferences: Preferences | None = None
    # Problems the self-check found in a previous draft (metacognition); fix them if possible.
    feedback: list[str] = Field(default_factory=list, max_length=10)

    # Ràng buộc chỉ được nhắc tới địa điểm có trong danh sách; ngày thời tiết phải nằm trong chuyến đi.
    @model_validator(mode="after")
    def consistent_evidence(self):
        ids = {p.id for p in self.places.places}
        if not set(self.constraints.required_place_ids) <= ids:
            raise ValueError("Required places must be supplied as candidates")
        if not set(self.constraints.excluded_place_ids) <= ids:
            raise ValueError("Excluded places must be supplied as candidates")
        if not set(self.constraints.visit_windows) <= ids:
            raise ValueError("Visit windows must refer to supplied candidates")
        dates = [d.date for d in self.weather.days]
        if len(set(dates)) != len(dates) or any(
            not self.trip.start_date <= d <= self.trip.end_date for d in dates
        ):
            raise ValueError("Weather dates must be unique and within the trip")
        return self


# Khung giờ được phép ghé một địa điểm (ví dụ giờ mở cửa).
class ScheduleWindow(Model):
    opens_minute: int = Field(ge=0, le=1439)
    closes_minute: int = Field(ge=1, le=1440)
    source: ShortText

    @model_validator(mode="after")
    def ordered(self):
        if self.opens_minute >= self.closes_minute:
            raise ValueError("Visit window must have positive duration")
        return self


# Luật xếp lịch: giờ bắt đầu/kết thúc ngày, số hoạt động tối đa, điểm bắt buộc/loại trừ.
class ScheduleConstraints(Model):
    day_start_minute: int = Field(default=0, ge=0, le=1439)
    day_end_minute: int = Field(default=1440, ge=1, le=1440)
    min_activity_minutes: int = Field(default=1, ge=1, le=1440)
    max_activities_per_day: int = Field(default=8, ge=1, le=8)
    required_place_ids: list[ShortText] = Field(default_factory=list, max_length=50)
    excluded_place_ids: list[ShortText] = Field(default_factory=list, max_length=50)
    visit_windows: dict[str, ScheduleWindow] = Field(default_factory=dict, max_length=50)

    @model_validator(mode="after")
    def consistent(self):
        if self.day_end_minute - self.day_start_minute < self.min_activity_minutes:
            raise ValueError("Daily window is shorter than minimum activity duration")
        if set(self.required_place_ids) & set(self.excluded_place_ids):
            raise ValueError("A place cannot be both required and excluded")
        for ids in (self.required_place_ids, self.excluded_place_ids):
            if len(set(ids)) != len(ids):
                raise ValueError("Constraint IDs must be unique")
        return self


# PlannerInput nhắc tới ScheduleConstraints trước khi lớp này được khai báo; dòng này cho Pydantic giải
# quyết tham chiếu đó.
PlannerInput.model_rebuild()


# Chi phí người dùng tự biết, thay cho giá tham khảo cùng loại.
class UserCost(Model):
    """A cost the user knows (hotel booked, food budget…); replaces the reference for its category."""

    category: Literal["lodging", "food", "transport", "other"]
    label: str = Field(min_length=1, max_length=80)
    amount_vnd: int = Field(gt=0, le=10_000_000_000)


# Đầu vào agent ngân sách.
class BudgetInput(Model):
    trip: TripRequest
    draft: Draft
    places: PlaceResult
    user_costs: list[UserCost] = Field(default_factory=list, max_length=10)
    # "What if" from the chat: a lodging price per room per night instead of the reference.
    lodging_per_night_vnd: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)


# Một dòng chi phí. kind: sourced = có nguồn, reference = giá tham khảo, user = người dùng nhập.
class BudgetLine(Model):
    """One part of the trip cost; kind says where the number comes from."""

    category: Literal["tickets", "places", "lodging", "food", "transport", "other"]
    label: str = Field(max_length=200)
    low_vnd: Decimal = Field(ge=0)
    high_vnd: Decimal = Field(ge=0)
    kind: Literal["sourced", "reference", "user"]
    detail: str = Field(default="", max_length=500)
    sources: list[str] = Field(default_factory=list, max_length=5)


# Gợi ý tiết kiệm và số tiền bớt được.
class SavingTip(Model):
    label: str = Field(max_length=200)
    detail: str = Field(default="", max_length=500)
    saving_vnd: Decimal = Field(ge=0)  # off the high estimate


# Kết quả tính chi phí cả chuyến so với ngân sách. Giá chưa biết nằm trong unknown_items, không bị coi là 0.
class BudgetResult(Model):
    currency: Literal["VND"] = "VND"
    known_subtotal: Decimal
    unknown_items: list[str]
    status: Literal["incomplete", "over_budget", "within_budget"]
    # Range from source price ranges (e.g. restaurants' priceRange x travelers), not a quote.
    estimated_low_vnd: Decimal | None = Field(default=None, ge=0)
    estimated_high_vnd: Decimal | None = Field(default=None, ge=0)
    estimate_basis: list[str] = Field(default_factory=list)
    # Whole-trip estimate: sourced tickets + reference lodging/food/transport (or the user's own costs).
    travel_style: TravelStyle | None = None
    budget_vnd: Decimal | None = None
    lines: list[BudgetLine] = Field(default_factory=list)
    total_low_vnd: Decimal | None = None
    total_high_vnd: Decimal | None = None
    per_person_high_vnd: Decimal | None = None
    # fits: even the high estimate fits; tight: only the low one does; over: neither; unknown: no reference.
    verdict: Literal["fits", "tight", "over", "unknown"] = "unknown"
    savings: list[SavingTip] = Field(default_factory=list)
    reference_checked: date | None = None
    # The city whose reference prices were used, or "Việt Nam (mức chung)" for the country-wide level.
    reference_area: str | None = None


# Phần dưới dùng cho Planning pattern: Planning Agent (LLM) viết một kế hoạch gồm các việc con (subtask),
# mỗi việc giao cho một agent.
AgentName = Literal["places", "place_search", "weather", "recommendation", "itinerary", "budget"]
CORE = ("places", "weather", "recommendation", "itinerary", "budget")
# Dependencies every plan must state, so the plan describes what will really happen.
# Phụ thuộc bắt buộc: xếp hạng cần địa điểm, xếp lịch cần xếp hạng và thời tiết, ngân sách cần lịch.
REQUIRED_EDGES = {"recommendation": {"places", "place_search"}, "itinerary": {"recommendation", "weather"},
                  "budget": {"itinerary"}}
MAX_TARGETED_SEARCHES = 4
MAX_REPLANS = 2


# Tham số của một lượt tìm thêm địa điểm theo yêu cầu.
class SubTaskInputs(Model):
    category: Literal["attraction", "restaurant", "hotel"] | None = None
    keyword: str = Field(default="", max_length=60)


# Một việc con: id, agent làm, mục tiêu, phụ thuộc vào việc nào.
class TravelSubTask(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,30}$")
    agent: AgentName
    goal: str = Field(min_length=3, max_length=300)
    inputs: SubTaskInputs = Field(default_factory=SubTaskInputs)
    depends_on: list[str] = Field(default_factory=list, max_length=8)


# Kế hoạch của Planning Agent. Validator dưới đây là 'cổng nộp bài': kế hoạch sai cấu trúc bị trả lại để LLM
# sửa.
class TravelPlan(Model):
    """Planning-pattern plan; validated as a submit gate (see app/agents/planning.py)."""

    subtasks: list[TravelSubTask] = Field(min_length=len(CORE), max_length=len(CORE) + MAX_TARGETED_SEARCHES)

    # Kiểm tra kế hoạch chạy được: id không trùng, đủ 5 việc chính, phụ thuộc đúng, không có vòng lặp.
    @model_validator(mode="after")
    def executable(self):
        ids = [t.id for t in self.subtasks]
        if len(set(ids)) != len(ids):
            raise ValueError("Subtask ids must be unique")
        for task in self.subtasks:
            if task.agent != "place_search":
                task.inputs = SubTaskInputs()  # inputs only mean something for targeted searches
        counts = {name: sum(t.agent == name for t in self.subtasks) for name in CORE}
        if any(n != 1 for n in counts.values()):
            raise ValueError("Exactly one subtask each for places, weather, recommendation, itinerary, budget")
        by_id = {t.id: t for t in self.subtasks}
        for task in self.subtasks:
            unknown = set(task.depends_on) - set(by_id)
            if unknown or task.id in task.depends_on:
                raise ValueError(f"Subtask {task.id} depends on unknown or itself: {sorted(unknown)}")
            if task.agent == "place_search":
                if task.inputs.category is None or not task.inputs.keyword.strip():
                    raise ValueError(f"place_search {task.id} needs a category and a keyword")
                if task.depends_on:
                    raise ValueError("place_search runs first and depends on nothing")
            needed = REQUIRED_EDGES.get(task.agent, set())
            have = {by_id[d].agent for d in task.depends_on}
            for agent in needed:
                if agent == "place_search":
                    searches = {t.id for t in self.subtasks if t.agent == "place_search"}
                    if not searches <= set(task.depends_on):
                        raise ValueError(f"{task.id} must depend on every place_search subtask")
                elif agent not in have:
                    raise ValueError(f"{task.id} ({task.agent}) must depend on a {agent} subtask")
        # Acyclic: repeatedly remove subtasks whose dependencies are done.
        # Sắp xếp topo: lần lượt bỏ các việc đã đủ phụ thuộc; không bỏ được việc nào nghĩa là có vòng lặp.
        done, pending = set(), dict(by_id)
        while pending:
            ready = [i for i, t in pending.items() if set(t.depends_on) <= done]
            if not ready:
                raise ValueError("Subtask dependencies form a cycle")
            for i in ready:
                done.add(i)
                pending.pop(i)
        return self

    def of(self, agent):
        return [t for t in self.subtasks if t.agent == agent]


# Kết quả quan sát sau khi chạy một việc con, đưa lại cho Planning Agent.
class Observation(Model):
    subtask_id: str
    outcome: Literal["ok", "no_results", "failed"]
    count: int = 0


# Một vòng lập kế hoạch (có thể lập lại khi thiếu kết quả).
class PlanRound(Model):
    round: int
    plan: TravelPlan
    observations: list[Observation] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=300)


# Lịch sử lập kế hoạch, hiển thị ở mục 'Agent đã lên kế hoạch thế nào'.
class PlanningTrace(Model):
    planner: Literal["llm", "default"]
    rounds: list[PlanRound]



# Kết quả một mục tự kiểm tra (Metacognition).
class CheckResult(Model):
    id: str = Field(max_length=80)
    label: str = Field(max_length=200)
    passed: bool
    detail: str = Field(max_length=500)
    misses: int = Field(default=0, ge=0, exclude=True)  # days the check failed on; for draft_score only


class SelfCheckRound(Model):
    round: int
    checks: list[CheckResult]


# Báo cáo tự kiểm tra: số vòng sửa, vòng được chọn, ai xếp lịch.
class SelfCheckReport(Model):
    """How the planner reviewed and revised its own draft before answering."""

    rounds: list[SelfCheckRound]
    revisions: int = 0
    chosen_round: int = 1
    final_passed: bool
    # "rules" when the itinerary LLM failed and the rule-based scheduler made the draft
    scheduled_by: Literal["llm", "rules", "demo", "manual"] = "llm"


# Kết quả cuối cùng trả cho trang: lịch, địa điểm, thời tiết, chi phí, cảnh báo, nơi ở. status luôn là 'bản
# nháp chưa xác minh'.
# Khoảng trống từ 60 phút trở lên trong ngày (đã trừ thời gian đi), kèm lý do để hiện trên lịch.
class FreeTime(Model):
    date: date
    start_minute: int = Field(ge=0, le=1439)
    end_minute: int = Field(ge=1, le=1440)
    reason: str = Field(max_length=200)


class PlanResponse(Model):
    request_id: UUID
    mode: Literal["demo", "live"]
    status: Literal["draft_unverified"] = "draft_unverified"
    draft: Draft
    places: list[Place]
    weather: WeatherResult
    budget: BudgetResult
    warnings: list[str]
    stays: list[Place] = Field(default_factory=list)
    planning: PlanningTrace | None = None
    self_check: SelfCheckReport | None = None
    free_time: list[FreeTime] = Field(default_factory=list, max_length=100)
