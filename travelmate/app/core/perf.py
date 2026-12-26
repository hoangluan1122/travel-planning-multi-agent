"""Per-request performance counters and a per-request memo.

Counts database statements, outside HTTP calls and LLM calls with their time, logs one line per
API request (`perf GET /api/v1/me/trips status=200 ms=412 db=2/190ms ext=0/0ms llm=0/0ms`) and
sends the same numbers in a Server-Timing header. Only route templates and numbers are logged:
never ids, personal data, URLs with keys or prompts.
"""

# Đo hiệu năng theo từng yêu cầu: số câu SQL, số lượt gọi API ngoài, số lượt gọi LLM và thời gian của mỗi
# loại; một dòng log cho mỗi yêu cầu API và header Server-Timing. Kèm bộ nhớ "theo yêu cầu" (memo): cùng
# khoá trong một yêu cầu chỉ hỏi một lần, hết yêu cầu là bỏ, không bao giờ dùng chung giữa hai yêu cầu.

import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

logger = logging.getLogger("app.perf")
KINDS = ("db", "ext", "llm")
_current = ContextVar("travelmate_perf", default=None)


class Perf:
    def __init__(self):
        self.started = time.perf_counter()
        self.n = dict.fromkeys(KINDS, 0)
        self.ms = dict.fromkeys(KINDS, 0.0)
        self.memo = {}
        self.spans = {}  # stage name -> ms (stages that run side by side overlap)
        self.llm_calls = []  # one entry per model call: agent, ms, input/output tokens

    def elapsed_ms(self):
        return (time.perf_counter() - self.started) * 1000

    def summary(self):
        return " ".join(f"{k}={self.n[k]}/{self.ms[k]:.0f}ms" for k in KINDS)

    def stats(self):
        stats = {"ms": round(self.elapsed_ms()), **{k: self.n[k] for k in KINDS}}
        if self.spans:
            stats["stages"] = {k: round(v) for k, v in self.spans.items()}
        if self.llm_calls:
            stats["llm_calls"] = self.llm_calls
            stats["tokens"] = {k: sum(c[k] or 0 for c in self.llm_calls) for k in ("in", "out")}
        return stats


def begin():
    """Start counting in the current context (a request, or a background job's own task)."""
    perf = Perf()
    _current.set(perf)
    return perf


def current():
    return _current.get()


def add(kind, started):
    """Count one call of `kind` that began at time.perf_counter() `started`."""
    perf = _current.get()
    if perf is not None:
        perf.n[kind] += 1
        perf.ms[kind] += (time.perf_counter() - started) * 1000


@contextmanager
def span(name):
    """Time one pipeline stage (several runs of the same stage add up)."""
    started = time.perf_counter()
    try:
        yield
    finally:
        perf = _current.get()
        if perf is not None:
            perf.spans[name] = perf.spans.get(name, 0.0) + (time.perf_counter() - started) * 1000


async def timed(name, awaitable):
    """await one stage under span(name), for stages that run side by side in asyncio.gather."""
    with span(name):
        return await awaitable


def llm_call(agent, started, usage=None):
    """Count one model call of `agent` with its tokens when the provider reports them."""
    add("llm", started)
    perf = _current.get()
    if perf is not None:
        usage = usage or {}
        perf.llm_calls.append({"agent": agent, "ms": round((time.perf_counter() - started) * 1000),
                               "in": usage.get("input_token_count"), "out": usage.get("output_token_count")})


async def memo(key, make):
    """await make() once per key within one request; outside a request, every call runs make()."""
    perf = _current.get()
    if perf is None:
        return await make()
    if key not in perf.memo:
        perf.memo[key] = await make()
    return perf.memo[key]


async def middleware(request, call_next):
    """HTTP middleware: counters for this request, then a Server-Timing header and one log line."""
    perf = Perf()
    token = _current.set(perf)  # the endpoint (and its worker threads) see this same object
    try:
        response = await call_next(request)
    finally:
        _current.reset(token)
    total = perf.elapsed_ms()
    response.headers["Server-Timing"] = ", ".join(
        [f"app;dur={total:.0f}", *(f'{k};dur={perf.ms[k]:.0f};desc="{perf.n[k]}"' for k in KINDS)])
    if request.url.path.startswith("/api/") or request.url.path == "/":
        route = getattr(request.scope.get("route"), "path", request.url.path)
        logger.info("perf %s %s status=%d ms=%.0f %s", request.method, route, response.status_code, total,
                    perf.summary())
    return response


# Đếm mọi lượt gọi HTTP ra ngoài ở một chỗ, thay vì sửa từng nơi tạo httpx.AsyncClient (OSM, Open-Meteo,
# Wikipedia, ảnh...). Lượt gọi Gemini được đếm ở vòng lặp LLM (google-genai có thể chạy qua aiohttp).
def instrument_httpx():
    if getattr(httpx.AsyncClient.send, "_travelmate_perf", False):
        return
    original = httpx.AsyncClient.send

    async def send(self, request, **kwargs):
        started = time.perf_counter()
        try:
            return await original(self, request, **kwargs)
        finally:
            if not request.url.host.endswith("generativelanguage.googleapis.com"):
                add("ext", started)

    send._travelmate_perf = True
    httpx.AsyncClient.send = send
