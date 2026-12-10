# Báo cáo tiến độ lần 5: CI/CD, kiểm thử, phân quyền

Ngày báo cáo: 14/12/2026. Mỗi mục có bằng chứng xem được trên GitHub hoặc chạy lại ngay tại chỗ.

## 1. Quy trình CI/CD

```mermaid
flowchart LR
  PR["Pull request"] --> CI["CI<br/>lint + test + Docker"]
  CI -->|"đạt"| M["Merge vào main"]
  M --> CI2["CI chạy lại trên main"]
  CI2 -->|"đạt"| IMG["Image: đẩy lên GHCR"]
  CI2 -->|"đạt"| RD["Render tự deploy<br/>(trang dự phòng)"]
  IMG --> AWS["AWS EC2 kéo image mới<br/>mỗi 5 phút (trang chính)"]
  AWS --> LC["Live check<br/>kiểm tra trang thật"]
  RD --> LC
```

| Bước | File | Làm gì |
|---|---|---|
| CI | `.github/workflows/ci.yml` | `ruff` (lint); toàn bộ test trên **SQLite và PostgreSQL 17** (dịch vụ Postgres tạm trên GitHub); test giao diện bằng trình duyệt thật (Playwright); build image Docker rồi chạy thử, gọi `/health` và trang chủ |
| CD lên AWS | `.github/workflows/image.yml`, `deploy/aws/` | Chỉ chạy khi CI trên `main` đạt: đẩy `ghcr.io/.../travelmate:latest`; máy EC2 có timer kéo image mỗi 5 phút, Caddy lo HTTPS |
| CD lên Render | `render.yaml` | `autoDeployTrigger: checksPass`: Render chỉ deploy commit đã qua CI |
| Kiểm tra sau deploy | `.github/workflows/live-check.yml`, `scripts/check_live_site.py` | Gọi trang thật: cấu hình, các trang, API có khoá, thời tiết, nguồn địa điểm; tuỳ chọn tạo một lịch trình thật bằng Gemini |
| Bảo vệ nhánh | GitHub | **Chưa bật.** Quy trình hiện tại là mọi thay đổi đi qua PR có CI xanh, nhưng GitHub chưa chặn đẩy thẳng lên `main`. Nên bật *Settings → Branches* (bắt buộc PR, bắt buộc CI đạt) |

**Demo:** mở tab Actions của repo: PR gần nhất có hai bước *Lint and tests* và *Docker image* xanh; sau khi
merge, *Image* chạy, rồi trang AWS và Render cập nhật cùng commit.

## 2. Unit test và API test

| | Số lượng | Ví dụ |
|---|---|---|
| Tổng | **911 test đạt, 0 lỗi**, 29 bỏ qua có lý do (bản PostgreSQL khi máy không có Postgres; test cần trình duyệt Chromium), trong 59 file test; `ruff` sạch. Số đo ngày 10/12/2026 trên máy dev; CI chạy thêm phần PostgreSQL | `cd travelmate && uv run pytest -q` |
| Unit test | phần lớn | xếp lịch, tối ưu quãng đường (`test_day_route.py`), giờ mở cửa, chi phí, tự kiểm tra lịch, đọc nguồn địa điểm và thời tiết với máy chủ giả (`httpx.MockTransport`) |
| API test | 27 file gọi API qua `fastapi.testclient.TestClient` | tài khoản (`test_accounts.py`), lập lịch chạy nền (`test_plan_jobs.py`), chat, phân quyền (`test_authorization.py`) |
| Chạy trên 2 cơ sở dữ liệu | mọi test tài khoản và phân quyền | fixture `env` chạy cả SQLite và PostgreSQL |
| Test giao diện | `test_ui_e2e.py` | mở trang bằng Chromium, bấm như người dùng |

Test không gọi Internet và không tốn lượt Gemini: nguồn ngoài được thay bằng bản giả.

## 3. Phân quyền RBAC / ABAC / ReBAC / PBAC

Chi tiết: [`docs/bao-mat/phan-quyen.md`](../bao-mat/phan-quyen.md). Tóm tắt:

- **PBAC**: quy tắc nằm trong `app/trust/policies.json`, một hàm `authorize()` quyết định; deny thắng allow,
  mặc định từ chối, file sai thì `create_app()` dừng ngay (đã kiểm chứng bằng test). Chat đã lưu, yêu thích,
  đánh giá chưa chuyển vào bộ máy: vẫn chỉ chủ sở hữu, kiểm tra bằng điều kiện trong SQL.
- **RBAC**: `user` / `admin` / `operator` → trang quản trị, lượt AI không giới hạn (cả token vận hành cũng
  hỏi `authorize()`), xem địa điểm đã ẩn.
- **ABAC**: tài khoản bị khoá, chuyến đi đã kết thúc, giới hạn 10 người được chia sẻ.
- **ReBAC**: chia sẻ chuyến đi cho bạn đồng hành với quan hệ *chủ / cùng sửa / chỉ xem*.

**Demo (khoảng 2 phút):**
1. Tài khoản An mở **Chuyến đi của tôi** → **Chia sẻ** → mời `binh@...` với quyền *Chỉ xem*.
2. Tài khoản Bình thấy chuyến đi có nhãn "An chia sẻ · chỉ xem", chỉ có nút **Mở** và **Rời chuyến đi**.
3. Bình gọi thẳng API sửa chuyến đi → **403**; tài khoản thứ ba gọi → **404**.
4. An đổi quyền của Bình thành *Cùng sửa* → Bình đổi tên được.
5. Chạy `uv run pytest tests/test_authorization.py -v`: 17 test đạt trên máy (3 bản PostgreSQL bỏ qua, chạy ở CI), mỗi test ghi rõ mô hình nó kiểm.
