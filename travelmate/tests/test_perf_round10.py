"""Round 10: performance guards. Query counts that do not grow with the list, the per-request memo,
the "not found" cache, keyset pages, gzip and cache headers."""

# Vòng 10: kiểm tra chống hồi quy hiệu năng.

import asyncio
import contextvars
import os
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core import perf
from app.core.models import PlaceResult, PlaceSearchRequest
from app.main import Settings, create_app
from app.memory import store as store_module
from app.memory.store import Store
from app.tools.places import provider_wrappers
from app.tools.places.open_data_provider import DestinationNotFound
from app.tools.places.provider_wrappers import CachingProvider

PASSWORD = "matkhau-dai-123"
TABLES = ("place_cache, messages, daily_usage, audit, chats, reports, reviews, favorites, places, trip_shares, "
          "trips, resets, sessions, users")


@pytest.fixture(params=["sqlite", "postgresql"])
def store(request, tmp_path):
    if request.param == "sqlite":
        return Store(tmp_path / "p.sqlite3")
    url = os.environ.get("TRAVELMATE_TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("Set TRAVELMATE_TEST_DATABASE_URL to a disposable PostgreSQL database")
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TABLES} CASCADE")
    return Store(url)


def client_for(store):
    return TestClient(create_app(Settings(_env_file=None, travelmate_api_token="operator-token"), store=store))


def signup(client, email):
    r = client.post("/api/v1/auth/signup", json={"email": email, "password": PASSWORD, "name": email[:2]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]["id"]


def trip_request():
    start = date.today() + timedelta(days=30)
    return {"destination": "Huế", "start_date": start.isoformat(), "end_date": (start + timedelta(days=2)).isoformat(),
            "travelers": 2, "budget_vnd": 6000000}


def big_result(i):
    """A saved plan as large as a real one (~70 KB): three days and padding standing in for the places."""
    return {"request_id": f"req-{i}", "draft": {"days": [{"items": []}, {"items": []}, {"items": []}]},
            "places": [{"id": f"p{n}", "name": "x" * 600} for n in range(110)]}


def sql_count(response):
    """Number of SQL statements of a request, from its Server-Timing header."""
    db = next(part for part in response.headers["server-timing"].split(", ") if part.startswith("db;"))
    return int(db.split('desc="')[1].rstrip('"'))


def places(n):
    return [{"id": f"osm:node/{k}", "name": f"Nơi {k}", "address": "Huế", "latitude": 16.4, "longitude": 107.5,
             "source": "osm", "types": ["attraction"]} for k in range(n)]


# --- lists: one query whatever their length -------------------------------------------------------------

def test_list_query_counts_do_not_grow_with_the_number_of_items(store):
    client = client_for(store)
    counts = {}
    for n, email in ((2, "a@example.com"), (20, "b@example.com")):
        headers, uid = signup(client, email)
        store.remember_places(places(n))
        for k in range(n):
            store.save_trip(uid, trip_request(), big_result(k), f"Chuyến {k}")
            store.set_favorite(uid, f"osm:node/{k}", True)
        trips = client.get("/api/v1/me/trips", headers=headers)
        favorites = client.get("/api/v1/me/favorites", headers=headers)
        page = client.get("/api/v1/places/osm:node/0", headers=headers)
        assert len(trips.json()) == n and len(favorites.json()) == n and page.json()["favorite"] is True
        counts[n] = [sql_count(trips), sql_count(favorites), sql_count(page)]
    assert counts[2] == counts[20] == [2, 2, 3]  # sign-in + one list query; place page: sign-in + 2


def test_trip_list_never_reads_the_saved_plans(store, monkeypatch):
    uid = store.signup("c@example.com", PASSWORD, "C")[1]["id"]
    for k in range(5):
        store.save_trip(uid, trip_request(), big_result(k), f"Chuyến {k}")
    parsed = []
    real = store_module.json.loads
    monkeypatch.setattr(store_module.json, "loads", lambda text, *a, **kw: parsed.append(len(text)) or real(text, *a, **kw))
    page, following = store.trip_list(uid)
    assert following is None and len(page) == 5
    assert page[0]["days"] == 3 and page[0]["request_id"] == "req-4" and page[0]["destination"] == "Huế"
    assert max(parsed) < 1000  # only the small request column; each ~70 KB result stays in the database


# --- keyset pages ----------------------------------------------------------------------------------------

def test_trip_pages_follow_the_cursor_without_repeats_or_gaps(store):
    client = client_for(store)
    headers, uid = signup(client, "d@example.com")
    _, other = signup(client, "e@example.com")
    own = [store.save_trip(uid, trip_request(), big_result(k), f"Của tôi {k}")["id"] for k in range(23)]
    shared = [store.save_trip(other, trip_request(), big_result(k), f"Được chia sẻ {k}")["id"] for k in range(4)]
    for trip_id in shared:
        store.share_trip(other, trip_id, "d@example.com", "viewer")
    seen, cursor = [], None
    while True:
        r = client.get("/api/v1/me/trips", params={"limit": 10, **({"cursor": cursor} if cursor else {})},
                       headers=headers)
        assert r.status_code == 200 and len(r.json()) <= 10
        seen += r.json()
        cursor = r.headers.get("x-next-cursor")
        if not cursor:
            break
    ids = [t["id"] for t in seen]
    assert len(ids) == len(set(ids)) == 27 and set(ids) == set(own) | set(shared)
    assert [t["access"] for t in seen] == ["owner"] * 23 + ["viewer"] * 4  # own trips first, as before
    assert all("owner_name" in t for t in seen[23:]) and not any("owner_name" in t for t in seen[:23])
    assert len(client.get("/api/v1/me/trips", headers=headers).json()) == 27  # default page: 100
    assert client.get("/api/v1/me/trips", params={"limit": 201}, headers=headers).status_code == 422
    assert client.get("/api/v1/me/trips", params={"cursor": "rubbish"}, headers=headers).status_code == 422


# --- per-request memo --------------------------------------------------------------------------------------

def test_request_memo_asks_once_per_request_and_never_across_requests():
    calls = []

    async def lookup(user):
        async def make():
            calls.append(user)
            return {"id": user}
        return await perf.memo(("session", "same-token"), make)

    async def one_request(user):
        perf.begin()
        return [await lookup(user), await lookup(user)]

    first = contextvars.Context().run(asyncio.run, one_request("an"))
    second = contextvars.Context().run(asyncio.run, one_request("binh"))
    assert first == [{"id": "an"}] * 2 and second == [{"id": "binh"}] * 2  # same key, two requests: no sharing
    assert calls == ["an", "binh"]


def test_each_user_is_read_once_per_request_and_sees_only_themselves(store, monkeypatch):
    client = client_for(store)
    first, _ = signup(client, "f@example.com")
    second, _ = signup(client, "g@example.com")
    lookups = []
    real = store.user_for_token
    monkeypatch.setattr(store, "user_for_token", lambda token: lookups.append(token) or real(token))
    # Starting a plan asks who is calling three times (access, job owner, daily limit).
    r = client.post("/api/v1/plans/jobs", json=trip_request(), headers=first)
    assert r.status_code == 202 and len(lookups) == 1
    assert client.get("/api/v1/me", headers=first).json()["email"] == "f@example.com"
    assert client.get("/api/v1/me", headers=second).json()["email"] == "g@example.com"
    assert len(lookups) == 3


# --- "not found" is cached too -----------------------------------------------------------------------------

class Missing:
    def __init__(self):
        self.calls = 0

    async def search_places(self, query):
        self.calls += 1
        raise DestinationNotFound(f"Không tìm thấy địa danh “{query.destination}” ở Việt Nam.")

    async def search(self, trip):
        return await self.search_places(trip)


def test_a_destination_that_does_not_exist_is_not_looked_up_again(tmp_path, monkeypatch):
    inner = Missing()
    cache = CachingProvider(inner, Store(tmp_path / "m.sqlite3"), "open_data")

    async def ask(destination):
        with pytest.raises(DestinationNotFound, match="Không tìm thấy"):
            await cache.search_places(PlaceSearchRequest(destination=destination))

    asyncio.run(ask("Xyzw Khôngcó"))
    for spelling in ("xyzw khongco", "  XYZW  Khôngcó "):  # one key whatever the accents, case or spaces
        asyncio.run(ask(spelling))
    assert inner.calls == 1
    later = time.monotonic() + provider_wrappers.MISSING_TTL_S * 1.2
    monkeypatch.setattr(provider_wrappers.time, "monotonic", lambda: later)
    asyncio.run(ask("Xyzw Khôngcó"))
    assert inner.calls == 2  # the short TTL ran out: the map is asked again


def test_an_empty_result_is_kept_like_any_other(tmp_path):
    class Empty:
        calls = 0

        async def search_places(self, query):
            Empty.calls += 1
            return PlaceResult(places=[])

    cache = CachingProvider(Empty(), Store(tmp_path / "e.sqlite3"), "open_data")
    for _ in range(3):
        assert asyncio.run(cache.search_places(PlaceSearchRequest(destination="Huế", keyword="kem bơ"))).places == []
    assert Empty.calls == 1


def test_cache_lifetimes_are_spread_but_stable_per_key():
    spreads = {provider_wrappers.spread(3600, f"k{n}") for n in range(50)}
    assert all(3240 <= s <= 3960 for s in spreads) and len(spreads) > 40
    assert provider_wrappers.spread(3600, "k1") == provider_wrappers.spread(3600, "k1")


# --- HTTP: gzip and cache headers -----------------------------------------------------------------------------

def test_responses_are_gzipped_and_decode_to_the_same_bytes(tmp_path):
    client = client_for(Store(tmp_path / "g.sqlite3"))
    for path in ("/", "/ui/travelmate-v2/integration.js", "/ui/travelmate-v2/system.css"):
        plain = client.get(path, headers={"Accept-Encoding": "identity"})
        packed = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in plain.headers
        assert packed.headers["content-encoding"] == "gzip" and packed.content == plain.content


def test_static_files_and_private_api_have_the_right_cache_headers(tmp_path):
    client = client_for(Store(tmp_path / "h.sqlite3"))
    script = client.get("/ui/travelmate-v2/integration.js")
    assert script.headers["cache-control"] == "no-cache" and script.headers["etag"]
    assert client.get("/ui/travelmate-v2/integration.js", headers={"If-None-Match": script.headers["etag"]}).status_code == 304
    font = client.get("/ui/travelmate-ui/assets/BeVietnamPro-Regular.woff2")
    assert font.status_code == 200 and font.headers["cache-control"] == "public, max-age=604800"
    headers, _ = signup(client, "h@example.com")
    for path in ("/api/v1/me/trips", "/api/v1/me/favorites", "/api/v1/me"):
        assert client.get(path, headers=headers).headers["cache-control"] == "no-store"
    assert "public" not in client.get("/api/v1/me/trips").headers.get("cache-control", "")
