"""TravelMate web server: `uvicorn app.main:create_app --factory`.

This file only puts the pieces together:

- app/settings.py      configuration (environment and .env)
- app/services.py      the agents and data sources, chosen from the settings
- app/api/             the routes: plans.py (places, plans), chat.py, site.py (pages, health),
                       deps.py (who is calling, daily limits)
- app/trust/accounts.py  sign-up, sign-in, trips, favourites, reviews, admin
- app/protocols/a2a.py   the A2A endpoint for other agents
"""

# Điểm khởi động máy chủ web. Lệnh chạy: uvicorn app.main:create_app --factory.
# File này không chứa logic nghiệp vụ: nó chỉ đọc cấu hình, dựng các dịch vụ (agent, nguồn dữ liệu, cơ sở dữ
# liệu) rồi gắn từng nhóm endpoint vào ứng dụng FastAPI.

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from app.agents.plan_jobs import PlanJobs
from app.api.chat import create_chat_router
from app.api.deps import ApiDeps
from app.api.plans import create_plans_router
from app.api.site import FRONTEND, create_site_router, security_headers
from app.core import perf
from app.core.telemetry import configure_telemetry
from app.protocols.a2a import create_a2a_router
from app.services import build_services
from app.settings import Settings
from app.tools.places.provider_wrappers import CachingProvider, HidingProvider
from app.trust.accounts import create_accounts_router
from app.trust.policy import load_policies

# Older code and tests import these from app.main.
# Giữ các tên cũ để code và test cũ vẫn viết được `from app.main import ...`.
__all__ = ["CachingProvider", "HidingProvider", "Settings", "build_services", "create_app"]


# Làm nóng bộ nhớ đệm địa điểm ở nền khi máy chủ chạy (chỉ nguồn OpenStreetMap thật); không chặn khởi động hay
# /health, dừng khi máy chủ tắt.
def place_warmup(services):
    @asynccontextmanager
    async def lifespan(_app):
        from app.tools.places.open_data_provider import OpenDataProvider
        from app.tools.places.provider_wrappers import warm_up

        cache, task = services.provider, None
        while not isinstance(cache, CachingProvider) and isinstance(cache, HidingProvider):
            cache = cache.inner
        if (services.settings.travelmate_place_warmup and isinstance(cache, CachingProvider)
                and isinstance(cache.inner, OpenDataProvider)):
            task = asyncio.create_task(warm_up(cache))
        yield
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return lifespan


# Tạo ứng dụng FastAPI. Test truyền orchestrator/provider/chat/store giả để thay một phần; khi chạy thật thì
# mọi tham số đều để None và được dựng từ cấu hình.
def create_app(settings=None, orchestrator=None, provider=None, chat=None, store=None):
    """The FastAPI app. Tests pass their own orchestrator, provider, chat or store."""
    settings = settings or Settings()
    # Đọc và kiểm tra policies.json ngay khi dựng ứng dụng: file sai thì dừng ở đây, không đợi yêu cầu đầu tiên.
    load_policies()
    configure_telemetry(settings.travelmate_telemetry, "travelmate-api")
    # Cơ sở dữ liệu sản phẩm: PostgreSQL nếu có TRAVELMATE_DATABASE_URL, không thì một file SQLite.
    if store is None:
        from app.memory.store import Store

        store = Store(settings.travelmate_database_url or settings.travelmate_db, settings.travelmate_admin_email)
    # Dựng agent và nguồn địa điểm. hidden_ids: địa điểm admin đã ẩn; place_cache: dùng chính cơ sở dữ liệu
    # để lưu kết quả tìm 24 giờ.
    services = build_services(settings, orchestrator, provider, chat, hidden_ids=store.hidden_place_ids,
                              place_cache=store)
    # Danh sách các lịch trình đang tạo nền (nằm trong bộ nhớ của tiến trình).
    jobs = PlanJobs()

    app = FastAPI(title="TravelMate API", version="0.1.0", lifespan=place_warmup(services))
    # Lỗi nhập liệu bằng tiếng Việt, có tên trường dễ hiểu (app/api/errors.py).
    from fastapi.exceptions import RequestValidationError

    from app.api.errors import validation_error

    app.add_exception_handler(RequestValidationError, validation_error)
    # Lưu vào app.state để test và các phần khác lấy ra được.
    app.state.services, app.state.chat, app.state.store, app.state.plan_jobs = services, services.chat, store, jobs

    # Các hàm dùng chung cho mọi endpoint: ai đang gọi, hạn mức AI mỗi ngày.
    deps = ApiDeps(services.settings, store)
    # Gắn từng nhóm endpoint. Thứ tự có ý nghĩa: /api/v1/places/photo phải đứng trước /api/v1/places/{id}
    # của nhóm tài khoản.
    from app.specialists.routing import OSRMProvider

    roads = OSRMProvider() if services.settings.travelmate_mode == "live" else None  # demo: no network
    app.include_router(create_plans_router(deps, services.provider, services.orchestrator, jobs, services.photos, roads))
    app.include_router(create_chat_router(deps, services.chat))
    app.include_router(create_accounts_router(store, services.settings))
    app.include_router(create_a2a_router(services.chat, services.settings.travelmate_api_token))
    app.include_router(create_site_router(deps))

    # Thêm header bảo mật cho mọi phản hồi.
    app.middleware("http")(security_headers)
    # Nén HTML/CSS/JS/JSON từ 1 KB trở lên khi trình duyệt nhận gzip (Render không có Caddy nén hộ).
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
    # Đo thời gian từng chặng (SQL, API ngoài, LLM) cho mỗi yêu cầu: log + header Server-Timing. Đặt ngoài
    # cùng để tính cả các middleware khác.
    perf.instrument_httpx()
    app.middleware("http")(perf.middleware)
    # Phục vụ file tĩnh của giao diện (JS, CSS, ảnh, font) tại /ui/.
    app.mount("/ui", StaticFiles(directory=FRONTEND), name="ui")
    return app
