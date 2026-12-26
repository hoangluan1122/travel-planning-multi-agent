"""Routes for places and plans.

POST /api/v1/places/search      places for a stated wish ("mì Quảng ở Đà Nẵng")
GET  /api/v1/places/photo       Google photo redirect (only names this server handed out)
POST /api/v1/plans/jobs         start a plan in the background (what the web page uses)
GET  /api/v1/plans/jobs/{id}    its stage, then its result
POST /api/v1/plans/preview      a plan in one request (kept for scripts and the live check)
POST /api/v1/route              the road route through a day's stops, for the day map
"""

# Endpoint địa điểm và lịch trình. Trang web dùng /plans/jobs (chạy nền, xem tiến độ); /plans/preview trả
# lịch trình trong một yêu cầu, giữ lại cho script và kiểm tra trang thật.

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.api.deps import ApiDeps, Credentials, log_plan_failure
from app.core import perf
from app.core.base import AgentError
from app.core.llm.tool_loop import is_rate_limited, is_transient
from app.core.models import PlaceResult, PlaceSearchRequest, PlanResponse, TripRequest

logger = logging.getLogger(__name__)

# Một lần tạo lịch không được treo: lượt đo chậm nhất vòng 10–11 dưới 70 giây, kể cả các lần thử lại Gemini.
PLAN_TIMEOUT_S = 180
SLOW_SOURCES = ("Nguồn dữ liệu (bản đồ, thời tiết hoặc Gemini) trả lời quá chậm nên đã dừng sau 3 phút. "
                "Thông tin bạn nhập vẫn được giữ; vui lòng thử lại sau ít phút.")
AI_QUOTA = ("Gemini đang hết hạn mức miễn phí nên chưa tạo được lịch trình. Thông tin bạn nhập vẫn được giữ; "
            "vui lòng thử lại sau 1–2 phút.")


# Lỗi tạo lịch -> (mã HTTP, câu tiếng Việt nói rõ nhóm nguyên nhân). Lỗi người dùng sửa được (UserError,
# AgentError có câu tiếng Việt) giữ nguyên câu của nó.
def failure(exc):
    if is_rate_limited(exc):
        return 429, AI_QUOTA
    if is_transient(exc):
        return 503, SLOW_SOURCES
    if isinstance(exc, AgentError) and not str(exc).isascii():
        return 502, str(exc)
    return 502, "Chưa tạo được lịch trình. Thông tin bạn nhập vẫn được giữ; vui lòng thử lại sau ít phút."


class RouteStop(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RouteRequest(BaseModel):
    stops: list[RouteStop] = Field(min_length=2, max_length=10)


# Tạo nhóm endpoint. Các hàm bên trong dùng biến của hàm ngoài (provider, orchestrator, jobs...).
def create_plans_router(deps: ApiDeps, provider, orchestrator, jobs, photos=None, roads=None):
    router = APIRouter()
    # Gắn vào endpoint nào thì endpoint đó cần token hoặc đăng nhập.
    authorized = [Depends(deps.authorize)]
    store = deps.store

    # Chuyển hướng tới ảnh Google mà không lộ khoá Google Maps.
    @router.get("/api/v1/places/photo", include_in_schema=False)
    async def place_photo(ref: str):
        # No bearer token: <img> tags cannot send one. Only photo names this server returned
        # in a search are resolved, so the key cannot be spent on arbitrary requests.
        if photos is None:
            raise HTTPException(404, "Photos are not enabled")
        try:
            uri = await photos.resolve(ref)
        except Exception:
            raise HTTPException(502, "Photo unavailable") from None
        if uri is None:
            raise HTTPException(404, "Unknown photo")
        return RedirectResponse(uri, status_code=302, headers={"Cache-Control": "private, max-age=3000"})

    # Đường đi của một ngày để vẽ bản đồ: đường bộ thật (OSRM); không có thì nối thẳng và ghi rõ là ước tính.
    @router.post("/api/v1/route", dependencies=authorized)
    async def day_route(data: RouteRequest):
        from app.specialists.routing import RoutePoint
        from app.tools.places.place_media import distance_km

        if roads is not None:
            try:
                points = [RoutePoint(id=str(i), latitude=s.latitude, longitude=s.longitude) for i, s in enumerate(data.stops)]
                path = await roads.route(points, radius_m=None)
                return {"source": "road", "distance_m": path.distance_m, "duration_s": path.duration_seconds,
                        "legs": [{"distance_m": d, "duration_s": s}
                                 for d, s in zip(path.leg_distances_m, path.leg_durations_seconds)],
                        "line": [[lat, lon] for lon, lat in path.geometry.coordinates]}
            except (AgentError, TimeoutError):
                pass  # the map still shows the order, with straight lines
        stops = data.stops
        legs = [distance_km(a.latitude, a.longitude, b.latitude, b.longitude) * 1000 for a, b in zip(stops, stops[1:])]
        return {"source": "straight", "distance_m": sum(legs), "duration_s": None,
                "legs": [{"distance_m": m, "duration_s": None} for m in legs],
                "line": [[s.latitude, s.longitude] for s in stops]}

    # Tìm địa điểm theo từ khoá (ví dụ 'mì Quảng'); lỗi được đổi thành mã HTTP rõ ràng: 504 quá giờ, 502
    # nguồn lỗi.
    @router.post("/api/v1/places/search", response_model=PlaceResult, dependencies=authorized)
    async def search_places(query: PlaceSearchRequest):
        try:
            result = await provider.search_places(query)
            result = result.model_copy(update={"places": await deps.visible(result.places),
                                               "alternatives": await deps.visible(result.alternatives)})
            await deps.remember(result.places + result.alternatives)  # both open on the place page
            return result
        except TimeoutError:
            raise HTTPException(504, "Place lookup timed out") from None
        except AgentError as exc:
            raise HTTPException(502, str(exc)) from None
        except Exception:
            raise HTTPException(502, "Place lookup failed") from None

    # Tạo lịch trình và chờ đến khi xong. Hạn mức được kiểm tra trước, trừ sau khi thành công.
    @router.post("/api/v1/plans/preview", response_model=PlanResponse, dependencies=authorized)
    async def preview(trip: TripRequest, request: Request, credentials: Credentials):
        owner = await deps.quota_owner(request, credentials, "plan")
        try:
            plan = await orchestrator.plan(trip)
            await deps.remember(plan.places + plan.stays)
            await deps.charge(owner, "plan")
            return plan
        except TimeoutError:
            raise HTTPException(504, "Agent processing timed out") from None
        except AgentError as exc:
            raise HTTPException(502, str(exc)) from None
        except Exception as exc:
            log_plan_failure("plan_preview", exc)
            raise HTTPException(502, "Planning failed; check provider configuration and retry") from None

    # Endpoint trang web dùng. Trả về ngay mã job (202); trình duyệt hỏi tiến độ mỗi 2 giây.
    @router.post("/api/v1/plans/jobs", status_code=202, dependencies=authorized)
    async def start_plan(trip: TripRequest, request: Request, credentials: Credentials):
        """Start a plan in the background; poll GET /api/v1/plans/jobs/{job_id} for its stage and result.

        A signed-in user's plan is saved to their trips when it is ready, so closing the page
        loses nothing. One plan at a time per account: a second start returns 409 with the
        running job's id.
        """
        owner, user = await deps.job_owner(request, credentials)
        # Mỗi người chỉ một lịch trình đang tạo; trả 409 kèm mã job đang chạy để trang theo dõi tiếp.
        running = jobs.running_for(owner)
        if running is not None:
            raise HTTPException(409, {"message": "Bạn đang có một lịch trình đang được tạo. Đợi xong rồi tạo tiếp.",
                                      "job_id": running.id})
        quota = await deps.quota_owner(request, credentials, "plan")

        # Phần việc chạy nền: tạo lịch, lưu địa điểm, trừ lượt, lưu vào 'Chuyến đi của tôi' nếu đã đăng
        # nhập. Mọi lỗi được ghi vào job thay vì ném ra ngoài.
        async def work(job):
            try:
                async with asyncio.timeout(PLAN_TIMEOUT_S):
                    plan = await orchestrator.plan(trip)
                with perf.span("remember_places"):
                    await deps.remember(plan.places + plan.stays)
                await deps.charge(quota, "plan")
                result = plan.model_dump(mode="json")
                if user is not None:
                    # Báo tiến độ 'Đang lưu' cho trang.
                    job.update("saving", {})
                    try:
                        with perf.span("save_db"):
                            saved = await asyncio.to_thread(
                                store.save_trip, user["id"], trip.model_dump(mode="json"), result,
                                f"{trip.destination} · {len(plan.draft.days)} ngày")
                        job.trip_id = saved["id"]
                    except Exception as exc:  # the plan is still shown; the page can save it again
                        logger.warning("plan_job save outcome=failed error_type=%s", type(exc).__name__)
                job.result = result
            except TimeoutError:
                job.fail(504, SLOW_SOURCES)
            except Exception as exc:
                if not isinstance(exc, AgentError):
                    log_plan_failure("plan_job", exc)
                job.fail(*failure(exc))

        return jobs.start(owner, work).view()

    # Trả trạng thái job: đang ở bước nào, hoặc kết quả, hoặc lỗi.
    @router.get("/api/v1/plans/jobs/{job_id}", dependencies=authorized)
    async def plan_job(job_id: str, request: Request, credentials: Credentials):
        owner, _ = await deps.job_owner(request, credentials)
        job = jobs.get(job_id, owner)
        if job is None:
            raise HTTPException(404, "Không tìm thấy yêu cầu tạo lịch trình này (có thể máy chủ vừa khởi động lại).")
        return job.view()

    return router
