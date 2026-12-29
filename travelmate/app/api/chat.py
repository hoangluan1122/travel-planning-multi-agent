"""POST /api/v1/chat: one turn with the AI assistant (concierge + specialists, app/agents/concierge.py).

A signed-in user's conversation is saved to the database, so it can be reopened later, and
a plan made in the chat is saved to their trips. Anonymous conversations live in memory only.
"""

# Endpoint Trợ lý AI. Mỗi lượt: kiểm tra hạn mức -> nạp hội thoại cũ (nếu có) -> agent trả lời -> lọc địa
# điểm bị ẩn -> lưu hội thoại và lịch trình (nếu đã đăng nhập) -> trừ lượt.

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.agents.concierge import ChatRequest, ChatResponse, ChatSession
from app.agents.plan_jobs import PlanJobs
from app.api.deps import ApiDeps, Credentials
from app.api.plans import PLAN_TIMEOUT_S, failure
from app.core.llm.tool_loop import is_rate_limited
from app.memory.store import StoreError
from app.tools.places.place_media import plain

logger = logging.getLogger(__name__)

CHAT_TIMEOUT_S = PLAN_TIMEOUT_S
CHAT_SLOW = ("Nguồn dữ liệu (bản đồ, thời tiết hoặc Gemini) trả lời quá chậm nên mình đã dừng sau 3 phút. "
             "Cuộc trò chuyện vẫn được giữ; bạn gửi lại câu hỏi sau ít phút nhé.")
CHAT_FAILED = "Mình chưa trả lời được câu này. Cuộc trò chuyện vẫn được giữ; bạn gửi lại sau ít phút nhé."


# chat là ChatService (app/agents/concierge.py), giữ các phiên chat trong bộ nhớ.
def create_chat_router(deps: ApiDeps, chat, jobs=None):
    router = APIRouter()
    jobs = jobs or PlanJobs()
    store = deps.store

    # Sau khi máy chủ khởi động lại, phiên chat chỉ còn trong cơ sở dữ liệu: nạp lại để người dùng chat
    # tiếp.
    async def load_session(owner, session_id):
        """A saved conversation of this user that is not in memory (e.g. after a restart), or None."""
        if not (owner and session_id) or session_id in chat.store.sessions:
            return None
        try:
            saved = await asyncio.to_thread(store.chat, owner, session_id)
            return chat.store.put(ChatSession.load(saved["id"], owner, saved["state"]))
        except StoreError:
            return None  # unknown or someone else's: start a new conversation

    # Tiêu đề hội thoại là câu hỏi đầu tiên (tối đa 80 ký tự).
    async def save(owner, session, replies, first_message):
        """Save the conversation, and a plan made in it to the user's trips; returns that trip's id."""
        title = next((m.text for m in session.messages if m.role == "user"), first_message)[:80]
        await asyncio.to_thread(store.save_chat, owner, session.id, title, session.dump())
        planned = next((r for r in replies if r.plan is not None and r.trip is not None), None)
        if planned is None:
            return None
        request, result = planned.trip.model_dump(mode="json"), planned.plan.model_dump(mode="json")
        title = f"{planned.trip.destination} · {len(planned.plan.draft.days)} ngày (Trợ lý AI)"
        if session.trip_id:
            # An edit or a corrected detail ("thêm bữa tối ngày 2", "đi 2 người") updates the chat's trip; only another
            # destination is a new trip.
            try:
                saved = await asyncio.to_thread(store.trip, owner, session.trip_id)
                if plain(saved["request"]["destination"]) == plain(planned.trip.destination):
                    await asyncio.to_thread(store.update_trip, owner, session.trip_id, title, result, request)
                    return session.trip_id
            except StoreError:
                pass  # the user deleted that trip: save this plan as a new one
        saved_trip = await asyncio.to_thread(store.save_trip, owner, request, result, title)
        session.trip_id = saved_trip["id"]
        await asyncio.to_thread(store.save_chat, owner, session.id, title, session.dump())
        return saved_trip["id"]

    # Một lượt: agent trả lời -> lọc địa điểm bị ẩn -> lưu hội thoại và lịch (nếu đã đăng nhập).
    async def run_turn(owner, session, message):
        """(replies, trip_id) for one message in session; the conversation is saved even when a specialist fails."""
        try:
            session, replies = await chat.handle_turn(session.id, message, owner, session)
            for reply in replies:
                if reply.places:
                    reply.places = await deps.visible(reply.places)
                await deps.remember(reply.places + (reply.plan.places + reply.plan.stays if reply.plan else []))
            return replies, (await save(owner, session, replies, message) if owner else None)
        except BaseException:
            if owner:  # keep what the user said (destination, days, interests) for the next message
                try:
                    title = next((m.text for m in session.messages if m.role == "user"), message)[:80]
                    await asyncio.to_thread(store.save_chat, owner, session.id, title, session.dump())
                except Exception as exc:
                    logger.warning("chat save outcome=failed error_type=%s", type(exc).__name__)
            raise

    async def open_session(owner, session_id):
        return await load_session(owner, session_id) or chat.store.get(session_id, owner)

    # Một lượt chat. Agent có thể trả về nhiều câu trả lời (ví dụ chuyển từ trợ lý sang chuyên gia).
    @router.post("/api/v1/chat", response_model=ChatResponse, dependencies=[Depends(deps.authorize)])
    async def chat_turn(data: ChatRequest, request: Request, credentials: Credentials):
        charged = await deps.quota_owner(request, credentials, "chat")
        user = await deps.user(request, credentials)
        owner = user["id"] if user else None
        try:
            session = await open_session(owner, data.session_id)
            replies, trip_id = await run_turn(owner, session, data.message)
        except Exception as exc:
            logger.warning("chat outcome=failed error_type=%s", type(exc).__name__)
            raise HTTPException(502, "Chat failed; retry shortly") from None
        await deps.charge(charged, "chat")
        return ChatResponse(session_id=session.id, reply=replies[0], replies=replies,
                            active_agent=session.active_agent, trip_id=trip_id)

    # Lượt chat chạy nền (trang web dùng): trả mã phiên ngay, trang hỏi tiến độ mỗi 2 giây. Lập lịch mất tới
    # 1-2 phút; một request HTTP dài như vậy có thể bị ngắt ("Failed to fetch") và làm mất cả mã phiên.
    @router.post("/api/v1/chat/jobs", status_code=202, dependencies=[Depends(deps.authorize)])
    async def start_chat(data: ChatRequest, request: Request, credentials: Credentials):
        """Start one chat turn in the background; poll GET /api/v1/chat/jobs/{job_id}. The session id comes back at once."""
        job_key, user = await deps.job_owner(request, credentials)
        running = jobs.running_for(job_key) if job_key != "public" else None  # visitors share no key
        if running is not None:
            raise HTTPException(409, {"message": "Trợ lý đang trả lời câu trước. Đợi xong rồi gửi tiếp nhé.",
                                      "job_id": running.id, "session_id": running.session_id})
        charged = await deps.quota_owner(request, credentials, "chat")
        owner = user["id"] if user else None
        session = await open_session(owner, data.session_id)

        async def work(job):
            try:
                async with asyncio.timeout(CHAT_TIMEOUT_S):
                    replies, trip_id = await run_turn(owner, session, data.message)
                await deps.charge(charged, "chat")
                job.trip_id = trip_id
                job.result = ChatResponse(session_id=session.id, reply=replies[0], replies=replies,
                                          active_agent=session.active_agent, trip_id=trip_id).model_dump(mode="json")
            except TimeoutError:
                job.fail(504, CHAT_SLOW)
            except Exception as exc:
                logger.warning("chat_job outcome=failed error_type=%s", type(exc).__name__)
                status, text = failure(exc) if is_rate_limited(exc) else (502, CHAT_FAILED)
                job.fail(status, text.replace("Thông tin bạn nhập", "Cuộc trò chuyện"))

        job = jobs.start(job_key, work)
        job.session_id = session.id
        return job.view()

    @router.get("/api/v1/chat/jobs/{job_id}", dependencies=[Depends(deps.authorize)])
    async def chat_job(job_id: str, request: Request, credentials: Credentials):
        job_key, _ = await deps.job_owner(request, credentials)
        job = jobs.get(job_id, job_key)
        if job is None:
            raise HTTPException(404, "Máy chủ vừa khởi động lại nên câu trả lời bị mất. Cuộc trò chuyện vẫn được giữ; bạn gửi lại câu hỏi nhé.")
        return job.view()

    return router
