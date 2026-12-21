"""Round 6: fuller place searches. Synonyms, tiered radius with "lân cận", category quotas, merged duplicates,
a ranking with its reasons, alternatives when nothing matches, a cache, one slow source not hanging the rest,
and "Huế và Đà Nẵng" recognised as two destinations.

Mocked map sources (no network), so CI measures the rules; live numbers are measured after deploy.
"""

import asyncio
import math
from datetime import UTC, date, datetime, timedelta

import pytest
from test_self_check import ScriptedLLM
from test_self_check_sync import days, spot

import app.tools.places.open_data_provider as odp
from app.core.base import UserError
from app.core.models import PlaceResult, PlaceSearchRequest, TripRequest
from app.tools.places.geo_places import Locality, LocalityChoiceRequired
from app.tools.places.open_data_provider import OpenDataProvider, SeveralDestinations
from app.tools.places.place_media import plain
from app.tools.places.provider_wrappers import CachingProvider
from app.tools.places.search_quality import destination_parts, expanded, ranked, with_distance

CITIES = {"hue": ("Huế", 16.4637, 107.5909), "da nang": ("Đà Nẵng", 16.0544, 108.2022),
          "da lat": ("Đà Lạt", 11.9404, 108.4583)}


def at(city, ident, name, kind, km_east):
    """A place km_east kilometres east of the city centre."""
    _, lat, lon = CITIES[city]
    return spot(ident, name, kind, lat=lat, lon=lon + km_east / (111.32 * math.cos(math.radians(lat))))


class MapGeo:
    """Photon/Nominatim stand-in: places by category, kept within the radius; a keyword matches names loosely."""

    def __init__(self, places, slow=()):
        self.places, self.slow, self.calls = places, set(slow), []

    async def resolve(self, destination, selected_id, scope):
        city = CITIES.get(plain(destination))
        if city is None:
            raise LocalityChoiceRequired([], "none")
        name, lat, lon = city
        return Locality(id=f"test:{plain(name)}", name=name, admin1=name, latitude=lat, longitude=lon,
                        feature_code="PPLA", source_url="https://example.test", fetched_at=datetime.now(UTC))

    async def province_seat(self, destination):
        return None

    async def landmarks(self, location, radius_m, keyword=""):
        return []

    async def discover(self, location, category, radius_m, keyword=""):
        self.calls.append((category, radius_m, keyword))
        if (category, keyword) in self.slow:
            await asyncio.sleep(1)
        center = (location.latitude, location.longitude)
        inside = [p for p in with_distance(self.places.get(category, []), *center) if p.distance_m <= radius_m]
        if keyword:
            inside = [p for p in inside if plain(keyword) in plain(p.name)]
        return [p.model_copy(update={"distance_m": None}) for p in inside], {}, 0


def provider(geo, **extra):
    return OpenDataProvider(geo=geo, images=False, **extra)


def trip(destination="Huế"):
    start = date.today() + timedelta(days=10)
    return TripRequest(destination=destination, start_date=start, end_date=start + timedelta(days=2), travelers=2,
                       budget_vnd=5_000_000, interests=[])


def query(destination="Huế", keyword="", category="attraction", **extra):
    return PlaceSearchRequest(destination=destination, category=category, keyword=keyword, **extra)


def food(place):
    return bool({"restaurant", "cafe", "fast_food", "food_court"} & set(place.types))


# --- synonyms -------------------------------------------------------------------------------------------------

def test_a_wish_expands_to_vietnamese_and_english_synonyms():
    assert expanded("Biển")[:4] == ["biển", "bãi biển", "beach", "bờ biển"] and {"đảo", "vịnh"} <= set(expanded("biển"))
    assert {"quán ăn", "nhà hàng", "đặc sản", "chợ đêm", "cà phê"} <= set(expanded("ẩm thực"))
    assert expanded("lang") == ["lang"]  # làng or lăng? not guessed
    assert expanded("Bún bò") == ["bún bò"]  # no entry: the keyword alone


async def test_synonyms_find_places_the_keyword_alone_misses():
    geo = MapGeo({"restaurant": [at("hue", "r1", "Nhà hàng Sông Hương", "restaurant", 1),
                                 at("hue", "r2", "Ẩm thực Vị Huế", "restaurant", 2),
                                 at("hue", "r3", "Quán Bún", "restaurant", 0.5)]})
    result = await provider(geo).search_places(query(keyword="ẩm thực", category="restaurant"))
    assert [p.name for p in result.places] == ["Ẩm thực Vị Huế", "Nhà hàng Sông Hương"]  # the keyword itself first
    assert result.places[1].rank_note.startswith("khớp “nhà hàng”")
    assert ("restaurant", 3000, "nhà hàng") in geo.calls and ("restaurant", 3000, "chợ đêm") in geo.calls


# --- tiered radius, "lân cận" ------------------------------------------------------------------------------------

async def test_few_results_widen_the_radius_and_far_places_are_marked_nearby():
    geo = MapGeo({"attraction": [at("hue", "t1", "Thác Mơ", "waterfall", 2), at("hue", "t2", "Thác Đỏ", "waterfall", 22)]})
    result = await provider(geo).search_places(query(keyword="thác"))
    near, far = result.places
    assert (near.name, near.nearby, far.name, far.nearby) == ("Thác Mơ", False, "Thác Đỏ", True)
    assert 21_000 < far.distance_m < 23_000 and "lân cận, cách trung tâm 22,0 km" in far.rank_note
    assert any("đã mở rộng tới 30,0 km" in w for w in result.warnings)
    assert [r for c, r, k in geo.calls if c == "attraction" and k == "thác"] == [3000, 15_000, 30_000]  # by tier


async def test_enough_results_nearby_do_not_widen():
    geo = MapGeo({"attraction": [at("hue", f"t{i}", f"Thác {i}", "waterfall", i) for i in range(1, 7)]})
    result = await provider(geo).search_places(query(keyword="thác"))
    assert len(result.places) == 6 and not any(p.nearby for p in result.places)
    assert max(r for _, r, _ in geo.calls) == 15_000


# --- quotas per group, the measured targets with mocked data -----------------------------------------------------

def city_data(city, sights_near, sights_far, meals, stays_near, stays_far):
    kinds = ["museum", "attraction", "monument", "viewpoint", "gallery", "zoo"]  # no kind may take the list
    return {
        "attraction": [at(city, f"{city}-s{i}", f"Điểm tham quan {i}", kinds[i % len(kinds)], 0.2 * i + 0.1)
                       for i in range(sights_near)]
        + [at(city, f"{city}-f{i}", f"Thắng cảnh xa {i}", kinds[i % len(kinds)], 6 + i) for i in range(sights_far)],
        "restaurant": [at(city, f"{city}-r{i}", f"Quán ngon {i}", "restaurant", 0.1 * i + 0.1) for i in range(meals)],
        "hotel": [at(city, f"{city}-h{i}", f"Khách sạn {i}", "hotel", 0.3 * i + 0.1) for i in range(stays_near)]
        + [at(city, f"{city}-H{i}", f"Nhà nghỉ xa {i}", "hotel", 8 + i) for i in range(stays_far)],
    }


@pytest.mark.parametrize("city,name", [("hue", "Huế"), ("da nang", "Đà Nẵng"), ("da lat", "Đà Lạt")])
async def test_each_city_pool_has_15_sights_10_meals_5_stays_after_merging(city, name):
    geo = MapGeo(city_data(city, sights_near=9, sights_far=12, meals=14, stays_near=2, stays_far=6))
    result = await provider(geo).search(trip(name))
    sights = [p for p in result.places if not food(p)]
    assert len(sights) >= 15 and sum(map(food, result.places)) >= 10 and len(result.stays) >= 5
    # Found only after widening: marked "lân cận", with their distance; the centre ones are not.
    assert all(p.nearby == (p.distance_m > 5000) for p in sights + result.stays)
    assert any(p.nearby for p in sights) and any(p.nearby for p in result.stays)
    assert len({p.id for p in result.places}) == len(result.places)
    assert not any("còn ít" in w for w in result.warnings)


async def test_too_little_data_says_the_real_counts_and_invents_nothing():
    geo = MapGeo(city_data("hue", sights_near=4, sights_far=0, meals=3, stays_near=1, stays_far=0))
    result = await provider(geo).search(trip())
    note = next(w for w in result.warnings if "còn ít" in w)
    assert "tham quan 4/15" in note and "ăn uống 3/10" in note and "lưu trú 1/5" in note and "30,0 km" in note
    assert len(result.places) == 7 and len(result.stays) == 1


# --- duplicates ----------------------------------------------------------------------------------------------------

async def test_one_place_under_several_records_is_listed_once():
    geo = MapGeo({"attraction": [
        at("hue", "a", "Sông Như Ý", "river", 1.0), at("hue", "b", "Sông Như Ý", "river", 1.3),
        at("hue", "c", "song nhu y", "river", 1.5),  # same name without accents, 500 m on
        at("hue", "d", "Chùa Ông", "temple", 1.0),
        at("hue", "e", "Chùa ông", "temple", 9.0),  # same name 8 km away: listed once anyway (as for chain shops)
        at("hue", "f", "Quán Cẩm", "attraction", 3), at("hue", "g", "Quán Cẩm - Bún Bò Huế", "attraction", 3.1),
    ]})
    result = await provider(geo).search_places(query(limit=20, radius_m=10_000))
    assert sorted(p.id for p in result.places) == ["a", "d", "f"]


# --- ranking --------------------------------------------------------------------------------------------------------

def test_ranking_puts_the_asked_kind_first_and_junk_last_with_reasons():
    places = with_distance([
        spot("junk", "Family home", "attraction", lat=16.06, lon=108.24),
        spot("church", "Nhà thờ Đức Mẹ Sao Biển", "attraction", lat=16.07, lon=108.24),
        spot("khe", "Bãi biển Mỹ Khê", "beach", lat=16.06, lon=108.25),
        spot("far", "Bãi biển Xa", "beach", lat=16.06, lon=108.40),
        spot("rated", "Cầu Rồng", "attraction", lat=16.061, lon=108.227, rating=4.7, rating_count=900),
        spot("plain", "Cau Tran Thi Ly", "attraction", lat=16.061, lon=108.227),
    ], 16.0544, 108.2022)
    order = ranked(places, expanded("biển"))
    assert [p.id for p in order] == ["khe", "far", "church", "rated", "plain", "junk"]
    notes = {p.id: p.rank_note for p in order}
    assert notes["khe"].startswith("đúng loại “biển”; có tên tiếng Việt; cách trung tâm")
    assert notes["church"].startswith("khớp “biển”") and "4.7★ (900 đánh giá)" in notes["rated"]
    assert notes["junk"] == "tên chung chung hoặc không phải tên địa điểm, xếp cuối"


# --- nothing found: say why, at least 5 alternatives with reason and distance --------------------------------------

HUE_WATER = [at("hue", "w1", "Sông An Cựu", "river", 0.9), at("hue", "w2", "Sông Như Ý", "river", 1.1),
             at("hue", "w3", "Bến Xưa Vĩ Dạ", "viewpoint", 1.7), at("hue", "w4", "Hồ Tịnh Tâm", "water", 2.7),
             at("hue", "w5", "Hồ Mung", "water", 2.5), at("hue", "w6", "Phá Tam Giang", "wetland", 14)]


async def test_no_beach_in_hue_says_so_and_suggests_five_waterside_places_nearest_first():
    geo = MapGeo({"water": HUE_WATER, "attraction": [at("hue", "c", "Hoàng Thành Huế", "castle", 0.8)]})
    result = await provider(geo).search_places(query(keyword="biển", limit=8, radius_m=5000))
    assert result.places == []  # nothing is passed off as a beach
    assert any(w.startswith("Không có dữ liệu cho “biển” tại Huế (đã tìm cả “bãi biển”, “beach”") for w in result.warnings)
    names = [p.name for p in result.alternatives]
    assert len(names) >= 5 and names[:5] == ["Sông An Cựu", "Sông Như Ý", "Bến Xưa Vĩ Dạ", "Hồ Mung", "Hồ Tịnh Tâm"]
    assert all(p.rank_note.startswith("cảnh sông nước gần nhất thay cho “biển”, cách trung tâm ")
               for p in result.alternatives if p.types != ["castle"])


async def test_alternatives_are_padded_with_sights_when_there_is_little_water():
    geo = MapGeo({"water": HUE_WATER[:2], "attraction": [at("hue", f"s{i}", f"Di tích {i}", "monument", i) for i in range(1, 5)]})
    result = await provider(geo).search_places(query(keyword="biển"))
    assert len(result.alternatives) >= 5
    assert [p.rank_note.split(" thay cho ")[0] for p in result.alternatives[:3]] == [
        "cảnh sông nước gần nhất", "cảnh sông nước gần nhất", "điểm tham quan gần trung tâm"]


# --- the planner: nearby-only results do not meet a wish; alternatives reach the note --------------------------------

async def test_hue_beach_stays_unmet_and_the_note_names_five_alternatives_with_distance():
    from test_place_names import BeachPlan

    from app.agents.budget import BudgetAgent
    from app.agents.itinerary import PlannerAgent
    from app.agents.place import PlaceAgent
    from app.agents.planning import PlanningOrchestrator
    from app.agents.recommendation import RecommendationAgent
    from app.agents.weather import WeatherAgent
    from app.core.base import Registry
    from app.memory.preferences import MemoryAgent
    from app.tools.places.providers import DemoProvider

    pool = [at("hue", "thanh", "Hoàng Thành Huế", "castle", 0.8), at("hue", "r1", "Bún bò Huế Kim Đồng", "restaurant", 1),
            at("hue", "r2", "Cơm Hến Hoa Đông", "restaurant", 1.2)]
    far_beach = at("hue", "thuan-an", "Bãi biển Thuận An", "beach", 13).model_copy(
        update={"nearby": True, "distance_m": 13_000})

    class Provider(DemoProvider):
        async def search(self, trip):
            return PlaceResult(places=pool)

        async def search_places(self, query):  # a beach only after widening, and the waterside suggestions
            alternatives = [p.model_copy(update={"rank_note": f"cảnh sông nước gần nhất thay cho “biển”, cách trung "
                                                              f"tâm {i},0 km"}) for i, p in enumerate(HUE_WATER, 1)]
            return PlaceResult(places=[far_beach], alternatives=alternatives)

    registry = Registry()
    llm = ScriptedLLM([days([("thanh", 540, 660), ("r1", 720, 780)], [("r2", 720, 780)])] * 3)
    for agent in [MemoryAgent(), PlaceAgent(Provider()), WeatherAgent(Provider()), RecommendationAgent(),
                  PlannerAgent(llm), BudgetAgent()]:
        registry.register(agent)
    start = date.today() + timedelta(days=2)
    trip_ = TripRequest(destination="Huế", start_date=start, end_date=start + timedelta(days=1), travelers=2,
                        budget_vnd=5_000_000, interests=["Biển & thiên nhiên"])
    result = await PlanningOrchestrator(registry, Provider(), BeachPlan()).plan(trip_)

    assert "thuan-an" not in {p.id for p in result.places}  # 13 km off: suggested, not scheduled
    assert any(c.id == "wish:bien" and not c.passed for c in result.self_check.rounds[-1].checks)
    note = next(w for w in result.warnings if "gợi ý thay thế" in w)
    picks = note.split("gợi ý thay thế: ")[1].rstrip(".").split("; ")
    assert picks[:2] == ["Bãi biển Thuận An (lân cận, cách trung tâm 13,0 km)",
                         "Sông An Cựu (cảnh sông nước gần nhất, cách trung tâm 1,0 km)"] and len(picks) == 5


# --- cache, slow sources --------------------------------------------------------------------------------------------

class Store:
    def __init__(self):
        self.rows = {}

    def cached_places(self, key, max_age_s):
        return self.rows.get(key)

    def cache_places(self, key, data):
        self.rows[key] = data


async def test_a_repeated_search_is_served_from_the_cache_spelling_aside():
    geo = MapGeo({"attraction": [at("hue", "c", "Hoàng Thành Huế", "castle", 0.8)]})
    cached = CachingProvider(provider(geo), Store(), "open_data")
    first = await cached.search_places(query("Huế"))
    calls = len(geo.calls)
    again = await cached.search_places(query(" huế "))
    assert again == first and len(geo.calls) == calls


async def test_a_slow_synonym_source_gives_partial_results_with_a_note_and_is_not_cached(monkeypatch):
    monkeypatch.setattr(odp, "SOURCE_TIMEOUT_S", 0.05)
    geo = MapGeo({"restaurant": [at("hue", "r1", "Nhà hàng Sông Hương", "restaurant", 1),
                                 at("hue", "r2", "Hải sản Bé", "restaurant", 1)]}, slow={("restaurant", "seafood")})
    store = Store()
    result = await CachingProvider(provider(geo), store, "open_data").search_places(
        query(keyword="hải sản", category="restaurant"))
    assert [p.name for p in result.places] == ["Hải sản Bé"]
    assert odp.PARTIAL_NOTE in result.warnings and not store.rows


async def test_a_slow_group_does_not_hold_up_the_pool(monkeypatch):
    monkeypatch.setattr(odp, "SOURCE_TIMEOUT_S", 0.05)
    geo = MapGeo(city_data("hue", 16, 0, 12, 5, 0), slow={("restaurant", "")})
    result = await provider(geo).search(trip())
    assert len(result.places) >= 15 and not any(map(food, result.places))
    assert "Một nhóm địa điểm không tải được; danh sách có thể thiếu." in result.warnings


# --- unaccented spelling, several destinations -------------------------------------------------------------------------

async def test_unaccented_destination_gives_the_same_places():
    geo = MapGeo(city_data("da nang", 16, 0, 12, 5, 0))
    accented, flat = await provider(geo).search(trip("Đà Nẵng")), await provider(geo).search(trip("Da Nang"))
    assert [p.id for p in accented.places] == [p.id for p in flat.places]


def test_destination_parts():
    assert destination_parts("Huế và Đà Nẵng") == ["Huế", "Đà Nẵng"]
    assert destination_parts("Huế, Hội An - Đà Nẵng") == ["Huế", "Hội An", "Đà Nẵng"]
    assert destination_parts("Đà Nẵng") == [] and destination_parts("Bà Rịa-Vũng Tàu") == []


async def test_two_destinations_are_recognised_and_two_trips_suggested():
    with pytest.raises(SeveralDestinations) as raised:
        await provider(MapGeo({})).search(trip("Huế và Đà Nẵng"))
    assert raised.value.parts == ["Huế", "Đà Nẵng"]
    assert "Không tìm thấy" not in str(raised.value) and "Hãy tạo 2 chuyến riêng" in str(raised.value)
    with pytest.raises(UserError) as unknown:  # one part is not a place: the usual "not found"
        await provider(MapGeo({})).search(trip("Huế và Xyzabc"))
    assert not isinstance(unknown.value, SeveralDestinations) and "Không tìm thấy" in str(unknown.value)
