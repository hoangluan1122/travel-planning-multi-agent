"""Bộ test FE TravelMate bằng Selenium, theo mã TC-FE-01..73 (TEST-FE-MANUAL-TRAVELMATE-21-12-2026.md).

Kết quả ghi ra CSV (mở bằng Excel được) và ảnh chụp các ca FAIL vào thư mục selenium-ket-qua/.

Mặc định script KHÔNG tạo chuyến đi thật (tốn hạn mức AI) và KHÔNG tạo tài khoản mới. Bật bằng cờ:
  --create     tạo 4 chuyến thật: Huế 3 ngày 1,5tr chọn biển; Đà Nẵng 3 ngày chọn biển; Đà Lạt 7 ngày; XYZABC123
  --register   đăng ký 1 tài khoản mới (TC-FE-09, 62)

Tài khoản lấy từ biến môi trường (mật khẩu không có thì script hỏi, gõ không hiện ra màn hình):
  TM_EMAIL, TM_PASSWORD        tài khoản chính (A)
  TM_EMAIL_B, TM_PASSWORD_B    tài khoản thứ hai (B) cho ca chia sẻ 49-52

Ví dụ:
  python selenium_fe_travelmate.py                         # chỉ các ca không cần đăng nhập
  python selenium_fe_travelmate.py --create --headless     # thêm các ca tạo chuyến (cần TM_EMAIL)
  python selenium_fe_travelmate.py --only TC-FE-21,TC-FE-22
  python selenium_fe_travelmate.py --fill TEST-FE-MANUAL-TRAVELMATE-21-12-2026.csv   # điền thẳng vào bộ test
"""

import argparse
import csv
import getpass
import json
import os
import re
import secrets
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import NoAlertPresentException, TimeoutException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait

PASS, FAIL, SKIP, MANUAL = "Pass", "Fail", "Bỏ qua", "Cần test tay"
OUT = Path("selenium-ket-qua")
CASES = []


def case(code, goal, needs=()):
    def wrap(fn):
        CASES.append((code, goal, needs, fn))
        return fn
    return wrap


class Check(Exception):
    """Raised by expect(); the message is the actual result."""


def expect(ok, actual):
    if not ok:
        raise Check(actual)
    return actual


# ---------------------------------------------------------------- browser helpers

class Browser:
    def __init__(self, base, headless):
        options = webdriver.ChromeOptions()
        if headless:
            options.add_argument("--headless=new")
        options.add_argument("--window-size=1366,900")
        options.add_argument("--lang=vi")
        options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
        self.d = webdriver.Chrome(options=options)
        self.base = base

    def go(self, query="", path="/"):
        self.d.get(f"{self.base}{path}" + (f"?{query}" if query else ""))
        self.ready()

    def ready(self, extra=0.8):
        WebDriverWait(self.d, 30).until(lambda d: d.execute_script("return document.readyState") == "complete")
        time.sleep(extra)

    def js(self, script, *args):
        return self.d.execute_script(script, *args)

    def fetch_status(self, path):
        return self.d.execute_async_script(
            "const done = arguments[arguments.length-1];"
            "fetch(arguments[0], {credentials: 'include'}).then(r => done(r.status)).catch(() => done(0));", path)

    def until(self, fn, timeout=20, message="hết thời gian chờ"):
        try:
            return WebDriverWait(self.d, timeout, poll_frequency=0.3).until(lambda d: fn())
        except TimeoutException:
            raise Check(message)

    def view(self):
        return self.js("return new URLSearchParams(location.search).get('view') || 'home'")

    def form(self, selector):
        """The first visible element matching selector (pages keep hidden copies of some forms)."""
        return self.until(lambda: self.js("return [...document.querySelectorAll(arguments[0])]"
                                          ".find(e => e.offsetWidth || e.offsetHeight) || null", selector), 20,
                          f"không thấy {selector}")

    def set_value(self, el, value):
        """Set a field the way a user's change would (fires input + change)."""
        self.js("const e = arguments[0]; e.value = arguments[1];"
                "e.dispatchEvent(new Event('input', {bubbles: true}));"
                "e.dispatchEvent(new Event('change', {bubbles: true}));", el, value)

    def overflow(self):
        return self.js("return document.documentElement.scrollWidth - window.innerWidth")

    def emulate(self, width, height, scale=1, mobile=False):
        self.d.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                               {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": mobile})

    def reset_size(self):
        self.d.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

    def network(self, offline=False, latency=0, down=-1, up=-1):
        self.d.execute_cdp_cmd("Network.enable", {})
        self.d.execute_cdp_cmd("Network.emulateNetworkConditions", {
            "offline": offline, "latency": latency, "downloadThroughput": down, "uploadThroughput": up})

    def posts(self, needle):
        """POST requests to URLs containing needle since the last call (Chrome performance log)."""
        out = []
        for entry in self.d.get_log("performance"):
            msg = json.loads(entry["message"])["message"]
            if msg.get("method") == "Network.requestWillBeSent":
                req = msg["params"]["request"]
                if req["method"] == "POST" and needle in req["url"]:
                    out.append(req["url"])
        return out

    def visible_text(self, selector):
        return self.js("return [...document.querySelectorAll(arguments[0])].filter(e => e.offsetWidth || "
                       "e.offsetHeight).map(e => e.innerText.trim()).join(' | ')", selector)

    def quit(self):
        self.d.quit()


def today(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------- run context

class Run:
    def __init__(self, args):
        self.args = args
        self._guest = self._user = self._b = None
        self.email = os.environ.get("TM_EMAIL", "").strip()
        self.password = os.environ.get("TM_PASSWORD", "")
        if self.email and not self.password:
            self.password = getpass.getpass(f"Mật khẩu của {self.email} (không hiện khi gõ): ")
        self.email_b = os.environ.get("TM_EMAIL_B", "").strip()
        self.password_b = os.environ.get("TM_PASSWORD_B", "")
        if self.email_b and not self.password_b:
            self.password_b = getpass.getpass(f"Mật khẩu của {self.email_b} (không hiện khi gõ): ")
        self.plans = {}  # name -> {"record": ..., "seconds": ..., "posts": [...]}
        self.new_account = None

    def browser(self):
        return Browser(self.args.base, self.args.headless)

    @property
    def guest(self):
        if self._guest is None:
            self._guest = self.browser()
        return self._guest

    @property
    def user(self):
        if self._user is None:
            self._user = self.browser()
            self._user.go()
        if self._user.fetch_status("/api/v1/me") != 200:
            login(self._user, self.email, self.password)
        return self._user

    @property
    def b(self):
        if self._b is None:
            self._b = self.browser()
            login(self._b, self.email_b, self.password_b)
        return self._b

    def close(self):
        for br in (self._guest, self._user, self._b):
            if br:
                br.quit()


def login(br, email, password):
    br.go("view=login")
    form = br.form("form:has(input[type=password])")
    form.find_element(By.NAME, "email").send_keys(email)
    form.find_element(By.NAME, "password").send_keys(password)
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    br.until(lambda: br.fetch_status("/api/v1/me") == 200, 20, "đăng nhập không thành công")
    br.ready()


def form_message(br, form_selector):
    return br.js("const f = document.querySelector(arguments[0]); if (!f) return '';"
                 "return [...f.querySelectorAll('[role=status],[role=alert],.api-error,.error,output')]"
                 ".map(e => e.innerText.trim()).filter(Boolean).join(' | ')", form_selector)


# ---------------------------------------------------------------- 1. trang chủ / điều hướng (guest)

@case("TC-FE-01", "Trang chủ tải đầy đủ")
def tc01(run):
    br = run.guest
    br.go()
    br.js("window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(1.5)
    br.js("window.scrollTo(0, 0)")
    info = br.js("""
        const imgs = [...document.images].filter(i => i.offsetWidth && i.offsetHeight);
        return {h1: document.querySelector('h1')?.innerText.trim(), nav: document.querySelectorAll('header nav a, header a').length,
                cards: document.querySelectorAll('a[href*="view=create&destination"]').length,
                broken: imgs.filter(i => i.complete && i.naturalWidth === 0).map(i => i.src.split('/').pop()),
                text: document.body.innerText}""")
    accents = bool(re.search(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", info["text"]))
    actual = (f"h1='{info['h1']}', {info['nav']} link ở header, {info['cards']} thẻ điểm đến, "
              f"ảnh lỗi: {info['broken'] or 'không'}, chữ có dấu: {'có' if accents else 'không'}")
    return expect(info["h1"] and info["nav"] and info["cards"] and not info["broken"] and accents, actual)


@case("TC-FE-02", "Menu điều hướng tới các mục chính")
def tc02(run):
    br, rows = run.guest, []
    for label in ("Khám phá", "Tạo chuyến đi", "Chuyến đi của tôi", "Đăng nhập"):
        br.go()
        link = br.js("return [...document.querySelectorAll('header a')].find(a => a.innerText.trim() === arguments[0] "
                     "&& (a.offsetWidth || a.offsetHeight))", label)
        if not link:
            rows.append(f"{label}: không thấy link")
            continue
        href = link.get_attribute("href")
        link.click()
        br.ready()
        notfound = br.js("return !!document.querySelector('.tm-notfound')")
        current = br.js("return [...document.querySelectorAll('header [aria-current=page]')].map(a => a.innerText.trim())")
        ok = not notfound and href.split("view=")[-1] in br.d.current_url
        rows.append(f"{label}→{br.view()}{'' if ok else ' (LỖI)'}" + (f", nổi bật: {current}" if current else ", không có mục nổi bật"))
    return expect(all("LỖI" not in r and "không thấy" not in r for r in rows), "; ".join(rows))


@case("TC-FE-03", "Thẻ điểm đến bấm được (Đà Nẵng)")
def tc03(run):
    br = run.guest
    br.go()
    card = br.js("return [...document.querySelectorAll('a[href*=\"view=create&destination\"]')]"
                 ".find(a => a.innerText.includes('Đà Nẵng') && (a.offsetWidth || a.offsetHeight))")
    expect(card, "không thấy thẻ Đà Nẵng")
    br.js("arguments[0].scrollIntoView({block: 'center'})", card)
    time.sleep(0.5)
    br.js("arguments[0].click()", card)
    br.ready()
    box = br.form("[data-form=create] [name=destination]")
    actual = f"mở {br.view()}, ô điểm đến = '{box.get_attribute('value')}'"
    return expect(br.view() == "create" and box.get_attribute("value") == "Đà Nẵng", actual)


@case("TC-FE-04", "Logo quay về trang chủ")
def tc04(run):
    br = run.guest
    br.go("view=about")
    logo = br.js("return document.querySelector('header a[href=\"?view=home\"]')")
    expect(logo, "không thấy logo ở header")
    logo.click()
    br.ready()
    return expect(br.view() == "home", f"sau khi bấm logo: view={br.view()}")


@case("TC-FE-05", "Nút kêu gọi tạo kế hoạch ở hero")
def tc05(run):
    br = run.guest
    br.go()
    form = br.form("form.tm-quick")
    box = form.find_element(By.NAME, "destination")
    br.js("arguments[0].focus()", box)
    box.send_keys("Huế", Keys.ESCAPE)
    br.js("arguments[0].querySelector('button:not([type=button])').click()", form)
    br.ready()
    value = br.js("return document.querySelector('[data-form=create] [name=destination]')?.value")
    actual = f"sau khi bấm 'Lên lịch trình': view={br.view()}, ô điểm đến='{value}'"
    return expect(br.view() in ("create", "login") and (value == "Huế" or br.view() == "login"), actual)


@case("TC-FE-06", "Cuộn trang, hiệu ứng không che nội dung")
def tc06(run):
    br = run.guest
    br.go()
    covered = br.js("""
        const out = [], header = document.querySelector('header')?.getBoundingClientRect().bottom || 0;
        const step = innerHeight * 0.7, end = document.documentElement.scrollHeight;
        return (async () => {
          for (let y = 0; y < end; y += step) {
            scrollTo(0, y); await new Promise(r => setTimeout(r, 700));
            for (const el of document.querySelectorAll('main a.button, main button, main input, main h2, main h3')) {
              const r = el.getBoundingClientRect();
              if (!r.width || !r.height || r.top < header + 4 || r.bottom > innerHeight - 4) continue;
              const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
              if (hit && !el.contains(hit) && !hit.contains(el)) out.push((el.innerText || el.name || el.tagName).trim().slice(0, 30));
            }
          }
          return [...new Set(out)];
        })();""")
    return expect(not covered, f"phần tử bị che: {covered}" if covered else "không phần tử nào bị khối khác che")


@case("TC-FE-07", "Liên kết chân trang")
def tc07(run):
    br = run.guest
    br.go()
    links = br.js("return [...document.querySelectorAll('footer a')].map(a => [a.innerText.trim(), a.getAttribute('href')])")
    bad, external = [], []
    for text, href in links:
        if href and href.startswith("?view="):
            br.go(href[1:])
            if br.js("return !!document.querySelector('.tm-notfound')") or not br.js("return document.body.innerText.trim().length > 50"):
                bad.append(text)
        elif href and href.startswith("http"):
            external.append(text)
    actual = f"{len(links)} link; nội bộ lỗi: {bad or 'không'}; link ngoài (không mở): {', '.join(external) or 'không'}"
    return expect(links and not bad, actual)


@case("TC-FE-08", "Tải lại trang giữ nguyên bố cục")
def tc08(run):
    br = run.guest
    br.go()
    for _ in range(2):
        br.d.refresh()
        br.ready(1.5)
    h1, over = br.js("return document.querySelector('h1')?.innerText.trim()"), br.overflow()
    return expect(h1 and over <= 0, f"sau 2 lần F5: h1='{h1}', tràn ngang {over}px")


# ---------------------------------------------------------------- 2. đăng ký / đăng nhập

@case("TC-FE-09", "Đăng ký tài khoản mới", needs=("register",))
def tc09(run):
    br = run.browser()
    try:
        email = os.environ.get("TM_NEW_EMAIL") or f"selenium.{int(time.time())}@example.com"
        password = secrets.token_urlsafe(12)
        br.go("view=signup")
        form = br.form("form:has(input[name=name])")
        form.find_element(By.NAME, "name").send_keys("Selenium Test")
        form.find_element(By.NAME, "email").send_keys(email)
        form.find_element(By.NAME, "password").send_keys(password)
        form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
        br.until(lambda: br.fetch_status("/api/v1/me") == 200 or form_message(br, "form:has(input[name=name])"), 20)
        status = br.fetch_status("/api/v1/me")
        run.new_account = (email, password) if status == 200 else None
        return expect(status == 200, f"email {email}: /api/v1/me={status}, view={br.view()}, "
                                     f"thông báo: {form_message(br, 'form:has(input[name=name])') or 'không'}")
    finally:
        br.quit()


@case("TC-FE-10", "Đăng ký email đã tồn tại", needs=("login", "register"))
def tc10(run):
    br = run.browser()
    try:
        br.go("view=signup")
        form = br.form("form:has(input[name=name])")
        form.find_element(By.NAME, "name").send_keys("Selenium Trùng")
        form.find_element(By.NAME, "email").send_keys(run.email)
        form.find_element(By.NAME, "password").send_keys(secrets.token_urlsafe(12))
        form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
        msg = br.until(lambda: form_message(br, "form:has(input[name=name])"), 15, "không có thông báo nào")
        return expect(br.fetch_status("/api/v1/me") != 200, f"thông báo: {msg}")
    finally:
        br.quit()


@case("TC-FE-11", "Đăng ký email sai định dạng")
def tc11(run):
    br = run.guest
    br.go("view=signup")
    form = br.form("form:has(input[name=name])")
    form.find_element(By.NAME, "name").send_keys("Test")
    email = form.find_element(By.NAME, "email")
    email.send_keys("abc.com")
    form.find_element(By.NAME, "password").send_keys("matkhau123")
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    valid, message = br.js("return [arguments[0].validity.valid, arguments[0].validationMessage]", email)
    return expect(not valid and br.view() == "signup", f"ô email hợp lệ={valid}, báo: '{message}', vẫn ở {br.view()}")


@case("TC-FE-12", "Đăng ký mật khẩu quá ngắn")
def tc12(run):
    br = run.guest
    br.go("view=signup")
    form = br.form("form:has(input[name=name])")
    form.find_element(By.NAME, "name").send_keys("Test")
    form.find_element(By.NAME, "email").send_keys("test.ngan@example.com")
    pw = form.find_element(By.NAME, "password")
    pw.send_keys("123")
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    valid, message, minlen = br.js("return [arguments[0].validity.valid, arguments[0].validationMessage, arguments[0].minLength]", pw)
    return expect(not valid and br.view() == "signup", f"mật khẩu '123' hợp lệ={valid}, tối thiểu {minlen} ký tự, báo: '{message}'")


@case("TC-FE-13", "Đăng nhập đúng", needs=("login",))
def tc13(run):
    br = run.browser()
    try:
        login(br, run.email, run.password)
        header = br.visible_text("header")
        return expect(br.fetch_status("/api/v1/me") == 200, f"đăng nhập được, view={br.view()}, header: {header[:120]}")
    finally:
        br.quit()


@case("TC-FE-14", "Đăng nhập sai mật khẩu", needs=("login",))
def tc14(run):
    br = run.browser()
    try:
        br.go("view=login")
        form = br.form("form:has(input[type=password])")
        form.find_element(By.NAME, "email").send_keys(run.email)
        form.find_element(By.NAME, "password").send_keys("sai-mat-khau-" + secrets.token_hex(3))
        form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
        msg = br.until(lambda: form_message(br, "form:has(input[type=password])") or br.visible_text(".tm-toast,[role=alert]"),
                       15, "không có thông báo lỗi")
        leaks = any(w in msg.lower() for w in ("không tồn tại", "chưa đăng ký", "không có tài khoản"))
        return expect(br.view() == "login" and br.fetch_status("/api/v1/me") != 200 and not leaks,
                      f"báo: '{msg}', vẫn ở {br.view()}" + (" — lộ email có tồn tại hay không" if leaks else ""))
    finally:
        br.quit()


@case("TC-FE-15", "Đăng nhập để trống")
def tc15(run):
    br = run.guest
    br.go("view=login")
    form = br.form("form:has(input[type=password])")
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    missing = br.js("return [...arguments[0].querySelectorAll('input')].filter(i => i.validity.valueMissing).map(i => i.name)", form)
    return expect(set(missing) >= {"email", "password"} and br.view() == "login", f"ô bị báo thiếu: {missing}, vẫn ở {br.view()}")


@case("TC-FE-16", "Hiện/ẩn mật khẩu")
def tc16(run):
    br = run.guest
    br.go("view=login")
    form = br.form("form:has(input[type=password])")
    toggle = br.js("return [...arguments[0].querySelectorAll('button[type=button], [role=button]')].find(b => "
                   "/mật khẩu|password|hiện|ẩn/i.test((b.getAttribute('aria-label') || '') + b.innerText + (b.title || '')))", form)
    expect(toggle, "không có nút hiện/ẩn mật khẩu (con mắt) trong form đăng nhập")
    pw = form.find_element(By.NAME, "password")
    pw.send_keys("abc12345")
    toggle.click()
    shown = pw.get_attribute("type")
    toggle.click()
    hidden = pw.get_attribute("type")
    return expect(shown == "text" and hidden == "password", f"bấm lần 1: type={shown}, lần 2: type={hidden}")


@case("TC-FE-17", "Đăng xuất", needs=("login",))
def tc17(run):
    br = run.browser()
    try:
        login(br, run.email, run.password)
        br.go("view=profile")
        btn = br.until(lambda: br.js("return document.querySelector('#tm-logout')"), 15, "không thấy nút Đăng xuất")
        btn.click()
        br.ready(1.5)
        me = br.fetch_status("/api/v1/me")
        br.go("view=saved")
        text = br.visible_text(".page-shell")
        guest = "Đăng nhập" in text
        return expect(me == 401 and guest, f"/api/v1/me={me}; Chuyến đi của tôi: '{text[:110]}'")
    finally:
        br.quit()


@case("TC-FE-18", "Phiên đăng nhập giữ sau khi tải lại", needs=("login",))
def tc18(run):
    br = run.user
    br.d.refresh()
    br.ready()
    after_refresh = br.fetch_status("/api/v1/me")
    br.d.switch_to.new_window("tab")
    br.go()
    new_tab = br.fetch_status("/api/v1/me")
    br.d.close()
    br.d.switch_to.window(br.d.window_handles[0])
    return expect(after_refresh == 200 and new_tab == 200, f"sau F5: {after_refresh}, tab mới: {new_tab}")


@case("TC-FE-19", "Quên mật khẩu", needs=("login",))
def tc19(run):
    br = run.guest
    br.go("view=forgot")
    form = br.form("form:has(input[type=email])")
    form.find_element(By.NAME, "email").send_keys(run.email)
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    msg = br.until(lambda: br.js("return document.querySelector('.page-shell, main')?.innerText.match(/(link|email|gửi|đặt lại)[^\\n]{0,160}/gi)?.slice(-2).join(' | ')"),
                   15, "không có thông báo sau khi gửi")
    return expect(msg, f"thông báo: {msg} (nếu máy chủ chưa cấu hình email, ghi rõ vào báo cáo)")


@case("TC-FE-20", "Khách bị chặn trang cần đăng nhập")
def tc20(run):
    br = run.browser()  # trình duyệt sạch, chắc chắn chưa đăng nhập
    try:
        br.go("view=saved")
        text = br.visible_text(".page-shell")
        trips = br.js("return document.querySelectorAll('.tm-trip-card').length")
        api = br.fetch_status("/api/v1/me/trips")
        return expect("Đăng nhập" in text and api == 401 and trips == 0,
                      f"trang hiện: '{text[:120]}'; /api/v1/me/trips={api}; {trips} chuyến")
    finally:
        br.quit()


# ---------------------------------------------------------------- 3. form tạo chuyến

def suggest(br, box, text):
    br.js("arguments[0].scrollIntoView({block: 'center'}); arguments[0].focus();", box)
    box.clear()
    box.send_keys(text)

    def loaded():
        shown = [li for li in br.d.find_elements(By.CSS_SELECTOR, ".tm-suggest li") if li.is_displayed()]
        return shown if shown and not any("Đang tải" in li.text for li in shown) else None

    br.until(loaded, 15, "danh sách gợi ý không hiện")
    return [li for li in br.d.find_elements(By.CSS_SELECTOR, ".tm-suggest li") if li.is_displayed()]


def create_form(br):
    br.go("view=create")
    return br.form("[data-form=create]")


@case("TC-FE-21", "Autocomplete điểm đến có dấu")
def tc21(run):
    br = run.guest
    form = create_form(br)
    box = form.find_element(By.NAME, "destination")
    items = suggest(br, box, "Huế")
    names = [li.text.strip() for li in items]
    expect("Huế" in names, f"gợi ý: {names}")
    items[names.index("Huế")].click()
    return expect(box.get_attribute("value") == "Huế", f"gợi ý: {names}; bấm chuột chọn → ô = '{box.get_attribute('value')}'")


@case("TC-FE-22", "Autocomplete gõ không dấu")
def tc22(run):
    br = run.guest
    form = create_form(br)
    box = form.find_element(By.NAME, "destination")
    items = suggest(br, box, "Da Nang")
    names = [li.text for li in items]
    expect("Đà Nẵng" in names, f"gõ 'Da Nang', gợi ý: {names}")
    box.send_keys(Keys.ARROW_DOWN, Keys.ENTER)
    return expect(box.get_attribute("value") == "Đà Nẵng", f"gợi ý: {names}; chọn bằng ↓ Enter: '{box.get_attribute('value')}'")


@case("TC-FE-23", "Autocomplete không có kết quả")
def tc23(run):
    br = run.guest
    form = create_form(br)
    box = form.find_element(By.NAME, "destination")
    items = suggest(br, box, "XYZABC123")
    text = " | ".join(li.text for li in items)
    return expect("Không có gợi ý" in text, f"thông báo: '{text}'")


@case("TC-FE-24", "Chọn ngày đi/về hợp lệ, hiện số ngày")
def tc24(run):
    br = run.guest
    form = create_form(br)
    br.set_value(form.find_element(By.NAME, "start"), today(7))
    br.set_value(form.find_element(By.NAME, "end"), today(9))
    time.sleep(0.5)
    valid = br.js("return [...arguments[0].querySelectorAll('[name=start],[name=end]')].every(e => e.validity.valid)", form)
    text = form.text
    days = re.search(r"(\d+)\s*ngày", text)
    actual = f"ngày {today(7)} → {today(9)} hợp lệ={valid}; số ngày hiện trên form: {days.group(0) if days else 'không thấy'}"
    return expect(valid and days and days.group(1) == "3", actual)


@case("TC-FE-25", "Ngày đi trong quá khứ")
def tc25(run):
    br = run.guest
    form = create_form(br)
    start = form.find_element(By.NAME, "start")
    br.set_value(start, today(-1))
    valid, msg = br.js("return [arguments[0].validity.valid, arguments[0].validationMessage]", start)
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    return expect(not valid and br.view() == "create", f"ngày đi {today(-1)}: hợp lệ={valid}, báo '{msg}', vẫn ở {br.view()}")


def submit_and_watch(br, form, timeout=60):
    """Submit a (logged-in) create form; return what the page shows: an error, the loading screen, or a block."""
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    if br.view() == "create":
        bad = br.js("return [...arguments[0].elements].filter(e => e.validity && !e.validity.valid).map(e => e.name + ': ' + e.validationMessage)", form)
        return "chặn ngay trên form: " + "; ".join(bad) if bad else "vẫn ở form, không thông báo"
    msg = br.until(lambda: br.visible_text(".api-error,[role=alert]") or (br.view() == "plan" and "ĐÃ TẠO LỊCH"),
                   timeout, "không có thông báo")
    return "máy chủ báo: " + msg


@case("TC-FE-26", "Ngày về trước ngày đi", needs=("login",))
def tc26(run):
    br = run.user
    form = create_form(br)
    form.find_element(By.NAME, "destination").send_keys("Huế", Keys.ESCAPE)
    br.set_value(form.find_element(By.NAME, "start"), today(9))
    br.set_value(form.find_element(By.NAME, "end"), today(7))
    actual = submit_and_watch(br, form)
    return expect("ĐÃ TẠO LỊCH" not in actual and ("chặn" in actual or "báo" in actual), actual)


@case("TC-FE-27", "Chuyến quá dài trên 14 ngày", needs=("login",))
def tc27(run):
    br = run.user
    form = create_form(br)
    form.find_element(By.NAME, "destination").send_keys("Huế", Keys.ESCAPE)
    br.set_value(form.find_element(By.NAME, "start"), today(7))
    br.set_value(form.find_element(By.NAME, "end"), today(26))
    actual = submit_and_watch(br, form)
    return expect("ĐÃ TẠO LỊCH" not in actual and ("14" in actual or "chặn" in actual), actual)


@case("TC-FE-28", "Ngân sách hiển thị định dạng tiền dễ đọc")
def tc28(run):
    br = run.guest
    form = create_form(br)
    budget = form.find_element(By.NAME, "budget")
    budget.clear()
    budget.send_keys("5000000")
    time.sleep(0.5)
    shown = re.search(r"5[.,]000[.,]000\s*(đ|₫|VNĐ)?", form.text)
    return expect(shown, f"ô ngân sách = '{budget.get_attribute('value')}'; chữ định dạng trên form: "
                         f"{shown.group(0) if shown else 'không thấy (chỉ có số 5000000)'}")


@case("TC-FE-29", "Ngân sách 0 hoặc âm")
def tc29(run):
    br = run.guest
    form = create_form(br)
    budget = form.find_element(By.NAME, "budget")
    out = []
    for value in ("0", "-1000"):
        budget.clear()
        budget.send_keys(value)
        valid, msg = br.js("return [arguments[0].validity.valid, arguments[0].validationMessage]", budget)
        out.append((value, valid, msg))
    return expect(not any(v for _, v, _ in out), "; ".join(f"{v}: hợp lệ={ok}, báo '{m}'" for v, ok, m in out))


@case("TC-FE-30", "Số khách biên 0/1/50/51")
def tc30(run):
    br = run.guest
    form = create_form(br)
    people = form.find_element(By.NAME, "people")
    got = {}
    for value in ("0", "1", "50", "51"):
        people.clear()
        people.send_keys(value)
        got[value] = br.js("return [arguments[0].validity.valid, arguments[0].validationMessage]", people)
    ok = got["1"][0] and got["50"][0] and not got["0"][0] and not got["51"][0]
    return expect(ok, "; ".join(f"{k}: {'nhận' if v[0] else 'báo lỗi: ' + v[1]}" for k, v in got.items()))


@case("TC-FE-31", "Chọn sở thích")
def tc31(run):
    br = run.guest
    form = create_form(br)

    def box(name):
        return br.js("return [...arguments[0].querySelectorAll('[name=interests]')].find(i => i.value === arguments[1])", form, name)

    for name in ("Biển & thiên nhiên", "Ẩm thực"):
        br.js("arguments[0].scrollIntoView({block: 'center'})", box(name))
        br.js("(arguments[0].labels[0] || arguments[0]).click()", box(name))
    br.js("(arguments[0].labels[0] || arguments[0]).click()", box("Ẩm thực"))  # bỏ tích một mục
    chosen = br.js("return new FormData(arguments[0]).getAll('interests')", form)
    return expect(chosen == ["Biển & thiên nhiên"],
                  f"tích Biển & thiên nhiên + Ẩm thực, bỏ Ẩm thực → gửi đi: {chosen}")


def block_submit(br):
    """Catch the create form's submit before the app sees it (so no plan is created) and record it."""
    br.js("window.__submitted = 0; window.addEventListener('submit', e => { if (e.target.matches('[data-form=create]')) {"
          "window.__submitted++; e.preventDefault(); e.stopImmediatePropagation(); } }, true);")


@case("TC-FE-32", "Gửi form thiếu điểm đến")
def tc32(run):
    br = run.guest
    form = create_form(br)
    block_submit(br)
    form.find_element(By.NAME, "destination").clear()
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(1)
    focus = br.js("return document.activeElement?.name")
    msg = br.js("return arguments[0].validationMessage", form.find_element(By.NAME, "destination"))
    sent = br.js("return window.__submitted")
    return expect(sent == 0 and focus == "destination", f"form gửi đi {sent} lần; con trỏ ở ô '{focus}'; báo: '{msg}'")


# ---------------------------------------------------------------- 4. tạo chuyến thật + hiển thị (cần --create)

def make_plan(run, key, destination, days, budget, interests=(), double_click=False):
    """Create a real plan through the form, logged in. Cached per run."""
    if key in run.plans:
        return run.plans[key]
    br = run.user
    form = create_form(br)
    box = form.find_element(By.NAME, "destination")
    box.send_keys(destination, Keys.ESCAPE)
    br.set_value(form.find_element(By.NAME, "start"), today(7))
    br.set_value(form.find_element(By.NAME, "end"), today(7 + days - 1))
    budget_box = form.find_element(By.NAME, "budget")
    budget_box.clear()
    budget_box.send_keys(str(budget))
    for name in interests:
        cb = br.js("return [...arguments[0].querySelectorAll('[name=interests]')].find(i => i.value === arguments[1])", form, name)
        if not cb.is_selected():
            br.js("(arguments[0].labels[0] || arguments[0]).click()", cb)
    br.posts("/api/")  # xoá log cũ
    button = form.find_element(By.CSS_SELECTOR, "button:not([type=button])")
    started = time.time()
    br.js("arguments[0].click(); if (arguments[1]) arguments[0].click();", button, double_click)
    loading = {}
    try:
        br.until(lambda: br.js("return !!document.querySelector('.tm-loading')"), 20, "không thấy màn hình chờ")
        loading = br.js("return {spinner: !!document.querySelector('.tm-spinner'), steps: document.querySelectorAll('#tm-steps li').length,"
                        "cancel: !!document.querySelector('#cancel-plan'), submit: !!document.querySelector('[data-form=create] button:not([type=button])')}")
    except Check:
        pass
    error = None
    try:
        br.until(lambda: br.view() == "plan" or br.visible_text(".api-error"), 300, "quá 5 phút chưa xong")
    except Check as exc:
        error = str(exc)
    seconds = round(time.time() - started)
    error = error or (br.visible_text(".api-error") if br.view() != "plan" else None)
    record = None if error else br.js("""
        const read = k => { for (const s of [sessionStorage, localStorage]) { try { const v = JSON.parse(s.getItem(k)); if (v) return v; } catch {} } return null; };
        const id = new URLSearchParams(location.search).get('id');
        return (read('tm-plans') || []).find(r => r.result.request_id === id) || null;""")
    plan = {"record": record, "seconds": seconds, "posts": br.posts("/api/"), "loading": loading, "error": error,
            "url": br.d.current_url}
    run.plans[key] = plan
    return plan


def hue(run):
    return make_plan(run, "hue", "Huế", 3, 1_500_000, ["Biển & thiên nhiên"], double_click=True)


def need_plan(plan):
    expect(plan["record"], f"không tạo được chuyến: {plan['error']}")
    return plan["record"]["result"]


def scheduled(result):
    places = {p["id"]: p for p in result["places"]}
    return [(d["date"], a, places.get(a["place_id"], {})) for d in result["draft"]["days"] for a in d["activities"]]


MEAL = {"restaurant", "fast_food", "food_court"}


@case("TC-FE-33", "Bấm gửi hai lần liên tiếp chỉ tạo một yêu cầu", needs=("login", "create"))
def tc33(run):
    plan = hue(run)
    jobs = [u for u in plan["posts"] if re.search(r"/plans", u)]
    return expect(len(jobs) == 1, f"bấm 2 lần nhanh → {len(jobs)} yêu cầu tạo lịch: {jobs}")


@case("TC-FE-34", "Trạng thái chờ khi tạo kế hoạch", needs=("login", "create"))
def tc34(run):
    plan = hue(run)
    load = plan["loading"]
    actual = (f"màn hình chờ: spinner={load.get('spinner')}, {load.get('steps')} bước, nút Thôi chờ={load.get('cancel')}; "
              f"xong sau {plan['seconds']} giây" + (f"; lỗi: {plan['error']}" if plan["error"] else ""))
    return expect(load.get("spinner") and not plan["error"], actual)


@case("TC-FE-35", "Lịch trình theo ngày", needs=("login", "create"))
def tc35(run):
    result = need_plan(hue(run))
    br = run.user
    br.d.get(hue(run)["url"])
    br.ready(1.5)
    cards = br.js("return document.querySelectorAll('.tm-day-card').length")
    unordered = [d["date"] for d in result["draft"]["days"]
                 if any(a["start_minute"] < b["end_minute"] for b, a in zip(d["activities"], d["activities"][1:]))]
    return expect(cards == 3 and len(result["draft"]["days"]) == 3 and not unordered,
                  f"{cards} thẻ ngày trên trang, {len(result['draft']['days'])} ngày trong lịch; ngày giờ chồng nhau: {unordered or 'không'}")


@case("TC-FE-36", "Đủ bữa ăn mỗi ngày", needs=("login", "create"))
def tc36(run):
    result = need_plan(hue(run))
    rows, ok = [], True
    for d in result["draft"]["days"]:
        places = {p["id"]: p for p in result["places"]}
        meals = [(a["start_minute"], places.get(a["place_id"], {}).get("name")) for a in d["activities"]
                 if MEAL & set(places.get(a["place_id"], {}).get("types", []))]
        b = [n for m, n in meals if m < 10 * 60 + 30]
        lunch = [n for m, n in meals if 10 * 60 + 30 <= m <= 14 * 60 + 30]
        dinner = [n for m, n in meals if m >= 17 * 60]
        ok &= bool(b and lunch and dinner)
        rows.append(f"{d['date']}: sáng {b or 'THIẾU'}, trưa {lunch or 'THIẾU'}, tối {dinner or 'THIẾU'}")
    return expect(ok, "; ".join(rows))


@case("TC-FE-37", "Ngân sách hiển thị và cảnh báo vượt", needs=("login", "create"))
def tc37(run):
    result = need_plan(hue(run))
    br = run.user
    br.d.get(hue(run)["url"])
    br.ready(1.5)
    verdict = br.visible_text(".tm-verdict")
    over = [w for w in result["warnings"] if "vượt ngân sách" in w]
    b = result["budget"]
    actual = (f"ước tính {b.get('estimated_low_vnd')}–{b.get('estimated_high_vnd')} cho ngân sách {b.get('budget_vnd')}; "
              f"nhãn: '{verdict}'; cảnh báo: {over[0] if over else 'không có'}")
    return expect(verdict and over and "Nên cắt" in over[0], actual)


@case("TC-FE-38", "Self-check hiển thị khớp lịch", needs=("login", "create"))
def tc38(run):
    result = need_plan(hue(run))
    br = run.user
    br.d.get(hue(run)["url"])
    br.ready(1.5)
    summary = br.js("return [...document.querySelectorAll('details summary')].map(s => s.innerText).find(t => t.includes('tự kiểm tra')) || ''")
    report = result["self_check"]
    chosen = next(r for r in report["rounds"] if r["round"] == report["chosen_round"])
    failed = [c["label"] for c in chosen["checks"] if not c["passed"]]
    shown_ok = ("đạt mọi tiêu chí" in summary) == (not failed) and (not failed or f"còn {len(failed)} điểm" in summary)
    return expect(summary and shown_ok and report["final_passed"] == (not failed),
                  f"trang ghi: '{summary}'; chưa đạt: {failed or 'không'}; final_passed={report['final_passed']}")


@case("TC-FE-39", "Chọn biển ở Đà Nẵng có biển thật", needs=("login", "create"))
def tc39(run):
    result = need_plan(make_plan(run, "danang", "Đà Nẵng", 3, 5_000_000, ["Biển & thiên nhiên"]))
    beaches = [p.get("name") for _, _, p in scheduled(result) if "beach" in p.get("types", []) or "biển" in (p.get("name") or "").lower()]
    return expect(beaches, f"bãi biển trong lịch: {beaches or 'không có'}")


@case("TC-FE-40", "Chọn biển ở Huế phải được thông báo", needs=("login", "create"))
def tc40(run):
    result = need_plan(hue(run))
    beaches = [p.get("name") for _, _, p in scheduled(result) if "beach" in p.get("types", [])]
    note = [w for w in result["warnings"] if "Biển" in w or "biển" in w]
    checks = [c for r in result["self_check"]["rounds"] if r["round"] == result["self_check"]["chosen_round"]
              for c in r["checks"] if "bien" in c["id"]]
    actual = (f"bãi biển trong lịch: {beaches or 'không'}; thông báo: {note[0] if note else 'KHÔNG CÓ'}; "
              f"self-check biển: {[(c['label'], c['passed']) for c in checks] or 'không có mục nào'}")
    return expect(beaches or note, actual)


@case("TC-FE-41", "Tên địa điểm có dấu", needs=("login", "create"))
def tc41(run):
    names = []
    for key in ("hue", "danang"):
        plan = run.plans.get(key) or (hue(run) if key == "hue" else None)
        if plan and plan["record"]:
            names += [p.get("name", "") for _, _, p in scheduled(plan["record"]["result"])]
    expect(names, "chưa có chuyến nào để đọc tên")
    plain = sorted({n for n in names if n.isascii() and len(n.split()) >= 2})
    return expect(not plain, f"{len(set(names))} tên; tên không dấu: {plain or 'không có'}")


@case("TC-FE-42", "Không lặp địa điểm", needs=("login", "create"))
def tc42(run):
    result = need_plan(hue(run))
    seen, repeats = {}, []
    for day, a, p in scheduled(result):
        if a["place_id"] in seen:
            repeats.append(f"{p.get('name')} ({seen[a['place_id']]} và {day})")
        seen.setdefault(a["place_id"], day)
    return expect(not repeats, f"{len(seen)} điểm; lặp: {repeats or 'không'}")


@case("TC-FE-43", "Khoảng trống lịch có lý do", needs=("login", "create"))
def tc43(run):
    plan = hue(run)
    result = need_plan(plan)
    br, silent = run.user, []
    rid = result["request_id"]
    for i in range(len(result["draft"]["days"])):
        br.go(f"view=day&id={rid}&day={i}")
        try:
            br.until(lambda: "Đang tải" not in br.visible_text("#tm-route-summary"), 30)
        except Check:
            pass
        time.sleep(1)
        silent += br.js("""
            const items = [...document.querySelectorAll('.tm-timeline > li')], out = [];
            const toMin = t => { const [h, m] = t.split(':').map(Number); return h * 60 + m; };
            let last = null, travel = 0, labelled = false;
            for (const li of items) {
              if (li.classList.contains('tm-stop')) {
                const start = toMin(li.querySelector('.tm-stop-time strong').innerText), end = toMin(li.querySelector('.tm-stop-time span').innerText);
                if (last !== null && start - last - travel >= 60 && !labelled) out.push(`ngày ${arguments[0] + 1} ${Math.floor(last/60)}:${String(last%60).padStart(2,'0')}–${li.querySelector('.tm-stop-time strong').innerText} (${start - last - travel} phút)`);
                last = end; travel = 0; labelled = false;
              } else if (li.classList.contains('tm-leg')) { travel = +(li.innerText.match(/(\\d+)\\s*phút/) || [0, 0])[1]; }
              else if (li.classList.contains('tm-free')) { labelled = true; }
            }
            return out;""", i)
    return expect(not silent, f"khoảng trống ≥60 phút không ghi lý do: {silent or 'không có'}")


@case("TC-FE-44", "Thời tiết hiển thị", needs=("login", "create"))
def tc44(run):
    plan = hue(run)
    need_plan(plan)
    br = run.user
    br.d.get(plan["url"])
    br.ready(1.5)
    weather = br.js("return [...document.querySelectorAll('.tm-day-card .tm-weather')].map(e => e.innerText.trim())")
    cards = br.js("return document.querySelectorAll('.tm-day-card').length")
    return expect(cards and len(weather) == cards, f"{cards} ngày, thời tiết: {weather}")


@case("TC-FE-45", "Chuyến 7 ngày hiển thị đủ", needs=("login", "create"))
def tc45(run):
    plan = make_plan(run, "dalat", "Đà Lạt", 7, 10_000_000)
    need_plan(plan)
    br = run.user
    br.d.get(plan["url"])
    br.ready(1.5)
    br.js("window.scrollTo(0, document.body.scrollHeight)")
    cards, over = br.js("return document.querySelectorAll('.tm-day-card').length"), br.overflow()
    return expect(cards == 7 and over <= 0, f"{cards} thẻ ngày, tràn ngang {over}px, tạo trong {plan['seconds']} giây")


# ---------------------------------------------------------------- 5. chuyến đã lưu (chỉ đụng chuyến script vừa tạo)

def test_trip_id(run):
    plan = hue(run)
    trip_id = need_plan(plan) and plan["record"].get("trip_id")
    return expect(trip_id, "chuyến Huế chưa được lưu vào tài khoản (không có trip_id)")


def saved_card(br, trip_id):
    br.go("view=saved")
    br.until(lambda: br.js("return !!document.querySelector('#tm-trips .tm-trip-card, #tm-trips .tm-empty, #tm-trips .api-error')"), 20)
    return br.js("return document.querySelector(`[data-share=\"${arguments[0]}\"], [data-rename=\"${arguments[0]}\"], [data-leave=\"${arguments[0]}\"]`)?.closest('.tm-trip-card')", trip_id)


def dialog(br, value=None, ok=True):
    d = br.until(lambda: br.js("return document.querySelector('dialog.tm-dialog[open]')"), 10, "không thấy hộp thoại")
    if value is not None:
        field = d.find_element(By.CSS_SELECTOR, "input")
        field.clear()
        field.send_keys(value)
    buttons = d.find_elements(By.CSS_SELECTOR, "button")
    target = [b for b in buttons if (b.get_attribute("value") == "ok") == ok]
    (target or buttons)[0].click()
    time.sleep(1.5)


@case("TC-FE-46", "Danh sách chuyến đã lưu", needs=("login", "create"))
def tc46(run):
    trip_id = test_trip_id(run)
    card = saved_card(run.user, trip_id)
    return expect(card and "Huế" in card.text, f"thẻ chuyến: {card.text[:120] if card else 'không thấy'}")


@case("TC-FE-47", "Mở lại chuyến đã lưu", needs=("login", "create"))
def tc47(run):
    trip_id = test_trip_id(run)
    br = run.user
    card = saved_card(br, trip_id)
    card.find_element(By.LINK_TEXT, "Mở").click()
    br.ready(2)
    days = br.js("return document.querySelectorAll('.tm-day-card').length")
    return expect(days == 3, f"mở chuyến: view={br.view()}, {days} ngày")


@case("TC-FE-48", "Sửa tiêu đề chuyến", needs=("login", "create"))
def tc48(run):
    trip_id, br = test_trip_id(run), run.user
    title = f"Selenium Huế {datetime.now():%H%M%S}"
    saved_card(br, trip_id).find_element(By.CSS_SELECTOR, f"[data-rename='{trip_id}']").click()
    dialog(br, title)
    br.d.refresh()
    br.ready(1.5)
    card = saved_card(br, trip_id)
    return expect(card and title in card.text, f"sau khi đổi và tải lại: '{card.text.splitlines()[1] if card else ''}'")


def share(br, trip_id, email, role):
    card = saved_card(br, trip_id)
    button = card.find_element(By.CSS_SELECTOR, f"[data-share='{trip_id}']")
    if button.get_attribute("aria-expanded") != "true":
        button.click()
    form = br.until(lambda: br.js("return document.querySelector(`.tm-share-form[data-trip=\"${arguments[0]}\"]`)", trip_id), 10)
    form.find_element(By.NAME, "email").send_keys(email)
    br.js("arguments[0].value = arguments[1]", form.find_element(By.NAME, "role"), role)
    form.find_element(By.CSS_SELECTOR, "button:not([type=button])").click()
    time.sleep(2)
    return br.js("return arguments[0].isConnected ? arguments[0].querySelector('[role=status]')?.innerText : ''", form) or ""


def unshare_all(br, trip_id):
    card = saved_card(br, trip_id)
    button = card.find_element(By.CSS_SELECTOR, f"[data-share='{trip_id}']")
    if button.get_attribute("aria-expanded") != "true":
        button.click()
    time.sleep(1.5)
    for _ in range(5):
        bye = br.js("return document.querySelector(`[data-unshare=\"${arguments[0]}\"]`)", trip_id)
        if not bye:
            break
        bye.click()
        time.sleep(1.5)


@case("TC-FE-49", "Chia sẻ quyền xem (viewer)", needs=("login", "create", "account_b"))
def tc49(run):
    trip_id = test_trip_id(run)
    msg = share(run.user, trip_id, run.email_b, "viewer")
    card = saved_card(run.b, trip_id)
    expect(card, f"tài khoản B không thấy chuyến được chia sẻ (thông báo: {msg})")
    buttons = [b.text for b in card.find_elements(By.CSS_SELECTOR, "a, button")]
    return expect(not any(b in buttons for b in ("Đổi tên", "Xoá", "Chỉnh sửa")), f"B thấy chuyến, các nút: {buttons}")


@case("TC-FE-50", "Chia sẻ quyền sửa (editor)", needs=("login", "create", "account_b"))
def tc50(run):
    trip_id = test_trip_id(run)
    unshare_all(run.user, trip_id)
    share(run.user, trip_id, run.email_b, "editor")
    card = saved_card(run.b, trip_id)
    expect(card, "tài khoản B không thấy chuyến")
    buttons = [b.text for b in card.find_elements(By.CSS_SELECTOR, "a, button")]
    title = f"B sửa {datetime.now():%H%M%S}"
    card.find_element(By.CSS_SELECTOR, f"[data-rename='{trip_id}']").click()
    dialog(run.b, title)
    renamed = title in (saved_card(run.b, trip_id).text or "")
    return expect(renamed and "Xoá" not in buttons, f"B đổi tên được: {renamed}; nút của B: {buttons}")


@case("TC-FE-51", "Chia sẻ email chưa có tài khoản", needs=("login", "create"))
def tc51(run):
    msg = share(run.user, test_trip_id(run), "khong-ton-tai@example.com", "viewer")
    toast = run.user.visible_text(".tm-toast")
    return expect(msg, f"thông báo: '{msg or toast or 'không có'}'")


@case("TC-FE-52", "Thu hồi quyền chia sẻ", needs=("login", "create", "account_b"))
def tc52(run):
    trip_id = test_trip_id(run)
    unshare_all(run.user, trip_id)
    run.b.d.refresh()
    still = saved_card(run.b, trip_id)
    direct = run.b.fetch_status(f"/api/v1/me/trips/{trip_id}")
    return expect(not still and direct in (403, 404), f"B còn thấy trong danh sách: {bool(still)}; B mở trực tiếp: {direct}")


@case("TC-FE-54", "Hủy xóa chuyến", needs=("login", "create"))
def tc54(run):
    trip_id, br = test_trip_id(run), run.user
    saved_card(br, trip_id).find_element(By.CSS_SELECTOR, f"[data-delete='{trip_id}']").click()
    dialog(br, ok=False)
    return expect(saved_card(br, trip_id), "sau khi bấm Hủy: chuyến " + ("còn" if saved_card(br, trip_id) else "MẤT"))


@case("TC-FE-55", "Tiêu đề chứa <script> (XSS)", needs=("login", "create"))
def tc55(run):
    trip_id, br = test_trip_id(run), run.user
    payload = "<script>alert(1)</script>"
    saved_card(br, trip_id).find_element(By.CSS_SELECTOR, f"[data-rename='{trip_id}']").click()
    dialog(br, payload)
    br.d.refresh()
    br.ready(1.5)
    try:
        alert = br.d.switch_to.alert
        alert.accept()
        popped = True
    except NoAlertPresentException:
        popped = False
    card = saved_card(br, trip_id)
    title = card.find_element(By.CSS_SELECTOR, "h3").text if card else ""
    return expect(not popped and title == payload, f"hộp thoại alert bật: {popped}; tiêu đề hiện: '{title}'")


@case("TC-FE-53", "Xóa chuyến", needs=("login", "create"))
def tc53(run):
    trip_id, br = test_trip_id(run), run.user
    saved_card(br, trip_id).find_element(By.CSS_SELECTOR, f"[data-delete='{trip_id}']").click()
    asked = br.js("return document.querySelector('dialog.tm-dialog[open]')?.innerText || ''")
    dialog(br, ok=True)
    gone = not saved_card(br, trip_id)
    return expect(asked and gone, f"hộp xác nhận: '{asked[:60]}'; chuyến biến mất: {gone}")


# ---------------------------------------------------------------- 6. responsive

@case("TC-FE-56", "Trang chủ mobile 390px")
def tc56(run):
    br = run.guest
    br.emulate(390, 844, 3, True)
    try:
        br.go()
        small = br.js("return [...document.querySelectorAll('a.button, button')].filter(b => b.offsetWidth && b.offsetHeight"
                      " && (b.getBoundingClientRect().height < 32)).map(b => (b.innerText || b.getAttribute('aria-label') || '').trim().slice(0, 25))")
        tiny = br.js("return [...document.querySelectorAll('p, a, span, li')].filter(e => e.offsetWidth && e.innerText.trim()"
                     " && parseFloat(getComputedStyle(e).fontSize) < 12).length")
        over = br.overflow()
        return expect(over <= 0 and not small, f"tràn ngang {over}px; nút thấp hơn 32px: {small or 'không'}; chữ nhỏ hơn 12px: {tiny}")
    finally:
        br.reset_size()


@case("TC-FE-57", "Menu mobile")
def tc57(run):
    br = run.guest
    br.emulate(390, 844, 3, True)
    try:
        br.go()
        toggle = br.d.find_element(By.CSS_SELECTOR, ".menu-toggle")
        toggle.click()
        time.sleep(0.6)
        opened = toggle.get_attribute("aria-expanded")
        link = br.js("return [...document.querySelectorAll('header a')].find(a => a.innerText.trim() === 'Khám phá' && a.offsetWidth)")
        expect(link, f"mở menu (aria-expanded={opened}) nhưng không thấy mục Khám phá")
        link.click()
        br.ready()
        return expect(opened == "true" and br.view() == "explore", f"menu mở: {opened}; chọn Khám phá → {br.view()}")
    finally:
        br.reset_size()


@case("TC-FE-58", "Form tạo chuyến mobile")
def tc58(run):
    br = run.guest
    br.emulate(390, 844, 3, True)
    try:
        form = create_form(br)
        button = form.find_element(By.CSS_SELECTOR, "button:not([type=button])")
        br.js("arguments[0].scrollIntoView({block: 'center'})", button)
        visible = br.js("const r = arguments[0].getBoundingClientRect(); return r.width > 0 && r.bottom <= innerHeight && r.right <= innerWidth", button)
        dates = br.js("return [...arguments[0].querySelectorAll('input[type=date]')].length", form)
        over = br.overflow()
        return expect(visible and over <= 0 and dates == 2,
                      f"nút gửi thấy được: {visible}; tràn ngang {over}px; {dates} ô ngày (bàn phím ảo che nút: cần thử trên điện thoại thật)")
    finally:
        br.reset_size()


@case("TC-FE-59", "Kết quả lịch trình mobile", needs=("login", "create"))
def tc59(run):
    plan = hue(run)
    need_plan(plan)
    br = run.user
    br.emulate(390, 844, 3, True)
    try:
        br.d.get(plan["url"])
        br.ready(1.5)
        wide = br.js("return [...document.querySelectorAll('main *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1"
                     " && e.offsetWidth).slice(0, 5).map(e => e.tagName + '.' + e.className)")
        over = br.overflow()
        return expect(over <= 0, f"tràn ngang {over}px; phần tử vượt mép: {wide or 'không'}")
    finally:
        br.reset_size()


@case("TC-FE-60", "Desktop màn hình rộng 1440x900")
def tc60(run):
    br = run.guest
    br.emulate(1440, 900)
    try:
        br.go()
        info = br.js("""
            const cards = [...document.querySelectorAll('a[href*="view=create&destination"]')].filter(a => a.offsetWidth > 150);
            const widths = cards.map(c => Math.round(c.getBoundingClientRect().width));
            const width = document.documentElement.clientWidth;
            const left = Math.min(...cards.map(c => c.getBoundingClientRect().left)), right = Math.max(...cards.map(c => c.getBoundingClientRect().right));
            return {widths, left: Math.round(left), right: Math.round(width - right)};""")
        even = len(set(info["widths"])) <= 2
        centered = abs(info["left"] - info["right"]) <= 24
        return expect(even and centered and br.overflow() <= 0,
                      f"bề rộng thẻ điểm đến: {sorted(set(info['widths']))}; lề trái {info['left']}px, phải {info['right']}px")
    finally:
        br.reset_size()


@case("TC-FE-61", "Đổi kích thước cửa sổ giữa chừng")
def tc61(run):
    plan = run.plans.get("hue")
    on_plan = bool(plan and plan.get("record"))
    br = run.user if on_plan else run.guest
    page = plan["url"] if on_plan else f"{run.args.base}/?view=home"
    br.d.get(page)
    br.ready(1.5)
    bad = []
    try:
        for width in (1366, 1200, 1024, 900, 768, 640, 480, 390, 360):
            br.emulate(width, 800)
            time.sleep(0.6)
            if br.overflow() > 0:
                bad.append(f"{width}px tràn {br.overflow()}px")
    finally:
        br.reset_size()
    where = "trang kết quả" if on_plan else "trang chủ (chưa có chuyến)"
    return expect(not bad, f"{where}: {bad or 'không bề rộng nào bị tràn ngang'}")


# ---------------------------------------------------------------- 7. lỗi / rỗng / loading

@case("TC-FE-62", "Danh sách chuyến rỗng", needs=("register",))
def tc62(run):
    expect(run.new_account, "chưa có tài khoản mới (TC-FE-09 phải chạy trước và thành công)")
    br = run.browser()
    try:
        login(br, *run.new_account)
        br.go("view=saved")
        text = br.until(lambda: br.visible_text("#tm-trips"), 20)
        button = br.js("return !!document.querySelector('#tm-trips a[href=\"?view=create\"]')")
        return expect("Chưa có chuyến đi nào" in text and button, f"trang hiện: '{text[:120]}'; nút tạo chuyến: {button}")
    finally:
        br.quit()


@case("TC-FE-63", "Mất mạng khi đang dùng")
def tc63(run):
    br = run.browser()
    try:
        form = create_form(br)
        br.network(offline=True)
        box = form.find_element(By.NAME, "destination")
        br.js("arguments[0].focus()", box)
        box.send_keys("da")
        note = br.until(lambda: br.visible_text(".tm-suggest-note"), 15, "không có thông báo khi mất mạng")
        stuck = "Đang tải" in note
        br.network(offline=False)
        br.go("view=create")
        back = br.js("return !!document.querySelector('[data-form=create]')")
        return expect(not stuck and "Không tải được" in note and back,
                      f"mất mạng, gõ điểm đến: '{note}'; bật mạng lại tải trang được: {back}")
    finally:
        br.quit()


@case("TC-FE-64", "Điểm đến không tồn tại khi tạo", needs=("login", "create"))
def tc64(run):
    plan = make_plan(run, "xyz", "XYZABC123", 2, 3_000_000)
    msg = plan["error"] or ("TẠO ĐƯỢC LỊCH (không mong đợi)" if plan["record"] else "")
    accents = bool(re.search(r"[ăâđêôơưàáảãạ]", msg.lower()))
    return expect(not plan["record"] and msg and accents, f"sau {plan['seconds']} giây: '{msg}'")


@case("TC-FE-65", "Nút bấm có phản hồi khi chờ", needs=("login", "create"))
def tc65(run):
    load = hue(run)["loading"]
    return expect(load.get("spinner") and not load.get("submit"),
                  f"sau khi bấm gửi: chuyển sang màn hình chờ={load.get('spinner')}, nút gửi còn bấm được={load.get('submit')}")


@case("TC-FE-66", "Trang không tồn tại (404)")
def tc66(run):
    br = run.guest
    br.go(path="/trang-khong-co-that")
    text = br.js("return document.body.innerText.slice(0, 300)")
    home = br.js("return !!document.querySelector('a[href=\"?view=home\"], a[href=\"/\"]')")
    friendly = ("404" in text or "Không tìm thấy" in text) and home
    return expect(friendly, f"trang hiện: '{' '.join(text.split())[:140]}'; có link về trang chủ: {home}")


@case("TC-FE-67", "Tải trang chậm (Slow 4G)")
def tc67(run):
    br = run.browser()
    try:
        br.network(latency=562, down=180_000, up=84_000)  # như DevTools: Slow 4G
        started = time.time()
        br.d.get(f"{run.args.base}/?view=home")
        first = br.until(lambda: br.js("return document.body && document.body.innerText.trim().length > 20"), 60, "trắng quá 60 giây")
        seconds = round(time.time() - started, 1)
        return expect(first and seconds <= 10, f"Slow 4G: thấy nội dung sau {seconds} giây")
    finally:
        br.quit()


# ---------------------------------------------------------------- 8. accessibility

@case("TC-FE-68", "Điều hướng bằng phím Tab")
def tc68(run):
    br = run.guest
    br.go()
    br.js("document.activeElement?.blur(); window.scrollTo(0, 0)")
    seen, invisible = [], []
    for _ in range(18):
        ActionChains(br.d).send_keys(Keys.TAB).perform()
        time.sleep(0.15)
        el = br.d.switch_to.active_element
        name = " ".join((el.get_attribute("aria-label") or el.text or el.get_attribute("name") or el.tag_name).split())[:25]
        if seen and seen[-1] == name:  # ô ngày có nhiều phần (ngày/tháng/năm): tính một lần
            continue
        ring = br.js("""const e = arguments[0], look = () => [e, e.closest('label')].filter(Boolean).map(x => { const s = getComputedStyle(x);
            return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.boxShadow, s.borderColor, s.backgroundColor].join('|'); }).join('/');
            const on = look(); e.blur(); const off = look(); e.focus({preventScroll: true});
            const s = getComputedStyle(e); return on !== off || (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0);""", el)
        seen.append(name)
        if not ring:
            invisible.append(name)
    return expect(not invisible, f"thứ tự Tab: {' → '.join(seen)}; không thấy vòng focus: {invisible or 'không'}")


@case("TC-FE-69", "Điền và gửi form bằng bàn phím")
def tc69(run):
    br = run.guest
    form = create_form(br)
    block_submit(br)  # chặn trước khi gửi thật: không tạo chuyến
    br.js("document.activeElement?.blur()")
    box = form.find_element(By.NAME, "destination")
    br.js("arguments[0].focus()", box)
    box.send_keys("Huế", Keys.ESCAPE)
    for _ in range(30):
        if br.d.switch_to.active_element.get_attribute("type") == "submit":
            break
        ActionChains(br.d).send_keys(Keys.TAB).perform()
    reached = br.d.switch_to.active_element.get_attribute("type") == "submit"
    ActionChains(br.d).send_keys(Keys.ENTER).perform()
    time.sleep(0.8)
    sent = br.js("return window.__submitted")
    return expect(reached and sent == 1, f"Tab tới nút gửi: {reached}; Enter gửi form: {sent} lần (đã chặn không tạo chuyến thật)")


@case("TC-FE-70", "Tương phản chữ")
def tc70(run):
    br = run.guest
    low = []
    for view in ("home", "create"):
        br.go(f"view={view}")
        low += br.js("""
            const rgb = c => (c.match(/[\\d.]+/g) || []).map(Number);
            const lum = ([r, g, b]) => [r, g, b].map(v => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
                                         .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
            const overPicture = el => { const r = el.getBoundingClientRect();
                return document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2).some(x => x.tagName === 'IMG' || x.tagName === 'VIDEO'
                    || x.tagName === 'CANVAS' || getComputedStyle(x).backgroundImage !== 'none'); };
            const bg = el => { if (overPicture(el)) return null; for (let e = el; e; e = e.parentElement) { const s = getComputedStyle(e);
                if (s.backgroundImage !== 'none') return null; const c = rgb(s.backgroundColor); if (c.length === 3 || c[3] > 0.9) return c.slice(0, 3); }
                return [255, 255, 255]; };
            const out = [];
            for (const el of document.querySelectorAll('p, span, a, li, label, h1, h2, h3, small, button')) {
              el.scrollIntoView({block: 'center'});
              if (!el.offsetWidth || ![...el.childNodes].some(n => n.nodeType === 3 && /\p{L}.*\p{L}/u.test(n.textContent))) continue;
              const back = bg(el); if (!back) continue;
              const s = getComputedStyle(el), fg = rgb(s.color), [a, b] = [lum(fg) + 0.05, lum(back) + 0.05];
              const ratio = Math.max(a, b) / Math.min(a, b), big = parseFloat(s.fontSize) >= 24 || (parseFloat(s.fontSize) >= 18.7 && +s.fontWeight >= 700);
              if (ratio < (big ? 3 : 4.5)) out.push(`${arguments[0]}: "${el.innerText.trim().slice(0, 25)}" ${ratio.toFixed(1)}:1`);
            }
            return out.slice(0, 8);""", view)
    return expect(not low, f"chữ tương phản thấp (chuẩn WCAG 4.5:1): {low or 'không'} — chữ nằm trên ảnh cần xem bằng mắt")


@case("TC-FE-71", "Ảnh có mô tả thay thế (alt)")
def tc71(run):
    br = run.guest
    br.go()
    br.js("window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(1.5)
    info = br.js("""
        const imgs = [...document.images].filter(i => i.offsetWidth && i.offsetHeight);
        return {total: imgs.length, noalt: imgs.filter(i => !i.hasAttribute('alt')).map(i => i.src.split('/').pop().slice(0, 30)),
                empty: imgs.filter(i => i.getAttribute('alt') === '').length,
                broken: imgs.filter(i => i.complete && i.naturalWidth === 0).length};""")
    return expect(not info["noalt"] and not info["broken"],
                  f"{info['total']} ảnh; thiếu alt: {info['noalt'] or 'không'}; alt rỗng (ảnh trang trí): {info['empty']}; ảnh lỗi: {info['broken']}")


@case("TC-FE-72", "Phóng to 200%")
def tc72(run):
    br = run.guest
    rows = []
    br.emulate(683, 450, 2)  # 1366x900 ở mức 200%
    try:
        for view in ("home", "create"):
            br.go(f"view={view}")
            over = br.overflow()
            button = br.js("const b = [...document.querySelectorAll('[data-form=create] button:not([type=button]), form.tm-quick button:not([type=button])')].find(x => x.offsetWidth);"
                           "if (!b) return false; b.scrollIntoView({block: 'center'}); const r = b.getBoundingClientRect();"
                           "return r.width > 0 && r.right <= innerWidth")
            rows.append((view, over, button))
    finally:
        br.reset_size()
    return expect(all(o <= 0 and b for _, o, b in rows), "; ".join(f"{v}: tràn {o}px, nút gửi bấm được {b}" for v, o, b in rows))


@case("TC-FE-73", "Nhãn ô nhập rõ ràng")
def tc73(run):
    br, missing = run.guest, []
    for view, selector in (("create", "[data-form=create]"), ("login", "form:has(input[type=password])")):
        br.go(f"view={view}")
        form = br.form(selector)
        missing += br.js("""return [...arguments[0].querySelectorAll('input, select, textarea')]
            .filter(e => e.type !== 'hidden' && e.type !== 'submit' && !(e.labels && e.labels.length) && !e.getAttribute('aria-label'))
            .map(e => arguments[1] + ':' + (e.name || e.type))""", form, view)
    return expect(not missing, f"ô thiếu nhãn: {missing or 'không có — mọi ô đều gắn nhãn (bấm nhãn sẽ vào đúng ô)'}")


# ---------------------------------------------------------------- runner

def fill(template, rows):
    """Copy the test-plan CSV with the two 'tự điền' columns filled; earlier results stay for cases not run now."""
    done = {code: (actual, status) for code, _, actual, status in rows if status != SKIP}
    skipped = {code: actual for code, _, actual, status in rows if status == SKIP}
    out = OUT / f"{template.stem}-ket-qua.csv"
    source = out if out.exists() else template  # chạy lần sau: giữ kết quả lần trước, chỉ ghi đè ca vừa chạy
    with open(source, encoding="utf-8-sig", newline="") as f:
        table = list(csv.reader(f))
    for row in table[1:]:
        if not row:
            continue
        row += [""] * (9 - len(row))
        if row[0] in done:
            row[7], row[8] = done[row[0]]
        elif row[0] in skipped and not row[8]:
            row[7], row[8] = f"Chưa chạy: {skipped[row[0]]}", ""
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(table)
    return out.resolve()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default=os.environ.get("TM_URL", "https://16-178-28-138.sslip.io"))
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--create", action="store_true", help="tạo chuyến thật (tốn hạn mức AI)")
    parser.add_argument("--register", action="store_true", help="đăng ký một tài khoản mới")
    parser.add_argument("--only", default="", help="chỉ chạy các mã, ví dụ TC-FE-21,TC-FE-22")
    parser.add_argument("--fill", default="", help="file CSV bộ test (TEST-FE-MANUAL-...csv): ghi kết quả vào bản sao")
    args = parser.parse_args()
    args.base = args.base.rstrip("/")
    only = {c.strip().upper() for c in args.only.split(",") if c.strip()}

    run = Run(args)
    have = {"login": bool(run.email and run.password), "create": args.create, "register": args.register,
            "account_b": bool(run.email_b and run.password_b)}
    why = {"login": "cần TM_EMAIL/TM_PASSWORD", "create": "cần cờ --create (tạo chuyến thật)",
           "register": "cần cờ --register (tạo tài khoản mới)", "account_b": "cần TM_EMAIL_B/TM_PASSWORD_B"}
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    rows = []
    try:
        for code, goal, needs, fn in CASES:
            if only and code not in only:
                continue
            missing = [why[n] for n in needs if not have[n]]
            if missing:
                status, actual = SKIP, "; ".join(missing)
            else:
                try:
                    actual, status = fn(run), PASS
                except Check as exc:
                    status, actual = FAIL, str(exc)
                except Exception as exc:  # lỗi của chính script hoặc trang không như dự kiến
                    status, actual = FAIL, f"lỗi khi chạy: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
                    traceback.print_exc(limit=1)
                if status == FAIL:
                    for br in (run._user, run._guest):
                        if br:
                            try:
                                br.d.save_screenshot(str(OUT / f"{code}.png"))
                                break
                            except Exception:
                                pass
            rows.append((code, goal, actual, status))
            print(f"[{status:^12}] {code} {goal}\n               {actual}")
    finally:
        run.close()
        path = OUT / f"ket-qua-{stamp}.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Mã TC", "Mục tiêu", "Kết quả thực tế", "Trạng thái"])
            writer.writerows(rows)
        if args.fill:
            print(f"Đã điền vào: {fill(Path(args.fill), rows)}")
        count = {s: sum(r[3] == s for r in rows) for s in (PASS, FAIL, SKIP, MANUAL)}
        print(f"\nTổng {len(rows)} ca: {count[PASS]} Pass, {count[FAIL]} Fail, {count[SKIP]} Bỏ qua. CSV: {path.resolve()}")
    sys.exit(1 if any(r[3] == FAIL for r in rows) else 0)


if __name__ == "__main__":
    main()
