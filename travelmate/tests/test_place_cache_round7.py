"""Round 7: fast repeated place searches. One cache key whatever the accents, stale-while-revalidate,
one lookup per key at a time, the same quality warm as cold, and a warm-up that never blocks start-up.

Mocked map sources and a throwaway SQLite file: no network, no real database.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from test_place_search_round6 import MapGeo, at, provider, query

import app.tools.places.provider_wrappers as wrappers
from app.core.models import Place, PlaceResult
from app.main import Settings, create_app
from app.memory.store import Store
from app.tools.places.provider_wrappers import CachingProvider, place_key, warm_up


class Counting:
    """A place source that counts real lookups and can be made slow."""

    def __init__(self, delay=0):
        self.calls, self.delay = 0, delay

    async def search_places(self, query):
        self.calls += 1
        await asyncio.sleep(self.delay)
        name = f"Lần {self.calls}"
        places = [Place(id=f"p{self.calls}-{i}", name=name, address="Huế", latitude=16.46, longitude=107.59, source="osm",
                        types=["museum"]) for i in range(20)]
        return PlaceResult(places=places[: query.limit])

    async def search_cacheable(self, trip):
        self.calls += 1
        return PlaceResult(places=[]), True


def test_accents_case_and_spaces_share_one_key():
    assert place_key("Huế") == place_key("Hue") == place_key("  hue ") == place_key("HUẾ") == "hue"
    assert place_key("Đà Nẵng") == place_key("da nang")


async def test_hue_written_three_ways_is_looked_up_once(tmp_path):
    inner = Counting()
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data")
    results = [await cached.search_places(query(city)) for city in ("Huế", "Hue", "hue")]
    assert inner.calls == 1 and results[0] == results[1] == results[2]
    # Explore asks for 12, the planner for 20: one stored search of 20 answers both.
    twelve = await cached.search_places(query("Huế", limit=12))
    assert inner.calls == 1 and len(twelve.places) == 12


async def test_a_restarted_server_reads_the_database_not_the_map(tmp_path):
    inner = Counting()
    await CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data").search_places(query("Huế"))
    again = await CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data").search_places(query("Hue"))
    assert inner.calls == 1 and again.places[0].name == "Lần 1"


async def test_after_the_fresh_window_the_old_result_is_served_and_refreshed_in_the_background(tmp_path):
    inner = Counting(delay=0.05)
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data", fresh_s=0, stale_s=3600)
    await cached.search_places(query())
    started = time.perf_counter()
    stale = await cached.search_places(query())
    assert stale.places[0].name == "Lần 1" and time.perf_counter() - started < 0.04  # did not wait for the map
    await asyncio.gather(*cached.background)
    assert inner.calls == 2 and (await cached.search_places(query())).places[0].name.startswith("Lần")


async def test_past_the_stale_window_the_search_waits_for_new_data(tmp_path):
    inner = Counting()
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data", fresh_s=0, stale_s=0)
    await cached.search_places(query())
    await asyncio.sleep(0.01)
    assert (await cached.search_places(query())).places[0].name == "Lần 2" and inner.calls == 2


async def test_many_visitors_at_once_cause_one_lookup(tmp_path):
    inner = Counting(delay=0.05)
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data")
    results = await asyncio.gather(*(cached.search_places(query(city)) for city in ["Huế", "Hue"] * 5))
    assert inner.calls == 1 and all(r == results[0] for r in results)


async def test_warm_results_match_cold_ones(tmp_path):
    geo = MapGeo({"attraction": [at("hue", "c", "Hoàng Thành Huế", "castle", 0.8),
                                 at("hue", "m", "Bảo tàng Cổ vật Cung đình Huế", "museum", 1.2),
                                 at("hue", "p", "Chùa Thiên Mụ", "place_of_worship", 4)]})
    cold = await CachingProvider(provider(geo), Store(tmp_path / "c.sqlite3"), "open_data").search_places(query())
    warm = await CachingProvider(provider(geo), Store(tmp_path / "c.sqlite3"), "open_data").search_places(query("Hue"))
    assert warm.model_dump() == cold.model_dump()
    assert [p.rank_note for p in warm.places] == [p.rank_note for p in cold.places] and warm.places[0].distance_m


async def test_warm_up_fetches_only_what_is_not_fresh(tmp_path):
    inner = Counting()
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data")
    await cached.search_places(query("Huế", category="restaurant"))
    await warm_up(cached, cities=("Huế",), delay_s=0, pause_s=0, rounds=1)
    assert inner.calls == 1 + 2 + 1  # sights and stays searched, food already fresh, plus the trip pool
    await warm_up(cached, cities=("Hue",), delay_s=0, pause_s=0, rounds=1)
    assert inner.calls == 4  # everything fresh now, whatever the spelling


async def test_a_failing_city_does_not_stop_the_warm_up(tmp_path):
    class Broken(Counting):
        async def search_places(self, query):
            if query.destination == "Huế":
                raise RuntimeError("map down")
            return await super().search_places(query)

    inner = Broken()
    await warm_up(CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data"), cities=("Huế", "Đà Lạt"),
                  delay_s=0, pause_s=0, rounds=1)
    assert inner.calls == 3 + 2  # Đà Lạt's 3 groups and both pools


def test_warm_up_runs_in_the_background_and_start_up_does_not_wait(tmp_path, monkeypatch):
    from app.tools.places.open_data_provider import OpenDataProvider

    state = {"started": False, "cancelled": False}

    async def forever(cache, **_):
        state["started"] = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    monkeypatch.setattr(wrappers, "warm_up", forever)
    store = Store(tmp_path / "app.sqlite3")
    cached = CachingProvider(OpenDataProvider(geo=MapGeo({}), images=False), store, "open_data")
    started = time.perf_counter()
    with TestClient(create_app(Settings(_env_file=None), provider=cached, store=store)) as client:
        assert client.get("/health").status_code == 200
        assert state["started"] and time.perf_counter() - started < 5
    assert state["cancelled"]  # stopped with the server


def test_hiding_a_place_is_seen_by_the_next_search(tmp_path):
    store = Store(tmp_path / "h.sqlite3")
    store.remember_places([Place(id="x", name="Quán X", address="Huế", latitude=16.46, longitude=107.59, source="osm",
                                 types=["restaurant"]).model_dump(mode="json")])
    assert store.hidden_place_ids() == set()
    store.admin_update_place("admin-id", "x", hidden=True)
    assert store.hidden_place_ids() == {"x"}  # the 30-second memo is cleared on change


@pytest.mark.parametrize("name", ["Huế", "Đà Nẵng", "Đà Lạt"])
def test_popular_cities_are_warmed(name):
    assert name in wrappers.WARM_CITIES and len(wrappers.WARM_CITIES) == 8


def test_postgres_connections_are_reused_and_bad_ones_dropped(monkeypatch):
    from contextlib import contextmanager

    import app.memory.store as store_module

    class Conn:
        opened = 0
        statements = []  # every round trip: a statement, BEGIN, COMMIT or ROLLBACK

        def __init__(self, *_, autocommit=False, **__):
            Conn.opened += 1
            self.closed, self.status = False, store_module.psycopg.pq.TransactionStatus.IDLE
            self.info, self.autocommit = self, autocommit

        @property
        def transaction_status(self):
            return self.status

        def execute(self, statement, *_):
            Conn.statements.append(statement)
            if not self.autocommit:
                self.status = store_module.psycopg.pq.TransactionStatus.INTRANS
            return self

        @contextmanager
        def transaction(self):
            Conn.statements.append("BEGIN")
            yield
            Conn.statements.append("COMMIT")

        def rollback(self):
            if self.status != store_module.psycopg.pq.TransactionStatus.IDLE:
                Conn.statements.append("ROLLBACK")
            self.status = store_module.psycopg.pq.TransactionStatus.IDLE

        def commit(self):
            self.status = store_module.psycopg.pq.TransactionStatus.IDLE

        def close(self):
            self.closed = True

    monkeypatch.setattr(store_module.psycopg, "connect", Conn)
    store = Store("postgresql://example.invalid/db")  # fake driver: nothing leaves this process
    Conn.statements.clear()
    for _ in range(5):
        db = store.connect()
        db.execute("SELECT 1")
        db.close()  # kept for the next caller
    assert Conn.opened == 1
    # Autocommit: a read is one round trip, with no BEGIN before it or ROLLBACK after it (Neon is far away).
    assert Conn.statements == ["SELECT 1"] * 5
    db = store.connect()
    db.conn.closed = True  # the server dropped it
    db.close()
    store.connect().close()
    assert Conn.opened == 2
