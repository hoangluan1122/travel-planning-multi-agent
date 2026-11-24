"""Test TravelMate trên trang thật bằng Selenium (không cần đăng nhập).

Chạy:  python selenium_test_travelmate.py            (mở Chrome để xem)
       python selenium_test_travelmate.py --headless (chạy ẩn)
Đổi trang: đặt biến môi trường TM_URL, ví dụ https://travelmate-5xqm.onrender.com
"""

import os
import sys

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

BASE = os.environ.get("TM_URL", "https://16-178-28-138.sslip.io").rstrip("/")
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def suggest(driver, box, text):
    """Gõ vào ô điểm đến, trả về danh sách gợi ý hiện ra."""
    driver.execute_script("arguments[0].scrollIntoView({block:'center'}); arguments[0].focus();", box)
    box.clear()
    box.send_keys(text)

    def loaded(d):  # có gợi ý, hoặc có ghi chú nhưng không phải "Đang tải gợi ý…"
        shown = [li for li in d.find_elements(By.CSS_SELECTOR, ".tm-suggest li") if li.is_displayed()]
        return shown and not any("Đang tải" in li.text for li in shown)

    WebDriverWait(driver, 15).until(loaded)
    return [li for li in driver.find_elements(By.CSS_SELECTOR, ".tm-suggest li[role=option]") if li.is_displayed()]


def main():
    options = webdriver.ChromeOptions()
    if "--headless" in sys.argv:
        options.add_argument("--headless=new")
    options.add_argument("--window-size=1280,900")
    driver = webdriver.Chrome(options=options)  # Selenium tự tìm chromedriver hợp với Chrome
    wait = WebDriverWait(driver, 20)
    try:
        # TC1: trang chủ mở được
        driver.get(f"{BASE}/?view=home")
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input[name=destination]")))
        check("TC1 Trang chủ mở được", "TravelMate" in driver.title, driver.title)

        # TC2: gõ không dấu "da lat" ra "Đà Lạt", chọn bằng phím ↓ Enter, form không bị gửi
        box = driver.find_element(By.CSS_SELECTOR, "input[name=destination]")
        options_shown = [li.text for li in suggest(driver, box, "da lat")]
        check("TC2a Gõ 'da lat' có gợi ý 'Đà Lạt'", "Đà Lạt" in options_shown, str(options_shown))
        box.send_keys(Keys.ARROW_DOWN, Keys.ENTER)
        check("TC2b Phím ↓ Enter chọn 'Đà Lạt'", box.get_attribute("value") == "Đà Lạt", box.get_attribute("value"))
        check("TC2c Enter không gửi form (vẫn ở trang chủ)", "view=home" in driver.current_url, driver.current_url)

        # TC3: trang Tạo chuyến đi, chọn gợi ý bằng chuột
        driver.get(f"{BASE}/?view=create")
        box = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "[data-form=create] [name=destination]")))
        hue = [li for li in suggest(driver, box, "hue") if li.text.strip() == "Huế"]
        hue[0].click()
        check("TC3 Gõ 'hue' rồi bấm chuột chọn 'Huế'", box.get_attribute("value") == "Huế", box.get_attribute("value"))

        # TC4: gõ linh tinh thì báo không có gợi ý, Esc đóng danh sách
        suggest(driver, box, "qqzz")
        note = next(n.text for n in driver.find_elements(By.CSS_SELECTOR, ".tm-suggest-note") if n.is_displayed())
        check("TC4a Gõ 'qqzz' báo không có gợi ý", "Không có gợi ý phù hợp" in note, note)
        box.send_keys(Keys.ESCAPE)
        hidden = not any(u.is_displayed() for u in driver.find_elements(By.CSS_SELECTOR, ".tm-suggest"))
        check("TC4b Esc đóng danh sách gợi ý", hidden)

        # TC5: chưa đăng nhập gọi API cá nhân thì bị chặn 401
        status = driver.execute_async_script(
            "const done = arguments[0]; fetch('/api/v1/me/trips').then(r => done(r.status));")
        check("TC5 Khách gọi /api/v1/me/trips bị 401", status == 401, f"status={status}")
    finally:
        driver.quit()
    print(f"\nKết quả: {sum(results)}/{len(results)} PASS")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
