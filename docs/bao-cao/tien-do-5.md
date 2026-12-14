# Báo cáo tiến độ lần 5: CI/CD, kiểm thử, phân quyền

Buổi báo cáo: 13h30 ngày 14/12/2026, phòng 408.A1. Số liệu đo ngày 14/12/2026 trên commit `main` mới nhất.
Mỗi mục có bằng chứng xem được trên GitHub, hoặc chạy lại được ngay tại chỗ.

| Nội dung | Kết quả |
|---|---|
| 1. Quy trình CI/CD | Mọi thay đổi đi qua PR có CI. Gần 1 tháng (14/11–14/12): **53 lần CI đạt, 1 lần CI chặn lỗi**, 20 PR đã merge, 30/30 lần kiểm tra trang thật đạt |
| 2. Unit test, API test | **914 test đạt, 0 lỗi** trong 59 file; 27 file test gọi API; chạy trên SQLite và PostgreSQL 17 |
| 3. Phân quyền | Đủ 4 mô hình RBAC, ABAC, ReBAC, PBAC trong một bộ máy chính sách; 17 test phân quyền |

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
| CI | `.github/workflows/ci.yml` | Job *Lint and tests* (khoảng 2 phút): `ruff`; toàn bộ test trên **SQLite và PostgreSQL 17** (Postgres tạm trên GitHub); test giao diện bằng trình duyệt thật (Playwright). Job *Docker image* (khoảng 40 giây): build image rồi chạy thử, gọi `/health` và trang chủ |
| CD lên AWS | `.github/workflows/image.yml`, `deploy/aws/` | Chỉ chạy khi CI trên `main` đạt: đẩy `ghcr.io/.../travelmate:latest`; máy EC2 có timer kéo image mỗi 5 phút, Caddy lo HTTPS |
| CD lên Render | `render.yaml` | `autoDeployTrigger: checksPass`: Render chỉ deploy commit đã qua CI |
| Kiểm tra sau deploy | `.github/workflows/live-check.yml`, `scripts/check_live_site.py` | Gọi trang thật: cấu hình, các trang, API phải đăng nhập, thời tiết, nguồn địa điểm; tuỳ chọn tạo một lịch trình thật bằng Gemini |
| Bảo vệ nhánh | GitHub | **Chưa bật** (GitHub API trả "Branch not protected" ngày 14/12). Quy trình hiện tại là mọi thay đổi đi qua PR có CI xanh, nhưng GitHub chưa chặn đẩy thẳng lên `main`. Việc cần làm: *Settings → Branches*, bắt buộc PR và CI đạt |

**Số liệu 14/11–14/12/2026** (tab Actions):

| Workflow | Kết quả |
|---|---|
| CI | 53 đạt, 1 không đạt, 7 bị huỷ (bị lần chạy mới hơn trên cùng nhánh thay thế) |
| Image (đẩy lên GHCR) | 9 đạt, 1 bỏ qua (CI chưa đạt) |
| Live check | 30/30 đạt |

**Ví dụ CI chặn lỗi trước khi merge.** Ngày 24/11, PR chạy trang trên AWS dùng image `caddy:2.10-alpine`,
một tag không tồn tại. Job Docker báo `No such image` nên PR không được merge; sửa tag xong CI mới xanh.

**Ví dụ một vòng đầy đủ** (PR #51 và #52, ngày 13/12): CI của PR đạt → merge → CI trên `main` đạt (2 phút 12
giây) → Image đạt → trang Render và trang AWS chạy bản mới (kiểm bằng thông báo mới "Bạn cần đăng nhập để
dùng chức năng này.") → Live check đạt.

**Demo:** mở tab Actions của repo, chọn PR gần nhất: hai job *Lint and tests* và *Docker image* xanh. Sau khi
merge, *Image* chạy, rồi trang AWS và Render cập nhật cùng commit.

## 2. Unit test và API test

| | Số lượng | Ví dụ |
|---|---|---|
| Tổng | **914 đạt, 0 lỗi**, 26 bỏ qua có lý do (bản PostgreSQL khi máy không có Postgres; test cần trình duyệt Chromium). 940 test trong 59 file; `ruff` sạch. Trên CI, phần PostgreSQL cũng chạy | `cd travelmate && uv run pytest -q` |
| Unit test | phần lớn | xếp lịch, tối ưu quãng đường (`test_day_route.py`), giờ mở cửa, chi phí, tự kiểm tra lịch; đọc nguồn địa điểm và thời tiết bằng máy chủ giả (`httpx.MockTransport`) |
| API test | 27 file gọi API qua `fastapi.testclient.TestClient` | tài khoản (`test_accounts.py`), lập lịch chạy nền (`test_plan_jobs.py`), chat, phân quyền (`test_authorization.py`), thông báo lỗi (`test_error_messages.py`) |
| Chạy trên 2 cơ sở dữ liệu | mọi test tài khoản và phân quyền | fixture `env` chạy cả SQLite và PostgreSQL |
| Test giao diện | `test_ui_e2e.py` | mở trang bằng Chromium, bấm như người dùng |
| Agent AI | `test_chat.py`, `test_chat_answers.py`, `test_knowledge.py` | mô hình được thay bằng bản giả phát lại lời gọi công cụ, nên kiểm được agent mà không tốn lượt Gemini |

Test không gọi Internet và không tốn lượt Gemini: mọi nguồn ngoài đều được thay bằng bản giả.

**Test tay bổ sung cho test tự động.** Đợt test tay ngày 10/12 tìm ra 7 lỗi. Lỗi nặng nhất: trang địa điểm
thật trả 404, vì ID thật có dạng `osm:node/123`, mà test tự động chỉ dùng ID giả `osm:1` nên không bắt được.
Đã sửa trong PR #52:

- Test giờ dùng ID đúng dạng thật, và có thêm test gửi ID đã mã hoá như trình duyệt gửi.
- Khi bỏ bản sửa đi thì 6 test hỏng, tức là test bắt được đúng lỗi này.
- Thông báo lỗi nhập liệu tiếng Anh ("budget_vnd: Input should be greater than 0") giờ là tiếng Việt, có test
  riêng trong `test_error_messages.py`.

## 3. Phân quyền RBAC / ABAC / ReBAC / PBAC

Chi tiết: [`docs/bao-mat/phan-quyen.md`](../bao-mat/phan-quyen.md). Tóm tắt:

- **PBAC**: quy tắc nằm trong `app/trust/policies.json` (10 quy tắc), một hàm `authorize()` quyết định;
  deny thắng allow, mặc định từ chối. File quy tắc sai thì `create_app()` dừng ngay (đã kiểm chứng bằng test).
  Chat đã lưu, yêu thích, đánh giá chưa chuyển vào bộ máy này: vẫn chỉ chủ sở hữu mới dùng được, nhưng kiểm
  tra bằng điều kiện trong câu SQL.
- **RBAC**: vai trò `user` / `admin` / `operator` quyết định ai vào được trang quản trị, ai được lượt AI không
  giới hạn (cả token vận hành cũng phải hỏi `authorize()`), ai xem được địa điểm đã ẩn.
- **ABAC**: tài khoản bị khoá, chuyến đi đã kết thúc, giới hạn 10 người được chia sẻ.
- **ReBAC**: chia sẻ chuyến đi cho bạn đồng hành với quan hệ *chủ / cùng sửa / chỉ xem*.

Đợt test tay ngày 10/12 kiểm lại trên trang thật và không thấy lỗi phân quyền:

- Người dùng thường vào trang quản trị bị 403, khách bị 401.
- Không đụng được chuyến đi của người khác (404).
- Khoá tài khoản thì phiên đăng nhập bị cắt ngay; đổi vai trò có hiệu lực ngay.
- Nhật ký kiểm toán ghi đủ.

**Demo (khoảng 2 phút):**
1. Tài khoản An mở **Chuyến đi của tôi** → **Chia sẻ** → mời `binh@...` với quyền *Chỉ xem*.
2. Tài khoản Bình thấy chuyến đi có nhãn "An chia sẻ · chỉ xem", chỉ có nút **Mở** và **Rời chuyến đi**.
3. Bình gọi thẳng API sửa chuyến đi → **403**; tài khoản thứ ba gọi → **404**.
4. An đổi quyền của Bình thành *Cùng sửa* → Bình đổi tên chuyến đi được.
5. Chạy `uv run pytest tests/test_authorization.py -v`: 17 test đạt trên máy (3 bản PostgreSQL bỏ qua, chạy ở
   CI); mỗi test ghi rõ nó kiểm mô hình nào.

## Việc còn lại

- Bật bảo vệ nhánh `main` trên GitHub (bắt buộc PR, bắt buộc CI đạt).
- Chuyển chat đã lưu, yêu thích và đánh giá sang `authorize()`.
- AWS: điền tên và email người vận hành; xem lại cấu hình máy, vì tạo lịch thật trên AWS mất khoảng 110 giây,
  còn trên Render khoảng 57 giây.
- Gemini gói miễn phí hay báo hết lượt (429): khi đó lịch trình vẫn được tạo, nhưng xếp theo quy tắc thay vì
  dùng mô hình.
