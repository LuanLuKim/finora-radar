# Trạng thái

Kiểm ngày 26/12/2026 trên bản tích hợp đạt 740 bài VNPT Python và 38 bài giao diện VNPT. Có 3 cảnh báo fork và 2 bài thiếu OCR, đã kiểm riêng cả hai với mô hình tiếng Việt. Bộ cũ có 89 lỗi đã biết, không có lỗi mới. Bản xuất loại các bài cần dữ liệu ngoài gói. Xem [luồng đối soát và các giới hạn](SETTLEMENTS.md).

| Mốc | Phần đã có | Còn thiếu |
|---|---|---|
| **MEI** (chính) | Điều tra khiếu nại hai thông báo trừ tiền: lập khiếu nại, nạp 5 loại nguồn, đọc biên nhận, chọn nguồn, dừng khi đủ, giữ mở, nhận chứng từ muộn, bài học có thử và tạm dừng, chuyển hồ sơ, xác minh độc lập, bảng chấm | SmartReader thật, tự lấy dữ liệu từ hệ thống nguồn, một giao dịch trả nhiều hóa đơn, đo thời gian với chuyên viên thật |
| **Hướng C** (trong MEI) | Kiểm trạng thái nguồn trước khi đọc, nguồn thứ hai theo số tiền hoặc nguy cơ học được, nhãn kết luận tạm, Gemma tách ý lời khách, tìm mâu thuẫn và soạn câu hỏi cho đúng người | Lời khách và câu trả lời thật, nhắc tự động khi có câu trả lời |
| **Gom ca, treo ca** (trong MEI) | Chạy nhiều ca một lần, mỗi sổ chỉ mở một lần. Ca thiếu sổ được giữ lại và chạy lại khi tệp được tải lên. Mâu thuẫn hoặc sắp hết hạn thì báo cần người | Tự lấy sổ từ hệ thống nguồn |
| Quy định (mở rộng 1) | Hạn xử lý theo Điều 6 Thông tư 15/2024, dẫn nguyên văn, tìm trong quy định và thông báo đối tác | Pháp chế duyệt luật, tìm theo nghĩa, Policy Agent |
| Nguyên nhân chung (mở rộng 4, 5) | Gom khiếu nại theo nguồn hỏng, không đọc lại, soạn một yêu cầu chung. Từ 3 ca đọc sai mã thì đề xuất luật, thử phá bằng H4, thử trên khiếu nại, người khác duyệt | Chỉ một loại luật (bỏ tiền tố), nhiều kiểu lỗi lặp lại khác |
| D1 | Bộ sinh, H1, 9 trường dòng tiền, API, màn hình | — |
| D2 | H3, H4, đọc ảnh thông báo bằng Tesseract, có ảnh gốc để đối chiếu | SmartReader: chưa có tài liệu API và khóa, đang dùng Tesseract thay |
| D3 | H2, hồ sơ tra soát, E6, bộ chấm, bản xuất sạch | Proposal Việt/Anh, video, đáp án duyệt tay `vnpt_gold.json` |
| H5 | Đồ thị bằng chứng: vì sao có kết luận, chứng từ bị rút thì kết luận nào đổi | Lưu đồ thị giữa các phiên |
| H6 | Năm mức đủ bằng chứng cho bốn kết luận của từng đơn | Hiện đọc biểu phí theo phần trăm và phí cố định |
| H7 | Thử đổi phí, hạn trả trên giao dịch đã có | Phí tối thiểu, tối đa, miễn trừ |

Chưa làm: cổng riêng cho cửa hàng, báo cáo tuổi nợ theo đối tác, nhiều tổ chức, tìm hồ sơ tương tự, kết nối ngân hàng thật.

| Ca | Test trong `tests/backend/` |
|---|---|
| MEI | `investigation/test_vnpt_mei.py`, `api/test_vnpt_mei_api.py`, `api/test_vnpt_mei_cases_api.py`, `policy_catalog/test_vnpt_receipt.py`, `evaluation/test_vnpt_mei_bench.py`, giao diện: `tests/frontend/vnpt-complaints.test.mjs` |
| Quy định | `knowledge/test_vnpt_passages.py`, `investigation/test_vnpt_complaint_rules.py`, `api/test_vnpt_policy_api.py` |
| Nguyên nhân chung | `investigation/test_vnpt_mei_groups.py`, `api/test_vnpt_mei_groups_api.py` |
| A1–A6 | `financial_intelligence/test_vnpt_residual.py` |
| B1–B6 | `investigation/test_vnpt_planner.py` |
| C1–C6 | `financial_intelligence/test_vnpt_impact.py` |
| D1–D6 | `financial_intelligence/test_vnpt_probe.py` |
| E1–E5 | `financial_intelligence/test_vnpt_cashflow.py`, giao diện: `tests/frontend/vnpt-assurance.test.mjs` |
| E6 | `e2e/test_vnpt_flow.py` |
| H5 | `investigation/test_vnpt_evidence_graph.py` |
| H6 | `investigation/test_vnpt_sufficiency.py` |
| H7 | `financial_intelligence/test_vnpt_scenarios.py` |
| API của H5–H7, bộ đo | `api/test_vnpt_evidence_api.py`, `evaluation/test_vnpt_evidence_bench.py` |

Nhập tệp từ đơn bán tới sao kê: `e2e/test_vnpt_import.py`. Đầu nối mô hình VNPT AI: `agents/test_vnpt_llm.py`, mới thử với máy chủ giả.

Số đo: [EXPERIMENTS.md](EXPERIMENTS.md). So với sản phẩm khác: [COMPETITION.md](COMPETITION.md).

**Điểm cần người xem lại**
- So cách ghép trên 1.077 đơn mô phỏng: Radar đúng 1.047, sai 0, giữ lại 30. Dò theo số tiền và ngày đúng 1.074, sai 3. Dò đúng mã đúng 515.
- A3: engine ghi khoản thu phí thấp hơn hợp đồng là "chưa giải thích được", không phải nghĩa vụ trả lại đối tác.
- B5: planner trả UNKNOWN khi hai phụ lục mâu thuẫn. Chưa có luồng trình duyệt riêng cho trường hợp này.
- Gemma thử 4 ca, lặp 3 lần: nguyên nhân đúng luôn có mặt, 2 ca kèm một gợi ý sai. Mẫu quá nhỏ để kết luận.
- OCR trên ảnh tự dựng (seed 45): ảnh rõ và ảnh nghiêng đúng 157/160 trường, 3 trường đọc sai nên người dùng phải đối chiếu ảnh.
  Ảnh quá mờ bị từ chối 20/20. Chưa đo trên bản scan thật.
- Đã đi hết luồng bằng Chromium ở khổ 1366 và 390 px với OCR và Gemma thật. Chưa chạy trên Windows.
