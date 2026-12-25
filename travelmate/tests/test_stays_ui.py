"""Round 9: the 'Nơi ở gợi ý' cards on the plan page, rendered by the real page script (window.tm.stays).

Only facts the data holds are shown: a type label from OSM tourism=*, distances from real coordinates, stars and
amenities only when tagged, and a reference price range that always says it is not this place's price.
Uses the same local demo server and browser as test_ui_e2e (skipped without a Chromium-family browser).
"""

from urllib.parse import parse_qs, urlparse

import pytest
from test_ui_e2e import browser, server  # noqa: F401  (fixtures)

REQUEST = {"destination": "Huế", "start_date": "2027-01-01", "end_date": "2027-01-03", "travelers": 2,
           "travel_style": "mid", "budget_vnd": "6000000"}
SIGHT = {"id": "s1", "name": "Lăng Khải Định", "latitude": 16.40, "longitude": 107.59, "types": ["tomb"]}
BREAKFAST = {"id": "f1", "name": "Bún bò Huế", "latitude": 16.46, "longitude": 107.59, "types": ["restaurant"]}
RESULT = {
    "budget": {"travel_style": "mid", "lines": [
        {"category": "lodging", "kind": "reference", "low_vnd": "1000000", "high_vnd": "1600000"}]},
    "places": [SIGHT, BREAKFAST],
    "draft": {"days": [{"date": "2027-01-01", "activities": [{"place_id": "f1"}, {"place_id": "s1"}]}]},
}


def stay(name, **extra):
    return {"id": name, "name": name, "address": "Lê Lợi, Thuận Hóa, Huế", "latitude": 16.46, "longitude": 107.59,
            "types": ["hotel"], **extra}


@pytest.fixture(scope="module")
def render(server, browser):  # noqa: F811
    page = browser.new_page()
    page.goto(server)
    page.wait_for_function("typeof window.tm?.stays === 'function'")

    def cards(items, request=REQUEST, result=RESULT):
        return page.evaluate(
            """([items, request, result]) => {
                const box = document.createElement('div');
                box.innerHTML = window.tm.stays(items, request, result);
                const text = el => el ? el.textContent.replace(/\\s+/g, ' ').trim() : null;
                return {
                    text: text(box),
                    order: text(box.querySelector('.tm-stays-order')),
                    empty: text(box.querySelector('.tm-stays-empty')),
                    emptyLink: box.querySelector('.tm-stays-empty a')?.href,
                    cards: [...box.querySelectorAll('.tm-stay')].map(c => ({
                        name: text(c.querySelector('h3')), kind: text(c.querySelector('.tm-stay-kind')),
                        stars: text(c.querySelector('.tm-stay-stars')), rating: text(c.querySelector('.api-rating')),
                        why: text(c.querySelector('.tm-stay-why')), price: text(c.querySelector('.tm-stay-price')),
                        facts: [...c.querySelectorAll('.tm-stay-facts li')].map(text), text: text(c),
                        buttons: [...c.querySelectorAll('.tm-stay-actions a')].map(a => [text(a), a.href]),
                    })),
                };
            }""",
            [items, request, result],
        )

    yield cards
    page.close()


def test_each_osm_type_gets_its_vietnamese_label_and_unknown_types_none(render):
    labels = {"hotel": "Khách sạn", "guest_house": "Nhà khách", "hostel": "Hostel", "motel": "Nhà nghỉ (motel)",
              "resort": "Resort", "apartment": "Căn hộ", "camp_site": "Khu cắm trại", "yes": None, "chalet": None}
    shown = render([stay(t, types=[t]) for t in labels])["cards"]
    assert {c["name"]: c["kind"] for c in shown} == labels


def test_distance_is_shown_in_metres_or_km_and_left_out_without_data(render):
    shown = {c["name"]: c["facts"] for c in render([stay("A", distance_m=780), stay("B", distance_m=1234),
                                                    stay("C", distance_m=15400), stay("D")])["cards"]}
    assert "Cách trung tâm khoảng 800 m" in shown["A"]
    assert "Cách trung tâm khoảng 1,2 km" in shown["B"]
    assert "Cách trung tâm khoảng 15 km" in shown["C"]
    assert not any(f.startswith("Cách trung tâm") for f in shown["D"])
    # The first sight of day 1 (not the breakfast stop), from real coordinates: about 6.7 km south.
    assert any(f.startswith("Cách Lăng Khải Định khoảng 6,7 km") for f in shown["D"])
    no_coords = render([stay("E", latitude=None, longitude=None)])["cards"][0]
    assert not any("Lăng Khải Định" in f for f in no_coords["facts"])


def test_no_dead_end_price_line_and_estimates_say_they_are_not_this_places_price(render):
    out = render([stay("Ước tính"), stay("Có mức giá", price_level="moderate")])
    assert "Chưa có giá tham khảo" not in out["text"]
    estimate, real = out["cards"]
    # Reference lodging line: 1 room × 2 nights → 500.000–800.000 ₫ per room per night.
    assert "500.000 ₫ – 800.000 ₫/phòng/đêm" in estimate["price"]
    assert "mức vừa phải" in estimate["price"]
    assert "ước tính tham khảo, chưa phải giá thật" in estimate["price"]
    assert "₫₫ · vừa phải" in real["price"] and "ước tính" not in real["price"]
    # No reference figure (no city table, or a day trip): no price line at all, never a made-up number.
    bare = render([stay("Không giá")], result={**RESULT, "budget": {"lines": []}})["cards"][0]
    assert bare["price"] is None


def test_rating_stars_and_amenities_only_when_the_data_has_them(render):
    plain, tagged = render([stay("Trống"), stay("Đủ", rating=4.4, rating_count=120, stars=3, wifi=True,
                                                 wheelchair="limited", area="Thuận Hóa")])["cards"]
    for absent in ("★", "sao", "wifi", "xe lăn", "Khu vực", "đánh giá"):
        assert absent not in plain["text"], absent
    assert tagged["stars"] == "★★★ 3 sao" and "4.4" in tagged["rating"] and "120 đánh giá" in tagged["rating"]
    assert {"Có wifi", "Lối đi cho xe lăn hạn chế", "Khu vực: Thuận Hóa"} <= set(tagged["facts"])


def test_sorted_by_distance_with_the_order_stated_and_far_stays_flagged(render):
    out = render([stay("Xa", distance_m=3000), stay("Ngoài vùng", distance_m=1200, nearby=True),
                  stay("Không rõ"), stay("Gần", distance_m=500)])
    assert [c["name"] for c in out["cards"]] == ["Gần", "Xa", "Không rõ", "Ngoài vùng"]
    assert out["order"] == "Sắp xếp theo khoảng cách tới trung tâm, gần nhất trước."
    cards = {c["name"]: c for c in out["cards"]}
    assert cards["Gần"]["why"] == "Gần trung tâm nhất trong danh sách"
    assert "Ở xa trung tâm hơn, ngoài khu vực tìm ban đầu" in cards["Ngoài vùng"]["facts"]
    assert "Ở xa trung tâm hơn" not in cards["Xa"]["text"]


def test_no_stays_shows_a_message_and_a_room_search_for_the_trip(render):
    out = render([])
    assert out["cards"] == [] and "Chưa tìm được nơi ở gợi ý cho điểm đến này" in out["empty"]
    query = parse_qs(urlparse(out["emptyLink"]).query)
    assert query["ss"] == ["Huế"] and query["checkin"] == ["2027-01-01"] and query["checkout"] == ["2027-01-03"]
    assert query["group_adults"] == ["2"]


def test_room_price_button_carries_the_place_dates_and_travellers(render):
    card = render([stay("Hotel Saigon Morin", website_url="https://morinhotel.com.vn")])["cards"][0]
    labels = [label for label, _ in card["buttons"]]
    assert labels == ["Xem giá phòng ↗", "Xem trên bản đồ ↗", "Website ↗"]
    query = parse_qs(urlparse(card["buttons"][0][1]).query)
    assert query["ss"] == ["Hotel Saigon Morin, Huế"]
    assert (query["checkin"], query["checkout"], query["group_adults"]) == (["2027-01-01"], ["2027-01-03"], ["2"])
    # A day trip still asks for a valid one-night stay.
    day_trip = render([stay("X")], request={**REQUEST, "end_date": "2027-01-01"})["cards"][0]
    assert parse_qs(urlparse(day_trip["buttons"][0][1]).query)["checkout"] == ["2027-01-02"]
