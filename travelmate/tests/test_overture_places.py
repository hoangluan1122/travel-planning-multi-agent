"""Overture places: cleaning, duplicates, the local store and how GeoPlaceService uses it."""

from datetime import UTC, datetime

import pytest

from app.core.base import AgentError
from app.tools.places.geo_places import GeoPlaceService, Locality
from app.tools.places.overture_places import OvertureStore, clean_name, dedupe, keep, write_store

HUE = Locality(id="hue", name="Huế", latitude=16.4637, longitude=107.5909, feature_code="PPLA",
               source_url="https://example.test", fetched_at=datetime.now(UTC))


def raw(id, name, category, lat=16.4640, lon=107.5910, confidence=0.9, **extra):
    return {"id": id, "name": name, "basic_category": category, "taxonomy": extra.pop("taxonomy", category),
            "confidence": confidence, "operating_status": None, "lat": lat, "lon": lon,
            "websites": extra.pop("websites", None), "phones": ["+84 234 3823 456"], "address": "12 Lê Lợi",
            "country": extra.pop("country", "VN"), "updated": "2026-11-11T15:48:27Z", **extra}


def test_names_that_are_adverts_or_phone_numbers_are_dropped():
    assert clean_name("  Bún Bò  Huế O Phượng ") == "Bún Bò Huế O Phượng"
    assert clean_name("NGHĨA TRANG TẠI TP. HUẾ - 0903238993 - Trần Quyên") is None
    assert clean_name("x" * 71) is None and clean_name("A1") is None


def test_keep_maps_kinds_and_drops_doubtful_rows():
    assert keep(raw("a", "Cà phê Đời Thường", "coffee_shop"))["type"] == "cafe"
    assert keep(raw("b", "Phuoc HomeStay", "private_lodging"))["category"] == "hotel"
    assert keep(raw("c", "Chùa Thiên Mụ", "buddhist_place_of_worship"))["category"] == "heritage"
    assert keep(raw("d", "Quán Lạ", "restaurant", confidence=0.4)) is None  # unsure business page
    assert keep(raw("e", "Đại Nội Huế", "historic_site", confidence=0.65)) is None  # sights need 0.7
    assert keep(raw("f", "Hương An Viên", "real_estate_service")) is None  # not a traveller's kind
    assert keep(raw("g", "Phở Lào", "restaurant", country="LA")) is None
    assert keep(raw("h", "Quán Cũ", "restaurant", operating_status="permanently_closed")) is None
    assert keep(raw("i", "Quán Web", "restaurant", websites=["javascript:alert(1)"]))["website"] is None


def test_the_same_place_listed_many_times_keeps_its_surest_copy():
    rows = [keep(raw("1", "Đại Nội Huế", "historic_site", confidence=0.8)),
            keep(raw("2", "Đại nội huế", "historic_site", lat=16.4645, confidence=0.9)),  # ~55 m away
            keep(raw("3", "Đại Nội Huế", "historic_site", lat=16.4800, confidence=0.75))]  # 1.8 km: another
    assert sorted(r["id"] for r in dedupe(rows)) == ["2", "3"]


@pytest.fixture
def store(tmp_path):
    rows = [keep(r) for r in [
        raw("near", "Bún Bò Huế Mệ Kéo", "restaurant", confidence=0.7),
        raw("sure", "Nhà hàng Hải Sản Ánh", "restaurant", lat=16.47, confidence=0.95, taxonomy="seafood_restaurant"),
        raw("cafe", "Cà phê Muối", "coffee_shop", lat=16.468, confidence=0.8),
        raw("far", "Quán Xa", "restaurant", lat=16.60),
        raw("stay", "Khách sạn Saigon Morin", "hotel"),
        raw("temple", "Chùa Thiên Mụ", "buddhist_place_of_worship", lat=16.4534, lon=107.5448),
    ]]
    path = tmp_path / "places.sqlite"
    write_store(dedupe(rows), path, "2026-11-18.0")
    return OvertureStore.load(path)


def test_nearby_keeps_the_radius_and_kind_and_puts_surer_places_first(store):
    found = store.nearby(HUE, "restaurant", 5000)
    assert [p.id for p, _, _ in found] == ["overture:sure", "overture:cafe", "overture:near"]
    place, distance, phone = found[2]
    assert place.source == "overture" and place.types == ["restaurant"] and "Overture" in place.attribution
    assert distance < 100 and phone == "+84 234 3823 456"
    assert place.field_sources["name"] == "overture:2026-11-18.0"


def test_keywords_match_names_and_the_english_taxonomy(store):
    assert [p.id for p, _, _ in store.nearby(HUE, "restaurant", 5000, "bún bò")] == ["overture:near"]
    assert [p.id for p, _, _ in store.nearby(HUE, "restaurant", 5000, "hải sản")] == ["overture:sure"]


def test_a_missing_file_means_no_overture(tmp_path):
    assert OvertureStore.load(tmp_path / "missing.sqlite") is None


def osm(result=None, error=None):
    async def discover_osm(location, category, radius_m, keyword=""):
        if error:
            raise error
        return result

    return discover_osm


@pytest.mark.asyncio
async def test_food_comes_from_overture_first_and_sights_from_openstreetmap(store):
    geo = GeoPlaceService(overture=store)
    geo.discover_osm = osm(([], {}, 0))
    places, metadata, _ = await geo.discover(HUE, "restaurant", 5000)
    assert places[0].id == "overture:sure" and metadata["overture:sure"].address_precision == "street"

    osm_sight = GeoPlaceService(overture=store)
    osm_sight.discover_osm = osm((["osm"], {}, 0))
    assert (await osm_sight.discover(HUE, "heritage", 15000))[0] == ["osm"]


@pytest.mark.asyncio
async def test_each_source_backs_up_the_other(store):
    geo = GeoPlaceService(overture=store)
    geo.discover_osm = osm(error=AgentError("Photon and Nominatim down"))
    assert [p.id for p in (await geo.discover(HUE, "heritage", 15000))[0]] == ["overture:temple"]

    geo.discover_osm = osm((["osm"], {}, 0))
    assert (await geo.discover(HUE, "restaurant", 5000, "phở"))[0] == ["osm"]  # nothing in Overture

    without = GeoPlaceService(overture=False)
    without.discover_osm = osm(error=AgentError("down"))
    with pytest.raises(AgentError):
        await without.discover(HUE, "restaurant", 5000)
