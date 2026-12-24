# Tài liệu TravelMate

Tài liệu chia làm ba nhóm. Mới đọc lần đầu: xem [sản phẩm](san-pham/product-features.md) trước, rồi đến kiến trúc.

## Nguyên tắc: đọc trước khi thay đổi

| Tài liệu | Nói về |
|---|---|
| [PRODUCT.md](PRODUCT.md) | Nguyên tắc sản phẩm: ưu tiên gì khi phải chọn, và những gì không làm |
| [DESIGN.md](DESIGN.md) | Nguyên tắc giao diện: màu, chữ, trạng thái, điện thoại, câu chữ |
| [SECURITY.md](SECURITY.md) | Mô hình đe doạ: bảo vệ gì, trước ai, mức nào là đủ |

Kiểm tra một thay đổi: skill [`verify`](../.claude/skills/verify/SKILL.md) (Claude Code gọi bằng `/verify`).

## Kiến trúc: các pattern agent trong dự án (`kien-truc/`)

| Tài liệu | Nói về |
|---|---|
| [architecture.md](kien-truc/architecture.md) | **Đọc đầu tiên:** toàn bộ hệ thống, 8 thành phần của agent, vì sao chọn kiến trúc này, khi một phần lỗi thì sao |
| [knowledge.md](kien-truc/knowledge.md) | **Knowledge:** 5 nguồn kiến thức, ai dùng, tìm và kiểm tra ra sao, giới hạn |
| [multi-agent.md](kien-truc/multi-agent.md) | Trợ lý AI: lễ tân chuyển câu hỏi cho đúng chuyên gia (hand-off), Bài 08 |
| [planning-pattern.md](kien-truc/planning-pattern.md) | Lập lịch trình: AI chia việc, giao cho agent, tự lập lại kế hoạch, Bài 07 |
| [agentic-rag.md](kien-truc/agentic-rag.md) | Hướng dẫn viên trả lời có nguồn (Wikipedia, Wikivoyage, bảng giá vé), Bài 05 |
| [metacognition.md](kien-truc/metacognition.md) | Agent tự kiểm tra lịch trình và tự sửa, Bài 09 |
| [mcp-a2a.md](kien-truc/mcp-a2a.md) | Cho ứng dụng khác gọi TravelMate qua MCP và A2A, Bài 11 |
| [place-agent-standard.md](kien-truc/place-agent-standard.md) | Place Agent chấm theo chuẩn một agent đơn lẻ |

## Sản phẩm: chức năng và quy tắc (`san-pham/`)

| Tài liệu | Nói về |
|---|---|
| [product-features.md](san-pham/product-features.md) | Mọi màn hình, quy tắc nghiệp vụ (tài khoản, chuyến đi, chi phí, đánh giá), bảo mật, kiểm thử, giới hạn |

## Bảo mật (`bao-mat/`)

| Tài liệu | Nói về |
|---|---|
| [phan-quyen.md](bao-mat/phan-quyen.md) | Phân quyền RBAC, ABAC, ReBAC, PBAC: một bộ máy chính sách, chia sẻ chuyến đi, bảng quyền, cách thêm quy tắc |

## Báo cáo tiến độ (`bao-cao/`)

| Tài liệu | Nói về |
|---|---|
| [tien-do-5.md](bao-cao/tien-do-5.md) | Lần 5 (14/12/2026): CI/CD, unit test và API test, phân quyền; kèm kịch bản demo |

## Triển khai: đưa lên Internet (`trien-khai/`)

| Tài liệu | Nói về |
|---|---|
| [aws.md](trien-khai/aws.md) | Trang chính: máy AWS EC2 t3.micro, Docker + Caddy, tự cập nhật |
| [render.md](trien-khai/render.md) | Trang dự phòng: Render + Neon PostgreSQL, miễn phí; canh trang 3 giờ một lần |
