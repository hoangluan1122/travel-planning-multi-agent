# Nguyên tắc bảo mật và mô hình đe doạ

Tài liệu này cho biết cần bảo vệ gì, trước ai, và mức nào là đủ. Bảng quyền chi tiết: [phan-quyen.md](bao-mat/phan-quyen.md).

> Repo công khai: không ghi lỗ hổng chưa vá, khoá hay địa chỉ nội bộ vào đây. Lỗ hổng thì báo riêng cho chủ dự án.

## Bối cảnh

Ứng dụng web công khai, quy mô nhỏ, một tiến trình, chạy sau proxy HTTPS (Caddy trên AWS, Render dự phòng). Không giữ
thẻ thanh toán hay giấy tờ tuỳ thân.

## Cần bảo vệ, theo thứ tự

1. **Tài khoản:** mật khẩu, phiên đăng nhập, link đặt lại mật khẩu.
2. **Chuyến đi và chat riêng:** cho biết ai đi đâu, khi nào vắng nhà.
3. **Khoá máy chủ:** khoá Gemini, token vận hành, chuỗi kết nối database, mật khẩu SMTP.
4. **Hạn mức AI** và lượt gọi các nguồn miễn phí.
5. **Độ tin cậy của nội dung:** đánh giá, giá, ghi chú của admin.

## Ranh giới tin cậy

| Đầu vào | Mức tin | Vì vậy |
|---|---|---|
| Yêu cầu từ trình duyệt, A2A, MCP qua HTTP | Không tin | Kiểm tra bằng Pydantic, có giới hạn độ dài; kiểm quyền ở máy chủ |
| Ghi chú chuyến đi, tin nhắn chat, đánh giá | Không tin, kể cả với LLM | Với LLM là **dữ liệu, không phải lệnh**; escape khi hiển thị |
| OpenStreetMap, Wikipedia, Wikivoyage, trang web | Không tin (ai cũng sửa được) | Như trên |
| Kết quả của LLM | Không tin | Chỉ nhận qua công cụ nộp có kiểm tra bằng code |
| `.env`, `policies.json`, `app/data/` | Tin | Chỉ đổi qua người vận hành hoặc PR |

## Kẻ tấn công được tính đến

- Người lạ dò mật khẩu, dò email, hoặc dùng chùa hạn mức AI.
- Người dùng thường thử đọc hay sửa dữ liệu của người khác, hoặc tự lên admin.
- Trang web khác lợi dụng phiên đăng nhập (CSRF), hoặc nội dung chứa mã độc (XSS).
- Văn bản cài lệnh để lái LLM (prompt injection).

**Ngoài phạm vi:** người đã chiếm được máy chủ hoặc tài khoản AWS/GitHub, tấn công DDoS lớn, máy của người dùng đã nhiễm mã độc.

## Nguyên tắc

1. **Mặc định từ chối.** Quyền mới thêm vào `policies.json`, không viết `if role == …` trong route. Route chuyến đi nào
   cũng gọi `trip_guard`.
2. **Không lộ sự tồn tại.** Tài nguyên của người khác trả 404. Đăng nhập sai và quên mật khẩu không cho biết email có tài khoản.
3. **Không ghi log bí mật hay nội dung người dùng.** Log ghi loại lỗi, không ghi prompt, khoá hay URL có khoá. Ngoại lệ
   duy nhất: chưa cấu hình SMTP thì link đặt lại nằm trong log, nên trang thật cần có SMTP.
4. **Cookie phiên là `HttpOnly`, `SameSite=Strict`,** `Secure` khi chạy HTTPS; thao tác ghi phải có `X-Requested-With: travelmate`.
   Không đưa token vào `localStorage`. Không bật CORS nếu chưa xem lại phần này.
5. **SQL luôn dùng tham số;** HTML luôn qua `esc()`. Script ngoài phải ghim phiên bản và có `integrity`.
6. **LLM không có quyền gì riêng.** Agent không nhận khoá, token hay dữ liệu của người dùng khác, và không có công cụ
   xoá, gửi email hay đổi quyền. Prompt injection thành công thì tệ nhất cũng chỉ là câu trả lời sai cho chính người đó.
7. **Máy chủ không gọi URL do người dùng đưa vào.** Địa chỉ nguồn dữ liệu nằm trong code hoặc cấu hình.
8. **Chế độ live bắt buộc có token vận hành.** Không có token thì API mở cho khách, chỉ dùng cho demo ở máy.

## Mức hợp lý, để khỏi quá tay

Chấp nhận được, không cần thêm lớp bảo vệ nếu không có lý do mới:

- `/health`, `/api/v1/site`, `/api/v1/destinations` và Agent Card là công khai, không chứa bí mật.
- Demo ở máy không cần đăng nhập.
- Tài khoản và mật khẩu trong `tests/` và `smoke.py` là giả, chỉ sống trong database tạm.

## Cần chủ dự án xem kỹ

Thay đổi ở `app/trust/`, `policies.json`, cookie và phiên, hạn mức AI, header của proxy, `deploy/`, workflow GitHub,
hoặc khi thêm công cụ mới cho LLM.
