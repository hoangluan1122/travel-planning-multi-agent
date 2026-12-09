"""Search sources: Photon first, live OpenStreetMap (Nominatim) when Photon is down; closed places never shown."""

from datetime import UTC, date, datetime

import httpx
import pytest

from app.tools.places.geo_places import GeoPlaceService, Locality, PublicGeoClient, closed_for_good

CENTRE = Locality(id="geonames:1", name="Đà Nẵng", latitude=16.0678, longitude=108.2208, feature_code="PPLA",
                  source_url="https://www.geonames.org/1/", fetched_at=datetime.now(UTC))


def item(osm_id, name, kind="restaurant", lat=16.0680, lon=108.2210, **tags):
    return {"osm_type": "node", "osm_id": osm_id, "lat": str(lat), "lon": str(lon), "category": "amenity",
            "type": kind, "name": name, "address": {"road": "Bạch Đằng", "city": "Đà Nẵng"}, "extratags": tags}


def service(handler):
    return GeoPlaceService(client=PublicGeoClient(transport=httpx.MockTransport(handler), interval=0))


@pytest.mark.parametrize("tags,closed", [
    ({}, False),
    ({"opening_hours": "Mo-Su 07:00-22:00"}, False),
    ({"opening_hours": "closed"}, True),
    ({"disused:amenity": "restaurant"}, True),
    ({"was:amenity": "cafe"}, True),
    ({"end_date": "2024-05-01"}, True),
    ({"end_date": "2099-01-01"}, False),
    ({"end_date": "2020"}, True),
    ({"end_date": "soon"}, False),
])
def test_closed_for_good(tags, closed):
    assert closed_for_good(tags, today=date(2026, 12, 8)) is closed


@pytest.mark.asyncio
async def test_photon_down_searches_live_openstreetmap_and_drops_closed_and_far_places():
    asked = []

    def handler(request):
        asked.append(request.url.host)
        if request.url.host == "photon.komoot.io":
            return httpx.Response(503)
        assert request.url.params["bounded"] == "1" and request.url.params["countrycodes"] == "vn"
        return httpx.Response(200, json=[
            item(1, "Bé Mặn", opening_hours="Mo-Su 10:00-22:00", website="https://bеman.example"),
            item(2, "Quán đã đóng", opening_hours="closed"),
            item(3, "Nhà hàng cũ", **{"disused:amenity": "restaurant"}),
            item(4, "Xa quá", lat=16.30, lon=108.30),
            item(5, "Không phải quán", kind="bank"),
            item(1, "Bé Mặn"),  # the same place again from another phrase
        ])

    places, metadata, _ = await service(handler).discover(CENTRE, "restaurant", 3000)
    assert [p.name for p in places] == ["Bé Mặn"]
    place = places[0]
    assert place.id == "osm:node/1" and place.source == "osm_nominatim"
    assert place.opening_hours_raw == "Mo-Su 10:00-22:00" and "Bạch Đằng" in place.address
    assert metadata[place.id].distance_m < 100
    assert asked[0] == "photon.komoot.io" and set(asked[1:]) == {"nominatim.openstreetmap.org"}


@pytest.mark.asyncio
async def test_keyword_search_on_nominatim_uses_the_keyword():
    queries = []

    def handler(request):
        if request.url.host == "photon.komoot.io":
            raise httpx.ConnectTimeout("down")
        queries.append(request.url.params["q"])
        return httpx.Response(200, json=[item(7, "Hải sản Năm Đảnh")])

    places, _, _ = await service(handler).discover(CENTRE, "restaurant", 3000, keyword="hải sản")
    assert queries == ["hải sản"] and [p.name for p in places] == ["Hải sản Năm Đảnh"]
