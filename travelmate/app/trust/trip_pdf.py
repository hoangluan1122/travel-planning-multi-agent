"""A saved trip as a printable PDF: details, the schedule day by day, costs, warnings and sources.

fpdf2 embeds a subset of Be Vietnam Pro (OFL, already shipped with the site), so every Vietnamese accent reads
the same on a computer without the font. A day's heading always starts on the page that holds its first row.
"""

# Xuất PDF lịch trình một chuyến đã lưu. Font nhúng trong file nên máy không cài font vẫn đọc đúng dấu.

import re
import unicodedata
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from fpdf import FPDF
from fpdf.fonts import FontFace

from app.agents.rule_scheduler import kind_of
from app.tools.places.osm_places import display_name
from app.tools.places.place_media import plain

FONTS = Path(__file__).resolve().parents[2] / "frontend" / "travelmate-ui" / "assets"
WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật")
SOURCES = ("Nguồn dữ liệu: địa điểm từ OpenStreetMap (© những người đóng góp OpenStreetMap, giấy phép ODbL); "
           "thời tiết từ Open-Meteo; chi phí là ước tính tham khảo, không phải báo giá.")
INK, MUTED, LINE = (32, 40, 35), (110, 120, 112), (220, 225, 216)


class EmptyTrip(ValueError):
    """The trip has no detailed schedule yet: nothing to print."""


def text(value):
    return unicodedata.normalize("NFC", str(value or "")).strip()


def money(value):
    return f"{int(float(value)):,}".replace(",", ".") + " ₫"


def day_text(iso):
    d = date.fromisoformat(str(iso))
    return f"{WEEKDAYS[d.weekday()]} {d:%d/%m/%Y}"


def hhmm(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


# Tên file: tên chuyến (hoặc điểm đến) bỏ dấu + ngày đi; chỉ chữ thường, số và gạch ngang.
def pdf_filename(trip):
    request = trip.get("request") or {}
    slug = re.sub(r"[^a-z0-9]+", "-", plain(text(trip.get("title")) or text(request.get("destination"))))
    slug = slug.strip("-")[:60].strip("-") or "lich-trinh"
    start = re.sub(r"[^0-9-]", "", str(request.get("start_date") or ""))[:10]
    return f"{slug}-{start}.pdf" if start else f"{slug}.pdf"


def activity_label(place, start):
    kind = kind_of(SimpleNamespace(types=(place or {}).get("types") or []))
    if kind == "meal":
        return "Ăn sáng" if start < 10 * 60 + 30 else "Ăn trưa" if start < 15 * 60 else "Ăn tối"
    return {"cafe": "Cà phê", "stay": "Nơi ở"}.get(kind, "Tham quan")


class TripPdf(FPDF):
    spacing = 1.0  # vertical gaps; a tighter build pulls the closing note back onto the last content page

    def gap(self, height):
        self.ln(height * self.spacing)

    def footer(self):
        self.set_y(-12)
        self.set_font("bv", size=8)
        self.set_text_color(*MUTED)
        self.cell(0, 5, f"TravelMate · Trang {self.page_no()}/{{nb}}", align="C")

    def heading(self, value, size=13, space=0):
        self.set_font("bv", "B", size)
        self.set_text_color(*INK)
        self.multi_cell(0, size * 0.5, text(value), new_x="LMARGIN", new_y="NEXT")
        self.ln(space)

    def para(self, value, size=10, color=INK):
        self.set_font("bv", size=size)
        self.set_text_color(*color)
        self.multi_cell(0, size * (0.5 if self.spacing == 1 else 0.45), text(value), new_x="LMARGIN", new_y="NEXT")

    def bullets(self, title, items):
        items = list(dict.fromkeys(text(i) for i in items if text(i)))  # a warning given twice is printed once
        if not items:
            return
        self.gap(3)
        self.heading(title, 11, 1)
        for item in items:
            self.para(f"• {item}")


def schedule_rows(day, places, free_time):
    """(time, activity, place, note) for a day: each stop, and the gaps between stops (travel or free time)."""
    gaps = {(f["start_minute"], f["end_minute"]): text(f.get("reason")) for f in free_time
            if str(f.get("date")) == str(day["date"])}
    rows, last_end = [], None
    for act in sorted(day["activities"], key=lambda a: a["start_minute"]):
        start, end = act["start_minute"], act["end_minute"]
        if last_end is not None and start > last_end:
            reason = next((r for (s, e), r in gaps.items() if s < start and e > last_end), "")
            label = "Di chuyển" if start - last_end < 60 and not reason else "Khoảng trống"
            rows.append((f"{hhmm(last_end)}–{hhmm(start)}", label, f"{start - last_end} phút", reason))
        place = places.get(act["place_id"])
        # display_name: a trip saved before a name was known to the accent table still prints it accented.
        name = display_name(text(place["name"])) if place else "Địa điểm đã bỏ khỏi chuyến"
        note = "Ngoài bán kính tìm (lân cận)" if place and place.get("nearby") else ""
        rows.append((f"{hhmm(start)}–{hhmm(end)}", activity_label(place, start), name, note))
        last_end = end
    return rows


def trip_pdf(trip, today=None):
    """PDF bytes for a saved trip (store.trip). Raises EmptyTrip when there is no schedule to print."""
    request, result = trip.get("request") or {}, trip.get("result") or {}
    days = [d for d in (result.get("draft") or {}).get("days") or [] if d.get("activities")]
    if not days:
        raise EmptyTrip("Chuyến đi này chưa có lịch trình chi tiết nên chưa xuất PDF được. "
                        "Hãy tạo lịch trình hoặc xếp lịch tự động rồi thử lại.")
    # The sources note would start a page of its own: build again with tighter gaps so it fits under the
    # content; if it still does not fit it moves whole to the next page, never split.
    return render(trip, request, result, days, today) or render(trip, request, result, days, today, 0.4, True)


def render(trip, request, result, days, today, spacing=1.0, last_try=False):
    places = {p["id"]: p for p in (result.get("places") or []) + (result.get("stays") or [])}
    budget = result.get("budget") or {}

    pdf = TripPdf(format="A4")
    pdf.spacing = spacing
    pdf.set_title(text(trip.get("title")) or "Lịch trình TravelMate")
    pdf.set_author("TravelMate")
    pdf.add_font("bv", "", FONTS / "BeVietnamPro-Regular.ttf")
    pdf.add_font("bv", "B", FONTS / "BeVietnamPro-SemiBold.ttf")
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_margins(16, 16, 16)
    pdf.add_page()

    pdf.heading(trip.get("title") or f"Chuyến đi {request.get('destination', '')}", 18, 2)
    pdf.para(f"Điểm đến: {text(request.get('destination'))}")
    pdf.para(f"Ngày đi: {day_text(request['start_date'])} – Ngày về: {day_text(request['end_date'])}")
    pdf.para(f"Số người: {int(request.get('travelers') or 1)} người · Ngân sách: {money(request.get('budget_vnd') or 0)}")
    pdf.bullets("Lưu ý",
                (result.get("weather") or {}).get("warnings", []) + list(result.get("warnings") or []))

    widths = (26, 24, 74, 58)
    head = FontFace(emphasis="BOLD", color=INK, fill_color=(238, 241, 231))
    for i, day in enumerate(days, 1):
        rows = schedule_rows(day, places, result.get("free_time") or [])
        pdf.gap(5)
        if pdf.will_page_break(30):  # heading + table header + first row stay together
            pdf.add_page()
        pdf.heading(f"Ngày {i} · {day_text(day['date'])}", 12, 2)
        pdf.set_font("bv", size=9)
        pdf.set_text_color(*INK)
        with pdf.table(col_widths=widths, headings_style=head, line_height=5, padding=1.5,
                       borders_layout="HORIZONTAL_LINES", text_align="LEFT", first_row_as_headings=True) as table:
            table.row(("Giờ", "Hoạt động", "Địa điểm", "Ghi chú"))
            for row in rows:
                table.row(row)

    pdf.gap(6)
    if pdf.will_page_break(40):
        pdf.add_page()
    pdf.heading("Chi phí ước tính", 13, 2)
    low, high = budget.get("total_low_vnd"), budget.get("total_high_vnd")
    if low is not None and high is not None:
        pdf.para(f"Tổng cả chuyến: {money(low)} – {money(high)} (ngân sách {money(request.get('budget_vnd') or 0)})")
    else:
        pdf.para("Chưa đủ dữ liệu giá để ước tính tổng chi phí.")
    lines = budget.get("lines") or []
    if lines:
        pdf.ln(2)
        pdf.set_font("bv", size=9)
        with pdf.table(col_widths=(110, 72), headings_style=head, line_height=5, padding=1.5,
                       borders_layout="HORIZONTAL_LINES", text_align="LEFT") as table:
            table.row(("Khoản", "Ước tính"))
            for line in lines:
                table.row((text(line.get("label")), f"{money(line['low_vnd'])} – {money(line['high_vnd'])}"))
    verdict = budget.get("verdict")
    if verdict == "over":
        pdf.ln(2)
        pdf.para("Cảnh báo: chi phí ước tính vượt ngân sách đã đặt.", 10, (160, 50, 40))
    elif verdict == "tight":
        pdf.ln(2)
        pdf.para("Lưu ý: chỉ mức thấp của ước tính nằm trong ngân sách.", 10, (150, 100, 20))
    pdf.bullets("Gợi ý cắt giảm", [f"{s.get('label')}: bớt khoảng {money(s.get('saving_vnd') or 0)}"
                                   + (f" ({text(s.get('detail'))})" if s.get("detail") else "")
                                   for s in budget.get("savings") or []])
    pdf.bullets("Chưa có giá", budget.get("unknown_items") or [])

    closing = [SOURCES, f"Xuất ngày {(today or date.today()):%d/%m/%Y} từ TravelMate."]
    pdf.set_font("bv", size=8)
    height = 2 + sum(pdf.multi_cell(0, 4, value, dry_run=True, output="HEIGHT") for value in closing)
    pdf.gap(6)
    if pdf.will_page_break(height):
        if not last_try:
            return None
        pdf.add_page()
    pdf.set_draw_color(*LINE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(2)
    for value in closing:
        pdf.para(value, 8, MUTED)
    return bytes(pdf.output())
