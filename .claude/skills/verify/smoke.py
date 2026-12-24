"""Drive TravelMate like a user, in demo mode, and save screenshots to look at.

Run from `travelmate/`:

    uv run --no-sync python ../.claude/skills/verify/smoke.py            # checks + screenshots, then stops
    uv run --no-sync python ../.claude/skills/verify/smoke.py --serve    # same, then keeps the server up

Safe next to a real `.env`: the server ignores it and every TRAVELMATE_*/API key variable, and uses
a temporary SQLite database. No real account, database, Gemini quota or map service is touched.
Exit code 0 = every check passed.
"""

import argparse
import os
import socket
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

APP = Path(__file__).resolve().parents[3] / "travelmate"
sys.path.insert(0, str(APP))
for name in list(os.environ):  # the shell must not leak a real configuration into the run
    if name.startswith(("TRAVELMATE_", "GOOGLE_", "GEMINI_")):
        del os.environ[name]

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from app.main import Settings, create_app  # noqa: E402
from app.memory.store import Store  # noqa: E402

TOKEN = "smoke-operator-token"
ADMIN = ("admin@travelmate.test", "smoke-admin-pass-1")
MEMBER = ("member@travelmate.test", "smoke-member-pass-1")
OTHER = ("other@travelmate.test", "smoke-other-pass-1")
PUBLIC_VIEWS = ["home", "explore", "pricing", "about"]
failures = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{'' if ok else f'  -> {detail}'}", flush=True)
    if not ok:
        failures.append(label)


def start_server(folder):
    store = Store(folder / "smoke.sqlite3", admin_email=ADMIN[0])
    app = create_app(Settings(_env_file=None, travelmate_api_token=TOKEN), store=store)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            sys.exit("FAIL  server did not start")
        time.sleep(0.05)
    return server, thread, f"http://127.0.0.1:{port}"


def launch(p):
    # An installed browser first, then Playwright's own (same order as tests/test_ui_e2e.py).
    for options in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(**options)
        except Exception:
            continue
    sys.exit("FAIL  no browser. Install one: uv run --no-sync playwright install chromium")


def trip():
    start = date.today() + timedelta(days=3)
    return {"destination": "Huế", "start_date": start.isoformat(), "end_date": (start + timedelta(1)).isoformat(),
            "travelers": 2, "budget_vnd": 5000000}


def signup(base, who, name):
    r = httpx.post(f"{base}/api/v1/auth/signup", json={"email": who[0], "password": who[1], "name": name})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def api_checks(base):
    """The access rules that must never regress, through real HTTP."""
    health = httpx.get(f"{base}/health").json()
    check("health: demo mode on SQLite", health["status"] == "ok" and health["mode"] == "demo"
          and health["database"] == "sqlite", health)
    r = httpx.post(f"{base}/api/v1/plans/jobs", json=trip())
    check("guest cannot spend AI (401)", r.status_code == 401, r.status_code)
    other = signup(base, OTHER, "Người lạ")
    r = httpx.get(f"{base}/api/v1/admin/stats", headers=other)
    check("member cannot open admin (403)", r.status_code == 403, r.status_code)
    past = {**trip(), "start_date": "2020-01-01", "end_date": "2020-01-02"}
    r = httpx.post(f"{base}/api/v1/plans/jobs", json=past, headers=other)
    check("trip in the past is refused (422)", r.status_code == 422, r.status_code)
    return other


def ui_checks(base, browser, out, other):
    errors, server_errors = [], []

    def watch(page):
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: server_errors.append(f"{r.status} {r.url}")
                if r.url.startswith(base) and r.status >= 500 else None)
        return page

    context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    page = watch(context.new_page())

    def shot(name):
        page.wait_for_load_state("load")
        page.wait_for_timeout(250)
        for size, width in (("desktop", 1280), ("mobile", 390)):
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(150)
            page.screenshot(path=out / f"{name}-{size}.png", full_page=True)
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            if overflow > 0:
                check(f"{name} fits {width}px", False, f"{overflow}px too wide")
        page.set_viewport_size({"width": 1280, "height": 900})

    for view in PUBLIC_VIEWS:
        page.goto(f"{base}/?view={view}")
        shot(view)

    page.goto(f"{base}/?view=signup")
    page.fill("#tm-auth input[name=name]", "Thành viên")
    page.fill("#tm-auth input[name=email]", MEMBER[0])
    page.fill("#tm-auth input[name=password]", MEMBER[1])
    page.click("#tm-auth button")
    page.wait_for_url("**view=saved**")
    cookie = next((c for c in context.cookies() if c["name"] == "tm_session"), {})
    check("sign up in the browser; session cookie is HttpOnly and Strict",
          cookie.get("httpOnly") and cookie.get("sameSite") == "Strict", cookie.keys())
    status = page.evaluate("fetch('/api/v1/me', {method: 'PATCH', headers: {'Content-Type': 'application/json'},"
                           " body: '{\"name\": \"x\"}'}).then(r => r.status)")
    check("cookie write without X-Requested-With is refused (CSRF, 401)", status == 401, status)

    wanted = trip()
    page.goto(f"{base}/?view=create")
    for field, value in (("destination", wanted["destination"]), ("start", wanted["start_date"]),
                         ("end", wanted["end_date"]), ("people", "2"), ("budget", "5000000")):
        page.fill(f"[data-form=create] [name={field}]", value)
    shot("create")
    page.locator("[data-form=create]").evaluate("f => f.requestSubmit()")
    page.wait_for_url("**view=plan**")
    page.wait_for_selector("#tm-plan-account .tm-badge")
    check("trip is planned and saved to the account",
          "Đã lưu vào tài khoản" in page.inner_text("#tm-plan-account"), page.inner_text("#tm-plan-account"))
    shot("plan")

    plan = page.evaluate("JSON.parse(sessionStorage.getItem('tm-plans'))[0]")
    days = plan["result"]["draft"]["days"]
    check("plan has 2 days, each with activities", len(days) == 2 and all(d["activities"] for d in days), days)
    r = httpx.get(f"{base}/api/v1/me/trips/{plan['trip_id']}", headers=other)
    check("someone else's trip looks missing (404)", r.status_code == 404, r.status_code)
    for view in ("day", "edit"):
        ident = plan["result"]["request_id"] if view == "day" else plan["trip_id"]
        page.goto(f"{base}/?view={view}&id={ident}&day=0")
        page.wait_for_selector(".tm-day-head" if view == "day" else "#tm-save-edit")
        shot(view)

    page.goto(f"{base}/?view=chat")
    page.fill("#tm-chat-form input", "tìm quán ăn ở Huế và thời tiết thế nào")
    page.locator("#tm-chat-form").evaluate("f => f.requestSubmit()")
    page.wait_for_function("document.querySelectorAll('#tm-chat-log .chat-msg.bot').length >= 2")
    badges = " ".join(page.locator("#tm-chat-log .chat-agent").all_inner_texts()).upper()
    check("chat: one question reaches two specialists", "ĐỊA ĐIỂM" in badges and "THỜI TIẾT" in badges, badges)
    shot("chat")

    check("no JavaScript errors", not errors, errors)
    check("no 5xx responses", not server_errors, server_errors)
    context.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serve", action="store_true", help="keep the server running afterwards (Ctrl+C stops it)")
    parser.add_argument("--out", type=Path, help="screenshot folder (default: a new temporary folder)")
    args = parser.parse_args()
    out = (args.out or Path(tempfile.mkdtemp(prefix="travelmate-shots-"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="travelmate-smoke-", ignore_cleanup_errors=True) as folder:
        server, thread, base = start_server(Path(folder))
        try:
            other = api_checks(base)
            with sync_playwright() as p:
                browser = launch(p)
                try:
                    ui_checks(base, browser, out, other)
                except Exception as exc:  # a step that never appeared: report it, keep the shots taken
                    check("browser flow completed", False, f"{type(exc).__name__}: {str(exc)[:600]}")
                finally:
                    browser.close()
            print(f"\nScreenshots: {out}\n{'FAILED: ' + ', '.join(failures) if failures else 'All checks passed.'}",
                  flush=True)
            if args.serve:
                signup(base, ADMIN, "Quản trị")
                print(f"\nServer: {base}/\nAdmin:  {ADMIN[0]} / {ADMIN[1]}\nMember: {MEMBER[0]} / {MEMBER[1]}\n"
                      f"Operator token: {TOKEN}\nCtrl+C to stop.", flush=True)
                while thread.is_alive():
                    time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
