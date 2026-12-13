"""What people see when a form is wrong or they are not signed in: Vietnamese, with field names
they understand, never "budget_vnd: Input should be greater than 0" or "Invalid API token"."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import Settings, create_app


def client(**settings):
    return TestClient(create_app(Settings(_env_file=None, **settings)))


def trip(**changes):
    start = date.today() + timedelta(days=10)
    data = {"destination": "Huế", "start_date": start.isoformat(), "end_date": (start + timedelta(days=1)).isoformat(),
            "travelers": 2, "budget_vnd": 3000000}
    return {**data, **changes}


def messages(response):
    assert response.status_code == 422
    return [e["msg"] for e in response.json()["detail"]]


def test_trip_form_errors_are_vietnamese_and_keep_the_field():
    api = client()
    response = api.post("/api/v1/plans/preview", json=trip(budget_vnd=0))
    assert messages(response) == ["Ngân sách phải lớn hơn 0."]
    assert response.json()["detail"][0]["loc"][-1] == "budget_vnd"  # API clients still see which field
    start = date.today() + timedelta(days=10)
    backwards = trip(end_date=(start - timedelta(days=1)).isoformat())
    assert messages(api.post("/api/v1/plans/preview", json=backwards)) == [
        "Chuyến đi phải dài từ 1 đến 14 ngày, và ngày về không được trước ngày đi."]
    past = trip(start_date="2020-01-01", end_date="2020-01-02")
    assert messages(api.post("/api/v1/plans/preview", json=past)) == ["Ngày đi không được ở trong quá khứ."]
    assert messages(api.post("/api/v1/plans/preview", json=trip(start_date="hôm qua"))) == [
        "Ngày đi không phải ngày hợp lệ."]
    missing = {k: v for k, v in trip().items() if k != "destination"}
    assert messages(api.post("/api/v1/plans/preview", json=missing)) == ["Thiếu điểm đến."]


def test_short_password_says_how_long_it_must_be():
    api = client()
    response = api.post("/api/v1/auth/signup", json={"email": "an@example.com", "password": "123", "name": "An"},
                        headers={"X-Requested-With": "travelmate"})
    assert messages(response) == ["Mật khẩu cần ít nhất 8 ký tự."]


def test_messages_never_leak_english_or_raw_field_names():
    from app.api.errors import vietnamese

    for error in [
        {"type": "string_too_long", "loc": ("body", "notes"), "ctx": {"max_length": 500}},
        {"type": "literal_error", "loc": ("body", "travel_style"), "ctx": {}},
        {"type": "int_parsing", "loc": ("body", "travelers")},
        {"type": "value_error", "loc": ("body",), "msg": "Value error, Something new in English"},
        {"type": "something_new", "loc": ("body", "budget_vnd")},
    ]:
        text = vietnamese(error)
        assert not text.isascii() and "_" not in text, text


def test_a_guest_is_told_to_sign_in_in_vietnamese():
    api = client(travelmate_api_token="operator-token-" + "x" * 20)
    response = api.post("/api/v1/plans/preview", json=trip())
    assert response.status_code == 401 and response.json()["detail"] == "Bạn cần đăng nhập để dùng chức năng này."
