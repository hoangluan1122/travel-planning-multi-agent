"""Round 8: a saved trip as a PDF (GET /api/v1/me/trips/{id}/export.pdf).

Who may export follows the trip:read policy (owner, editor, viewer); everyone else gets the same answer as for
viewing the trip. Throwaway SQLite, demo places: no network, no real database.
"""

import io
import re
import unicodedata
from contextlib import closing
from datetime import date, timedelta

from pypdf import PdfReader
from test_accounts import env, make_trip, signup, trip_payload  # noqa: F401  (env is a fixture)

from app.trust.trip_pdf import pdf_filename, trip_pdf


def url(trip):
    return f"/api/v1/me/trips/{trip['id']}/export.pdf"


def text_of(content):
    reader = PdfReader(io.BytesIO(content))
    return "\n".join(page.extract_text() for page in reader.pages), len(reader.pages)


def nfc(text):
    return unicodedata.normalize("NFC", text)


def test_the_owner_downloads_a_readable_pdf(env):  # noqa: F811
    client, store = env
    owner, owner_user = signup(client)
    trip = make_trip(client, owner)
    res = client.get(url(trip), headers=owner)
    assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF")
    disposition = res.headers["content-disposition"]
    assert disposition.startswith("attachment;") and ".pdf" in disposition
    text, _ = text_of(res.content)
    text = nfc(text)
    result = trip["result"]
    assert "Huế · 2 ngày" in text and "Điểm đến: Huế" in text and "2 người" in text and "5.000.000 ₫" in text
    for i, day in enumerate(result["draft"]["days"], 1):
        assert f"Ngày {i}" in text and date.fromisoformat(day["date"]).strftime("%d/%m/%Y") in text
    names = {p["id"]: p["name"] for p in result["places"]}
    first = result["draft"]["days"][0]["activities"][0]
    assert nfc(names[first["place_id"]]) in text
    assert f"{first['start_minute'] // 60:02d}:{first['start_minute'] % 60:02d}" in text
    assert "Chi phí ước tính" in text and "OpenStreetMap" in text and "Open-Meteo" in text
    assert "ước tính tham khảo" in text and f"Xuất ngày {date.today():%d/%m/%Y}" in text
    # The export is written to the audit log, like other account actions.
    with closing(store.connect()) as db:
        rows = db.execute("SELECT actor_id, action, target FROM audit WHERE action = 'export_pdf'").fetchall()
    assert [(r["actor_id"], r["target"]) for r in rows] == [(owner_user["id"], trip["id"])]


def test_vietnamese_names_keep_every_accent():
    text, _ = text_of(trip_pdf(sample_trip(["Đại Nội Huế", "Chùa Thiên Mụ", "Bún bò Huế O Phượng", "Lăng Tự Đức"])))
    text = nfc(text)
    for name in ["Đại Nội Huế", "Chùa Thiên Mụ", "Bún bò Huế O Phượng", "Lăng Tự Đức", "Ăn trưa", "Tham quan"]:
        assert name in text, name


def test_editor_and_viewer_may_export_a_shared_trip(env):  # noqa: F811
    client, _ = env
    owner, _ = signup(client)
    editor, _ = signup(client, "b@example.com", "B")
    viewer, _ = signup(client, "c@example.com", "C")
    trip = make_trip(client, owner)
    shares = f"/api/v1/me/trips/{trip['id']}/shares"
    client.post(shares, json={"email": "b@example.com", "role": "editor"}, headers=owner)
    client.post(shares, json={"email": "c@example.com", "role": "viewer"}, headers=owner)
    for who in (editor, viewer):
        res = client.get(url(trip), headers=who)
        assert res.status_code == 200 and res.content.startswith(b"%PDF")


def test_guests_strangers_and_other_trip_ids_get_no_pdf(env):  # noqa: F811
    client, _ = env
    owner, _ = signup(client)
    stranger, _ = signup(client, "s@example.com", "S")
    trip = make_trip(client, owner)
    client.cookies.clear()  # signing up left a session cookie: a guest has none
    guest = client.get(url(trip))
    assert guest.status_code == 401 and "đăng nhập" in guest.json()["detail"]
    blocked = client.get(url(trip), headers=stranger)
    viewing = client.get(f"/api/v1/me/trips/{trip['id']}", headers=stranger)
    missing = client.get("/api/v1/me/trips/00000000-0000-0000-0000-000000000000/export.pdf", headers=stranger)
    # Same answer as viewing the trip, and as a trip that does not exist: nothing tells it exists.
    assert blocked.status_code == viewing.status_code == missing.status_code == 404
    assert blocked.json() == viewing.json() == missing.json()
    assert b"%PDF" not in blocked.content and blocked.headers["content-type"].startswith("application/json")
    # The stranger's own trip id does not unlock the owner's.
    own = make_trip(client, stranger)
    assert client.get(url(own), headers=stranger).status_code == 200
    assert client.get(url(trip), headers=stranger).status_code == 404


def test_a_locked_account_cannot_export(env):  # noqa: F811
    client, _ = env
    admin, _ = signup(client, "admin@example.com", "Admin")
    member, member_user = signup(client, "m@example.com", "M")
    trip = make_trip(client, member)
    client.patch(f"/api/v1/admin/users/{member_user['id']}", json={"status": "locked"}, headers=admin)
    res = client.get(url(trip), headers=member)
    assert res.status_code in (401, 403, 404) and b"%PDF" not in res.content


def test_a_trip_without_a_schedule_gets_a_vietnamese_message(env):  # noqa: F811
    client, store = env
    owner, owner_user = signup(client)
    trip = make_trip(client, owner)
    empty = store.save_trip(owner_user["id"], trip["request"], {**trip["result"], "draft": {"days": []}}, "Nháp")
    res = client.get(url(empty), headers=owner)
    assert res.status_code == 409 and "chưa có lịch trình" in res.json()["detail"]


def test_a_long_trip_breaks_pages_cleanly(env):  # noqa: F811
    client, _ = env
    owner, _ = signup(client)
    request = trip_payload() | {"end_date": (date.fromisoformat(trip_payload()["start_date"])
                                             + timedelta(days=13)).isoformat()}
    plan = client.post("/api/v1/plans/preview", json=request, headers=owner).json()
    trip = client.post("/api/v1/me/trips", json={"request": request, "result": plan}, headers=owner).json()
    res = client.get(url(trip), headers=owner)
    assert res.status_code == 200
    text, pages = text_of(res.content)
    assert pages > 1 and all(f"Ngày {i}" in text for i in range(1, 15))
    # A day's heading is never the last thing on a page: its first activity follows it on the same page.
    reader = PdfReader(io.BytesIO(res.content))
    for page in reader.pages:
        lines = [line for line in page.extract_text().splitlines() if line.strip()]
        body = [line for line in lines if not re.match(r"^(TravelMate|Trang \d+)", line)]
        assert not re.match(r"^Ngày \d+ ·", body[-1]), body[-1]


def test_file_names_are_safe_on_every_system():
    name = pdf_filename({"title": 'Huế: "mùa mưa" / 3 ngày?', "request": {"destination": "Huế",
                                                                         "start_date": "2027-01-05"}})
    assert name.endswith("-2027-01-05.pdf") and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
    assert pdf_filename({"title": "   ", "request": {"destination": "", "start_date": "2027-01-05"}}) \
        == "lich-trinh-2027-01-05.pdf"


def sample_trip(names):
    start = date.today() + timedelta(days=3)
    places = [{"id": f"p{i}", "name": n, "address": "Huế", "latitude": 16.46 + i / 100, "longitude": 107.59,
               "source": "osm", "types": ["restaurant"] if "Bún" in n else ["museum"]} for i, n in enumerate(names)]
    acts = [{"place_id": "p0", "start_minute": 540, "end_minute": 630},
            {"place_id": "p2", "start_minute": 720, "end_minute": 780},
            {"place_id": "p1", "start_minute": 840, "end_minute": 930},
            {"place_id": "p3", "start_minute": 960, "end_minute": 1050}]
    return {"title": "Huế 1 ngày", "request": {"destination": "Huế", "start_date": start.isoformat(),
                                               "end_date": start.isoformat(), "travelers": 2,
                                               "budget_vnd": "3000000"},
            "result": {"draft": {"days": [{"date": start.isoformat(), "activities": acts}]}, "places": places,
                       "weather": {"warnings": []}, "budget": {"known_subtotal": "0", "unknown_items": [],
                                                                "status": "incomplete"}, "warnings": []}}


def test_the_sources_note_never_sits_alone_on_a_last_page():
    # Round 9: as the cost list grows, the closing note (sources + export date) reaches the page end. It stays
    # whole, under the content; it never starts a nearly empty page of its own.
    for count in range(15, 35):
        trip = sample_trip(["Đại Nội", "Chùa Thiên Mụ", "Bún bò Huế", "Lăng Tự Đức"])
        trip["result"]["budget"]["unknown_items"] = [f"Chi phí tại địa điểm số {i} (2027-01-01)" for i in range(count)]
        pages = PdfReader(io.BytesIO(trip_pdf(trip))).pages
        last = nfc(pages[-1].extract_text())
        assert "Nguồn" in last and "Xuất ngày" in last, count
        assert len(pages) == 1 or "Chi phí tại" in last, (count, last[:80])


def test_old_saved_trips_print_known_names_with_accents():
    text, _ = text_of(trip_pdf(sample_trip(["Lang Khai Dinh", "Chùa Thiên Mụ", "Bún bò Huế", "Tomb of Tu Duc"])))
    assert "Lăng Khải Định" in nfc(text) and "Tomb of Tự Đức" in nfc(text)
