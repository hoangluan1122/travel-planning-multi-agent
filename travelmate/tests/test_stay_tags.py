"""Round 9: lodging facts come only from OSM tags that are really there; old saved places still load."""

import pytest

from app.core.models import Place
from app.tools.places.osm_places import stay_tags


@pytest.mark.parametrize("tags,area,expected", [
    ({"stars": "3", "internet_access": "wlan", "wheelchair": "limited"}, "Thuận Hóa",
     {"stars": 3.0, "wifi": True, "wheelchair": "limited", "area": "Thuận Hóa"}),
    ({"stars": "4S", "internet_access": "no", "wheelchair": "no"}, None, {"stars": 4.0, "wifi": False, "wheelchair": "no"}),
    ({"stars": "3.5"}, "  ", {"stars": 3.5}),
    # Odd or missing values are dropped, never guessed: "terminal" is a computer, not wifi.
    ({"stars": "luxury", "internet_access": "terminal", "wheelchair": "maybe"}, None, {}),
    ({"stars": "0"}, None, {}),
    ({}, None, {}),
])
def test_only_real_tags_become_lodging_facts(tags, area, expected):
    assert stay_tags(tags, area) == expected


def test_places_saved_before_round_9_still_load():
    old = {"id": "osm:node/1", "name": "Hotel Saigon Morin", "address": "Huế", "latitude": 16.46,
           "longitude": 107.59, "source": "osm_photon", "types": ["hotel"]}
    place = Place.model_validate(old)
    assert (place.stars, place.wifi, place.wheelchair, place.area) == (None, None, None, None)
