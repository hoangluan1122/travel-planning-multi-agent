---
name: verify
description: Build, run and test TravelMate end to end to confirm a change really works (FastAPI + web UI + agents). Use after changing anything under travelmate/ or deploy/, before saying a fix is done, before a commit or PR, or when asked to run, check or screenshot the app.
---

# Kiểm tra TravelMate

Mọi lệnh chạy trong `travelmate/`. Không cần khoá API: chế độ demo dùng dữ liệu giả lập có nhãn.

## 1. Cài đặt (một lần, hoặc khi `uv.lock` đổi)

```bash
uv sync --frozen --all-extras
```

Thiếu extra `browser` thì test giao diện bị **bỏ qua** chứ không báo lỗi. Máy không có Edge/Chrome:
`uv run --no-sync playwright install chromium`.

## 2. Luôn chạy

```bash
uv run --no-sync ruff check .
uv run --no-sync pytest -q -rs
uv run --no-sync python ../.claude/skills/verify/smoke.py
```

- `pytest`: khoảng 1 phút. Khi đang sửa, chạy file test liên quan trước; trước khi báo xong thì chạy hết.
- `smoke.py`: khoảng 20 giây. Mở app trên cổng trống với SQLite tạm, đi luồng đăng ký → tạo chuyến → xem ngày →
  sửa → chat trên trình duyệt thật, thử các quy tắc truy cập qua HTTP, rồi in thư mục ảnh chụp (1280px và 390px).
  Script bỏ qua `.env`, nên không đụng tới database hay hạn mức Gemini thật.

**Mở ảnh chụp ra xem** khi sửa giao diện. Script chỉ biết trang có lỗi JS hoặc bị tràn ngang, không biết trang xấu.

## 3. Thêm theo phần đã sửa

| Sửa ở | Chạy hoặc làm thêm |
|---|---|
| `app/memory/`, `app/trust/`, câu SQL | Test PostgreSQL (mục 4) |
| `app/trust/policies.json`, quyền chuyến đi | `pytest tests/test_authorization.py` và đối chiếu bảng ở `docs/bao-mat/phan-quyen.md` |
| `app/agents/`, `app/core/llm/` | Test của agent đó, **và** test đường dự phòng khi LLM lỗi (`test_failures.py`, `test_rule_scheduler.py`) |
| `app/tools/places/` | `pytest tests/test_place*.py tests/test_*places.py tests/test_locality_regressions.py` |
| `app/protocols/` | `pytest tests/test_mcp_a2a.py` |
| `frontend/` | `smoke.py --serve`, tự bấm qua màn đã sửa ở cả hai cỡ màn hình |
| `Dockerfile`, `deploy/`, thư viện | `docker build -t travelmate:ci .` rồi gọi `/health`, như job `docker` trong `.github/workflows/ci.yml` |

`smoke.py --serve` giữ máy chủ chạy và in địa chỉ, tài khoản admin và thành viên dùng thử.

## 4. Test PostgreSQL

Không đặt biến này thì các test PostgreSQL bị bỏ qua. **Mỗi test xoá sạch bảng của database được trỏ tới**: chỉ
dùng database tạo riêng cho test, không bao giờ dùng giá trị `TRAVELMATE_DATABASE_URL` trong `.env`.

```bash
docker run -d --rm --name tm-test-pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=travelmate_test -p 127.0.0.1:55432:5432 postgres:17
TRAVELMATE_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/travelmate_test uv run --no-sync pytest -q -rs tests/test_accounts.py tests/test_authorization.py
docker stop tm-test-pg
```

PowerShell: đặt `$env:TRAVELMATE_TEST_DATABASE_URL = "…"` ở một dòng riêng trước lệnh `uv run`.

## 5. Sửa lỗi thì chứng minh đã sửa

1. Viết test tái hiện lỗi và thấy nó **đỏ** trên code cũ.
2. Sửa, thấy nó xanh, rồi chạy lại mục 2.
3. Thử các trường hợp biên: tên có và không dấu, chuyến 1 ngày và 14 ngày, nguồn dữ liệu lỗi, khách chưa đăng
   nhập, người được chia sẻ chỉ xem.

## 6. Điều chế độ demo không chứng minh được

Demo không gọi Gemini, OpenStreetMap, Open-Meteo hay OSRM. Nếu sửa prompt hoặc cách đọc nguồn thật, nói rõ là chưa
kiểm tra với dữ liệu thật. Chạy live tốn hạn mức Gemini, nên hỏi chủ dự án trước.

`tests/frontend-smoke.cjs` và `tests/place-ui-regression.cjs` là script cũ, đường dẫn trình duyệt gắn với một máy;
dùng `smoke.py` và `tests/test_ui_e2e.py` thay thế.

## Báo kết quả

Ghi số test qua, trượt, **bỏ qua** (và vì sao), kết quả `smoke.py`, và phần chưa kiểm tra được.
