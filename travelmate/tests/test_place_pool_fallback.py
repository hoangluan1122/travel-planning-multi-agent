"""A trip pool when the map sources are down (Render 502 "Nguồn địa điểm không phản hồi"): the last list kept
for that city is used, with a note, instead of failing the whole plan. Throwaway SQLite, no network."""

import logging
from datetime import date, timedelta

import pytest

from app.core.models import Place, PlaceResult, TripRequest
from app.memory.store import Store
from app.tools.places.geo_places import PublicGeoClient
from app.tools.places.open_data_provider import SourcesBusy
from app.tools.places.provider_wrappers import STALE_NOTE, CachingProvider


def trip(city="Huế"):
    start = date.today() + timedelta(days=7)
    return TripRequest(destination=city, start_date=start, end_date=start + timedelta(days=1), travelers=2,
                       budget_vnd=5_000_000, interests=[])


class Pool:
    """Answers with the queued outcomes in turn: (places, complete) or an exception."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    async def search_cacheable(self, trip):
        self.calls += 1
        got = self.outcomes.pop(0)
        if isinstance(got, Exception):
            raise got
        names, complete = got
        return PlaceResult(places=[Place(id=n, name=n, address="Huế", latitude=16.46, longitude=107.59,
                                         source="osm", types=["museum"]) for n in names]), complete


async def test_an_expired_pool_is_used_when_the_sources_are_down(tmp_path):
    cached = CachingProvider(Pool((["Đại Nội"], True), SourcesBusy("down")), Store(tmp_path / "c.sqlite3"),
                             "open_data", ttl_s=0)
    await cached.search(trip())
    got = await cached.search(trip("Hue"))
    assert [p.name for p in got.places] == ["Đại Nội"] and STALE_NOTE in got.warnings[-1]


async def test_a_pool_without_landmarks_is_kept_only_as_a_fallback(tmp_path):
    inner = Pool((["Chợ Đông Ba"], False), (["Chùa Thiên Mụ"], True), SourcesBusy("down"))
    cached = CachingProvider(inner, Store(tmp_path / "c.sqlite3"), "open_data")
    await cached.search(trip())
    # Not served while the sources answer: the next plan still asks for the complete list.
    assert [p.name for p in (await cached.search(trip())).places] == ["Chùa Thiên Mụ"] and inner.calls == 2


async def test_the_partial_pool_saves_the_plan_when_nothing_better_is_kept(tmp_path):
    cached = CachingProvider(Pool((["Chợ Đông Ba"], False), SourcesBusy("down")), Store(tmp_path / "c.sqlite3"),
                             "open_data")
    await cached.search(trip())
    got = await cached.search(trip())
    assert [p.name for p in got.places] == ["Chợ Đông Ba"] and STALE_NOTE in got.warnings[-1]


async def test_with_nothing_kept_the_error_reaches_the_traveller(tmp_path):
    cached = CachingProvider(Pool(SourcesBusy("down")), Store(tmp_path / "c.sqlite3"), "open_data")
    with pytest.raises(SourcesBusy):
        await cached.search(trip())


async def test_other_errors_are_not_hidden_by_an_old_pool(tmp_path):
    cached = CachingProvider(Pool((["Đại Nội"], True), ValueError("bug")), Store(tmp_path / "c.sqlite3"),
                             "open_data", ttl_s=0)
    await cached.search(trip())
    with pytest.raises(ValueError):
        await cached.search(trip())


async def test_queue_time_in_the_source_log_is_the_wait_not_the_clock(caplog):
    import httpx

    client = PublicGeoClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"a": 1})), interval=0)
    with caplog.at_level(logging.INFO, logger="app.tools.places.geo_places"):
        await client.get("https://photon.example/api/", [("q", "x")])
    line = next(r.getMessage() for r in caplog.records if "place_source" in r.getMessage())
    assert int(line.rsplit("queued_ms=", 1)[1]) < 1000
