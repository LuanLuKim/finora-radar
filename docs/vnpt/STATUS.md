# Trạng thái

Phát triển từ Finora `8ef0d00`. Bản này đạt 131 test Python và 13 test giao diện (24/12/2026).

| Mốc | Phần đã có | Còn thiếu |
|---|---|---|
| D1 | Bộ sinh, H1, 9 trường dòng tiền, API, màn hình | — |
| D2 | H3, H4, đọc ảnh thông báo bằng Tesseract, có ảnh gốc để đối chiếu | SmartReader: chưa có tài liệu API và khóa, đang dùng Tesseract thay |
| D3 | H2, hồ sơ tra soát, E6, bộ chấm, bản xuất sạch | Proposal Việt/Anh, video, đáp án duyệt tay `vnpt_gold.json` |

| Ca | Test trong `tests/backend/` |
|---|---|
| A1–A6 | `financial_intelligence/test_vnpt_residual.py` |
| B1–B6 | `investigation/test_vnpt_planner.py` |
| C1–C6 | `financial_intelligence/test_vnpt_impact.py` |
| D1–D6 | `financial_intelligence/test_vnpt_probe.py` |
| E1–E5 | `financial_intelligence/test_vnpt_cashflow.py`, giao diện: `tests/frontend/vnpt-assurance.test.mjs` |
| E6 | `e2e/test_vnpt_flow.py` |

Nhập tệp từ đơn bán tới sao kê: `e2e/test_vnpt_import.py`. Đầu nối mô hình VNPT AI: `agents/test_vnpt_llm.py`, mới thử với máy chủ giả.

**Điểm cần người xem lại**
- So cách ghép trên 1.077 đơn mô phỏng: Radar đúng 1.047, sai 0, giữ lại 30. Dò theo số tiền và ngày đúng 1.074, sai 3. Dò đúng mã đúng 515.
- A3: engine ghi khoản thu phí thấp hơn hợp đồng là "chưa giải thích được", không phải nghĩa vụ trả lại đối tác.
- B5: planner trả UNKNOWN khi hai phụ lục mâu thuẫn. Chưa có luồng trình duyệt riêng cho trường hợp này.
- Gemma thử 4 ca, lặp 3 lần: nguyên nhân đúng luôn có mặt, 2 ca kèm một gợi ý sai. Mẫu quá nhỏ để kết luận.
- OCR trên ảnh tự dựng (seed 45): ảnh rõ và ảnh nghiêng đúng 157/160 trường, 3 trường đọc sai nên người dùng phải đối chiếu ảnh.
  Ảnh quá mờ bị từ chối 20/20. Chưa đo trên bản scan thật.
- Đã đi hết luồng bằng Chromium ở khổ 1366 và 390 px với OCR và Gemma thật. Chưa chạy trên Windows.
