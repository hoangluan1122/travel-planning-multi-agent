# Nguyên tắc thiết kế

Áp dụng cho trang chính `travelmate/frontend/travelmate-v2/`. Trang này viết bằng HTML, CSS và JavaScript thuần, không
có bước build. Nguyên tắc sản phẩm: [PRODUCT.md](PRODUCT.md).

> Bản nháp rút ra từ giao diện hiện có. Giá trị chính xác luôn nằm trong CSS; tài liệu này nói **vì sao** và **khi nào**.

## Cảm giác chung

"Biển xanh": thoáng, dịu, đáng tin. Nền cát, thẻ trắng, một màu nhấn chính. Nội dung chuyến đi nổi bật hơn trang trí.

## Nguyên tắc

1. **Mỗi màn một việc chính.** Một nút đậm (`.button.dark`) cho việc đó; các việc còn lại dùng `.button.outline`.
2. **Trạng thái phải trung thực.** Dữ liệu demo, ước tính, xếp bằng luật, đường chim bay hay nguồn lỗi đều có nhãn thấy
   được ngay cạnh dữ liệu, không giấu trong chú thích.
3. **Không bao giờ có màn trắng.** Mỗi màn có đủ bốn trạng thái: đang tải, trống, lỗi, có dữ liệu. Trống và lỗi luôn kèm
   việc làm tiếp theo. Việc lâu thì hiện bước đang chạy thật, không dùng thanh tiến độ giả.
4. **Điện thoại ngang hàng máy tính.** Không cuộn ngang ở 390px; vùng bấm chính cao ít nhất 44px.
5. **Ai cũng dùng được.** Chữ đạt WCAG AA, dùng được bằng bàn phím và luôn thấy focus, không chỉ dựa vào màu để báo trạng thái.
6. **Chuyển động chỉ để định hướng.** Nhẹ, ngắn, tắt khi người dùng bật `prefers-reduced-motion`. Khu quản trị không có
   hiệu ứng nhấc hay hiện dần.

## Dùng gì

| Việc | Dùng | Đừng |
|---|---|---|
| Màu | Biến trong `theme.css`: `--teal` hành động, `--ink`/`--muted` chữ, `--sand` nền | Viết mã màu mới trong component |
| Trạng thái | `--green-*` đạt, `--amber-*` cần chú ý, `--red-*` lỗi | Dùng coral làm màu lỗi |
| Chữ trên nền sáng màu coral | `--coral-ink` | `--coral` (không đủ tương phản) |
| Font | Be Vietnam Pro 400 và 600, có sẵn trong `assets/` | Font tải từ ngoài |
| Bo góc, bóng, nhịp chuyển động | Biến `--ds-*` trong `system.css` | Con số tuỳ ý |
| Biểu tượng | `<svg class="tm-i"><use href="#i-…">` trong `index.html` | Emoji, thư viện icon |
| Hỏi lại, nhập nhanh | Hộp thoại `.tm-dialog` | `alert`, `confirm`, `prompt` |

`system.css` nạp sau cùng và là nơi đặt style chung cho các màn trong; trang chủ có `home.css` riêng. Thêm vào đúng file
đó thay vì tạo file CSS mới.

## Câu chữ

- Gọi người dùng là "bạn", câu ngắn, viết hoa chữ đầu câu.
- Nút là động từ: "Tạo chuyến đi", "Lưu vào tài khoản".
- Lỗi: chuyện gì xảy ra, rồi làm gì tiếp. Không đổ lỗi cho người dùng.
- Tiền viết `5.000.000 ₫`, ngày `27/12`; khoảng giá ghi cả hai đầu.

## Trước khi xong

Chạy skill [`verify`](../.claude/skills/verify/SKILL.md), rồi mở ảnh chụp 1280px và 390px của màn đã sửa. Thử với tên dài,
dữ liệu trống và khi API lỗi.
