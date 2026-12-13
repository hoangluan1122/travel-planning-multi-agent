# Phân quyền trong TravelMate: RBAC, ABAC, ReBAC và PBAC

Các quyết định phân quyền ở mục 4 đi qua **một hàm**: `authorize(subject, action, resource)` trong
[`travelmate/app/trust/policy.py`](../../travelmate/app/trust/policy.py) (phần chưa chuyển ghi rõ ở cuối mục 4). Quy tắc không viết rải rác trong các
route mà nằm trong một file dữ liệu: [`travelmate/app/trust/policies.json`](../../travelmate/app/trust/policies.json).

## 1. Bốn mô hình, một bộ máy

| Mô hình | Ý tưởng | Trong TravelMate |
|---|---|---|
| **PBAC** (Policy-Based) | Quy tắc là **dữ liệu**, tách khỏi code; một bộ máy đánh giá | `policies.json`: 10 quy tắc, mỗi quy tắc ghi mô hình, hiệu lực (allow/deny), hành động, điều kiện và lý do |
| **RBAC** (Role-Based) | Quyền theo **vai trò** | `user`, `admin`, `operator` (token vận hành), `anonymous`. Chỉ admin vào trang quản trị, không bị giới hạn lượt AI, xem được địa điểm đã ẩn |
| **ABAC** (Attribute-Based) | Quyền theo **thuộc tính** của người, tài nguyên, thời điểm | Tài khoản bị khoá thì bị chặn mọi việc; chuyến đi **đã kết thúc** thì chỉ chủ được sửa; một chuyến đi chia sẻ tối đa **10 người** |
| **ReBAC** (Relationship-Based) | Quyền theo **quan hệ** giữa người và tài nguyên | Với một chuyến đi: **chủ** (mọi quyền), **người cùng sửa** (xem, sửa), **người chỉ xem** (xem). Admin **không** có quan hệ nên không xem được chuyến đi riêng của người khác |

## 2. Cách quyết định

```mermaid
flowchart LR
  R["Yêu cầu<br/>(người, hành động, tài nguyên)"] --> M["Lọc các quy tắc khớp<br/>(hành động, loại tài nguyên, điều kiện)"]
  M --> D{"Có quy tắc deny?"}
  D -->|"có"| X["Từ chối<br/>(ghi log tên quy tắc)"]
  D -->|"không"| A{"Có quy tắc allow?"}
  A -->|"có"| OK["Cho phép"]
  A -->|"không"| X
```

- **Deny thắng allow**: ví dụ admin bị khoá vẫn bị chặn, dù có quy tắc cho admin.
- **Mặc định là từ chối**: hành động mới chưa có quy tắc thì không ai làm được, cho đến khi thêm quy tắc.
- **File chính sách được kiểm tra khi khởi động**: `create_app()` gọi `load_policies()` trước mọi thứ khác; gõ
  sai tên điều kiện (ví dụ `rol:admin`) thì ứng dụng dừng ngay, không lặng lẽ cho phép hay chặn sai.
- **Không làm lộ dữ liệu**: người không có quan hệ với chuyến đi nhận **404** (không biết chuyến đi có tồn
  tại); người được xem nhưng không được sửa thì nhận **403**.
- Mỗi lần từ chối được ghi log: `authz outcome=deny action=trip:edit resource=trip role=user policy=...`.

## 3. Bảng quyền trên một chuyến đi

| Hành động | Chủ | Cùng sửa | Chỉ xem | Người lạ | Admin |
|---|:-:|:-:|:-:|:-:|:-:|
| `trip:read` xem | ✓ | ✓ | ✓ | 404 | 404 |
| `trip:edit` sửa lịch, đổi tên | ✓ | ✓ (403 nếu chuyến đi đã kết thúc) | 403 | 404 | 404 |
| `trip:share` mời, bỏ mời | ✓ (403 khi đủ 10 người) | 403 | 403 | 404 | 404 |
| `trip:delete` xoá | ✓ | 403 | 403 | 404 | 404 |
| `trip:leave` tự rời | — | ✓ | ✓ | 404 | 404 |

## 4. Chỗ dùng trong code

| Chỗ | Hành động | Trước đây |
|---|---|---|
| Trang quản trị (`admin_user` trong `app/trust/accounts.py`) | `admin:access` | `if user["role"] != "admin"` |
| Hạn mức AI (`quota_owner` trong `app/api/deps.py`, `/api/v1/me/usage`): người dùng theo vai trò, token vận hành qua `OPERATOR` | `ai:unlimited` | `user["role"] == "admin"` ở hai nơi; token vận hành bỏ qua bằng `if` |
| Trang địa điểm đã ẩn (`/api/v1/places/{id}`) | `place:read_hidden` | điều kiện trong câu SQL của `store.place` |
| Chuyến đi: xem, sửa, xoá, chia sẻ, rời (`trip_guard`) | `trip:*` | `WHERE user_id = ?`: chỉ có chủ, không chia sẻ được |

Hàm `store.trip(owner_id, trip_id)` vẫn lọc `WHERE user_id = ?`, nhưng route chuyến đi truyền vào chủ **của
chuyến đi** (lấy từ `trip_access`) để người được chia sẻ đọc được. Vì vậy với chuyến đi, `trip_guard` là lớp
kiểm tra duy nhất; mọi route `/me/trips/{id}...` đều gọi nó (test API ở mục 7 kiểm điều này).

Tài khoản bị khoá: chặn trước tiên ở tầng phiên (đăng nhập bị từ chối, phiên cũ không còn được nhận vì
`user_for_token` chỉ lấy tài khoản `active`). Quy tắc `locked-account` là lớp thứ hai, có test ở mức bộ máy.

Chưa chuyển sang bộ máy chính sách (vẫn đúng, nhưng kiểm tra bằng điều kiện `user_id` trong SQL): chat đã lưu,
yêu thích, đánh giá và báo cáo đánh giá của mình. Các tài nguyên này chỉ có quan hệ "chủ sở hữu" và không chia
sẻ được. Ẩn địa điểm khỏi kết quả tìm kiếm (`HidingProvider`) cũng là bộ lọc dữ liệu, không phải quyết định
phân quyền.

Giới hạn đã biết (chưa sửa, ghi lại cho đúng):
- `trip_ended` so với ngày của máy chủ (`date.today()`), không theo giờ Việt Nam: lệch tối đa vài giờ quanh nửa đêm.
- Khi chuyến đi đã đủ 10 người, chủ cũng không đổi được vai trò của một người đang có (cùng hành động
  `trip:share`); phải bỏ mời rồi mời lại.

## 5. Chia sẻ chuyến đi (tính năng minh hoạ ReBAC)

- Trang **Chuyến đi của tôi** → nút **Chia sẻ** → nhập email đã đăng ký, chọn **Chỉ xem** hoặc **Cùng sửa**.
- Người được mời thấy chuyến đi trong danh sách với nhãn "An chia sẻ · chỉ xem" và nút **Rời chuyến đi**.
  Người chỉ xem không thấy nút sửa; nếu cố gọi API thì nhận 403.
- API: `GET/POST /api/v1/me/trips/{id}/shares`, `DELETE /api/v1/me/trips/{id}/shares/{user_id}`.
  Bảng mới `trip_shares(trip_id, user_id, role)`; mỗi lần mời và bỏ mời được ghi vào nhật ký `audit`.

## 6. Thêm một quy tắc

Ví dụ: "người chỉ xem không được xem chi phí". Thêm vào `policies.json`:

```json
{"id": "viewer-no-budget", "model": "ReBAC", "effect": "deny", "resource": "trip",
 "actions": ["trip:read_budget"], "when": ["shared:viewer"], "why": "Chi phí là việc riêng của chủ chuyến đi."}
```

rồi gọi `require(Subject.of(user), "trip:read_budget", resource)` ở route trả chi phí. Điều kiện mới (ví dụ
theo giờ trong ngày) thêm một dòng vào `CONDITIONS` trong `policy.py`.

## 7. Kiểm thử

[`travelmate/tests/test_authorization.py`](../../travelmate/tests/test_authorization.py): 17 test chạy trên
máy (14 ở mức bộ máy và nối dây, 3 test API trên SQLite), cộng 3 test API chạy lại trên PostgreSQL ở CI:

- **PBAC**: mọi quy tắc khai đúng mô hình và điều kiện; file sai thì `create_app()` dừng; mặc định từ chối;
  deny thắng allow; bỏ quy tắc `operator-ai` khỏi file thì token vận hành nhận 403 (chứng minh không còn `if` riêng).
- **RBAC**: trang quản trị, lượt AI không giới hạn, địa điểm ẩn theo vai trò.
- **ABAC**: tài khoản khoá bị chặn kể cả khi là admin; chuyến đi đã kết thúc; giới hạn 10 người.
- **ReBAC**: bảng quyền ở mục 3 cho chủ, người cùng sửa, người chỉ xem, người lạ, admin.
- **API test**: toàn bộ luồng chia sẻ qua HTTP (404 trước khi được mời, 403 khi chỉ xem, đổi vai trò, tự rời);
  lỗi nhập (email chưa đăng ký, mời chính mình, vai trò không hợp lệ); trang quản trị 401/403/200.
