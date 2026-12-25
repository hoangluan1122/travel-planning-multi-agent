"""Chat-client factories for Microsoft Agent Framework (MAF), the agent runtime.

MafPlanner mutates per-client settings (iteration limit), so every factory call
returns a new GeminiChatClient. The underlying google-genai client is shared within
one factory's lifetime and closed when the context exits.
"""

# Tạo client Gemini cho Microsoft Agent Framework từ khoá API và tên model.

import asyncio
import weakref
from contextlib import asynccontextmanager

# Một google-genai Client (và kết nối HTTPS của nó) cho mỗi vòng lặp sự kiện: lượt tạo lịch sau dùng lại kết
# nối thay vì bắt tay TLS mới với Gemini. GeminiChatClient vẫn tạo mới mỗi lượt (giới hạn vòng lặp riêng).
_SHARED = weakref.WeakKeyDictionary()  # event loop -> {api_key: Client}


@asynccontextmanager
async def maf_gemini_client_factory(api_key: str, model: str):
    from agent_framework.gemini import GeminiChatClient
    from google.genai import Client

    client = Client(api_key=api_key)
    try:
        yield lambda: GeminiChatClient(client=client, model=model)
    finally:
        try:
            await client.aio.aclose()
        finally:
            client.close()


def maf_gemini_client(api_key: str, model: str):
    """A new chat client per request over one shared google-genai client per event loop."""
    from agent_framework.gemini import GeminiChatClient
    from google.genai import Client

    try:
        clients = _SHARED.setdefault(asyncio.get_running_loop(), {})
    except RuntimeError:  # no event loop: nothing to share
        return GeminiChatClient(api_key=api_key, model=model)
    if api_key not in clients:
        clients[api_key] = Client(api_key=api_key)
    return GeminiChatClient(client=clients[api_key], model=model)
