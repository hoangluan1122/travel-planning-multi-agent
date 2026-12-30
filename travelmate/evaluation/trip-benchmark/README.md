# Bộ đánh giá lập lịch: 50 chuyến đi

Bộ này đo chất lượng lịch trình bằng số liệu, để đưa vào chương Thực nghiệm. Nó khác với test thường: test chứng minh code chạy đúng, còn bộ này đo xem lịch có tốt không.

## Phương pháp
- **Dữ liệu** ([cases.json](cases.json)): 50 yêu cầu cố định, chia cho 10 điểm đến, mỗi nơi 5 yêu cầu.
  - Điểm đến: Hà Nội, Huế, Đà Nẵng, Hội An, Đà Lạt, Nha Trang, TP. Hồ Chí Minh, Hạ Long, Sa Pa, Cần Thơ.
  - Mỗi yêu cầu có 1–4 ngày, 1–6 người và mức chi tiết kiệm, vừa hoặc cao.
  - Sở thích gồm loại cụ thể (biển, chùa, cà phê, chay…) và chủ đề chung (lịch sử, thiên nhiên).
  - 9 yêu cầu có loại bị loại trừ, ví dụ "bỏ bảo tàng".
  - 6 yêu cầu tự nêu ngân sách, phần lớn cố ý rất chặt. Các yêu cầu khác dùng mức mặc định mà trợ lý tự tính.
- **Chạy:** gọi đúng hệ thống đang chạy thật, gồm luồng lập lịch đa tác tử, Gemini và nguồn bản đồ OSM. Ngày đi là 14 ngày sau hôm chạy.
- **Chấm:** bộ chấm độc lập ([trip_benchmark.py](../../app/evaluation/trip_benchmark.py)), không dùng phần tự kiểm tra của hệ thống. Cách đo theo bài báo TravelPlanner (Xie và cộng sự, 2024):
  - *micro*: tỉ lệ ràng buộc đạt trên tổng số ràng buộc;
  - *macro*: tỉ lệ chuyến đạt mọi ràng buộc;
  - *final pass rate*: tỉ lệ chuyến đạt cả hai nhóm ràng buộc.

| Nhóm | Ràng buộc |
|---|---|
| Thường thức | Không bịa địa điểm (mọi điểm phải có trong danh sách tìm được); đủ 3 bữa mỗi ngày đúng khung giờ (sáng 06:00–09:30, trưa 10:30–14:00, tối 17:30–21:00); không lặp quán ăn; không lặp điểm tham quan/cà phê; không trùng giờ; mọi hoạt động trong khung 06:00–22:30 |
| Của người dùng | Vượt ngân sách thì phải báo; mỗi sở thích được xếp vào lịch hoặc được báo rõ là điểm đến không có; không xếp loại đã bỏ |

Sở thích chung như "lịch sử" hay "thiên nhiên" được khớp theo loại địa điểm của nguồn bản đồ. Ví dụ Lăng Tự Đức có loại `tomb`, nên tính là lịch sử.

Lần chạy đầu, bộ chấm chỉ tìm chữ trong tên địa điểm, nên chấm trượt 9 chuyến dù lịch có điểm phù hợp. Kết quả lần đó là 82%. Lỗi nằm ở bộ chấm, không ở hệ thống. Kết quả dưới đây là lần chạy lại toàn bộ sau khi sửa bộ chấm.

## Kết quả (chạy thật ngày 31/12/2026)
| Chỉ số | Kết quả |
|---|---|
| Số chuyến | 50 |
| Tỉ lệ trả được lịch (delivery rate) | 100% |
| Ràng buộc thường thức, micro / macro | 100% / 98% |
| Ràng buộc của người dùng, micro / macro | 100% / 100% |
| **Đạt hoàn toàn (final pass rate)** | **98%** |
| Lịch có địa điểm bịa | 0 |
| Sở thích được xếp vào lịch | 93% |
| Trong ngân sách | 90% |
| Địa điểm có tên tiếng Việt | 77% |
| Quãng đường trung bình mỗi ngày (đường thẳng) | 9.8 km |
| Thời gian lập lịch p50 / p95 | 25.9 s / 46.3 s |
| Số lần gọi LLM trung bình | 3.0 |
| Xếp lịch bởi LLM / luật dự phòng | 50 / 0 |

| Ràng buộc | Tỉ lệ đạt |
|---|---|
| Không bịa địa điểm | 100% |
| Đủ 3 bữa mỗi ngày, đúng khung giờ | 100% |
| Không lặp quán ăn | 100% |
| Không lặp điểm tham quan/cà phê | 98% |
| Không trùng giờ | 100% |
| Trong khung 06:00-22:30 | 100% |
| Vượt ngân sách thì có báo | 100% |
| Sở thích được xếp hoặc báo rõ | 100% |
| Không xếp loại đã bỏ | 100% |

**Ghi chú:**
- **Chuyến trượt duy nhất** là số 44 (Sa Pa, 4 ngày): lặp lại một điểm tham quan. Dữ liệu bản đồ ở Sa Pa ít, không đủ điểm khác nhau cho 4 ngày.
- **5 chuyến vượt ngân sách**, hệ thống đều báo:
  - 4 chuyến cố ý đặt ngân sách chặt: số 14, 24, 35, 49;
  - chuyến 39 (Hạ Long, mức cao) vượt mức ngân sách mặc định.
- **Tên tiếng Việt 77%:** phần còn lại chủ yếu là tên thương hiệu quán ăn và nơi ở mà nguồn ghi bằng tiếng Anh.
- **Quãng đường** là tổng khoảng cách đường thẳng giữa các điểm liên tiếp, chưa phải đường đi thật.
- **Một lần chạy** chỉ cho một mẫu: kết quả LLM và nguồn bản đồ có thể khác giữa các lần chạy.

## Chạy lại
```
python -m app.evaluation.trip_benchmark evaluation/trip-benchmark/cases.json evaluation/trip-benchmark/results.json
python -m app.evaluation.trip_benchmark evaluation/trip-benchmark/cases.json evaluation/trip-benchmark/results.json --rescore
```
- Lệnh đầu cần `TRAVELMATE_MODE=live` và khoá Gemini trong `.env`. Nó bỏ qua các chuyến đã có trong file kết quả, nên dừng giữa chừng vẫn chạy tiếp được.
- Lệnh `--rescore` chấm lại các lịch đã lưu trong `results.json` mà không lập lịch lại, dùng khi sửa bộ chấm.
