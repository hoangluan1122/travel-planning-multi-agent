# Nguyên tắc sản phẩm

Dùng file này để quyết định khi yêu cầu chưa nói rõ. Chức năng và quy tắc cụ thể nằm ở
[product-features.md](san-pham/product-features.md).

> Bản nháp rút ra từ code và tài liệu hiện có. Mục đánh dấu **(cần xác nhận)** là suy đoán, chủ dự án nên sửa.

## TravelMate làm gì

Giúp người Việt đi du lịch trong nước có một lịch trình từng ngày dùng được: địa điểm có thật, vừa ngân sách, hợp
thời tiết, sửa được theo ý mình.

**Người dùng chính (cần xác nhận):** người tự lên kế hoạch cho nhóm nhỏ, dùng điện thoại, không rành công nghệ.

## Nguyên tắc, theo thứ tự ưu tiên

Khi hai nguyên tắc mâu thuẫn, nguyên tắc đứng trước thắng.

1. **Thật hơn là đầy đủ.** Địa điểm, giá, giờ mở cửa phải có nguồn. Chưa biết thì ghi "chưa biết", không coi là 0,
   không đoán. AI không được bịa địa điểm hay con số.
2. **Luôn trả được thứ dùng được.** Gemini hoặc một nguồn phụ lỗi thì dùng cách dự phòng và báo rõ. Chỉ dừng khi
   thiếu phần bắt buộc là địa điểm, và nói lý do.
3. **Người dùng quyết định.** Gợi ý tiết kiệm, đổi lịch, thay địa điểm không bao giờ tự áp dụng. Tính thử trong chat
   không làm đổi lịch đã lưu.
4. **Không làm mất công của người dùng.** Đóng trang, đăng nhập giữa chừng hay tải lại không làm mất chuyến đi đang tạo.
5. **Nói tiếng Việt dễ hiểu.** Kể cả thông báo lỗi: chuyện gì xảy ra và làm gì tiếp. Không để lộ mã lỗi hay tên thư viện.
6. **Chạy được bằng nguồn miễn phí.** Tính năng mới không được bắt buộc dịch vụ trả tiền.

## Chọn AI hay code thường

Dùng code khi có luật rõ ràng: chi phí, thứ tự đường đi, kiểm tra lịch, phân quyền. Dùng LLM khi cần hiểu câu chữ hoặc
cân nhắc nhiều mong muốn. Mọi kết quả của LLM phải qua một bước kiểm tra bằng code, và có đường dự phòng không cần LLM.

## Không làm

- Bán vé, đặt phòng, thu tiền.
- Hứa chắc về giá, phòng trống hay giờ mở cửa.
- Cho admin xem chuyến đi riêng của người dùng.
- Du lịch nước ngoài **(cần xác nhận)**.

## Thế nào là tốt

| Chỉ số | Mức hiện tại | Mục tiêu |
|---|---|---|
| Thời gian tạo lịch 2–3 ngày | 25–40 giây ([README](../travelmate/README.md)) | **(cần xác nhận)** |
| Địa điểm trong lịch có nguồn | bắt buộc 100% | 100% |
| Lịch vẫn tạo được khi Gemini lỗi | có, xếp theo luật | giữ nguyên |
