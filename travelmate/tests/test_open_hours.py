"""frontend open-hours.js: open now / closed from OpenStreetMap hours, in Vietnam time (run with Node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "frontend" / "travelmate-v2" / "open-hours.js"
CASES = [
    ("24/7", "2026-12-08T03:00", {"open": True, "label": "Mở cửa 24/7", "allDay": True}),
    ("Mo-Su 07:00-22:00", "2026-12-08T21:30", {"open": True, "label": "Đang mở cửa · đóng lúc 22:00", "closes": "22:00"}),
    ("Mo-Su 07:00-22:00", "2026-12-08T06:10", {"open": False, "label": "Đã đóng cửa · mở lúc 07:00", "opens": "07:00"}),
    ("Mo-Su 07:00-22:00", "2026-12-08T23:00", {"open": False, "label": "Đã đóng cửa hôm nay"}),
    # Tuesday lunch break, then a Sunday the place is off.
    ("Mo-Fr 08:00-12:00,13:30-17:00; Sa,Su off", "2026-12-08T12:30", {"open": False, "label": "Đã đóng cửa · mở lúc 13:30", "opens": "13:30"}),
    ("Mo-Fr 08:00-12:00,13:30-17:00; Sa,Su off", "2026-12-13T10:00", {"open": False, "label": "Đã đóng cửa hôm nay"}),
    ("18:00-02:00", "2026-12-09T01:00", {"open": True, "label": "Đang mở cửa · đóng lúc 02:00", "closes": "02:00"}),  # past midnight
    ("Mo-Sa 09:00-17:00", "2026-12-13T10:00", None),  # Sunday is not covered: no guess
    ("sunrise-sunset", "2026-12-08T10:00", None),
    ("Jan-Mar Mo-Su 08:00-17:00", "2026-12-08T10:00", None),
    ("", "2026-12-08T10:00", None),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_open_now_in_vietnam_time():
    program = (
        f"const f = require({json.dumps(str(SCRIPT))});"
        f"const cases = {json.dumps(CASES, ensure_ascii=False)};"
        "console.log(JSON.stringify(cases.map(([raw, when]) => f(raw, new Date(when + '+07:00')))));"
    )
    out = subprocess.run(["node", "-e", program], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(out.stdout) == [expected for _, _, expected in CASES]
