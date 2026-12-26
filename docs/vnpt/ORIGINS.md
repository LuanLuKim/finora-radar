# Nguồn gốc và quyền sử dụng

| Phần | Nguồn | Tình trạng |
|---|---|---|
| Engine, kho phiên, phân quyền, khung giao diện | Finora, `main` tại `8ef0d00` | Dự án của nhóm, nhóm đồng ý dùng lại (24/12/2026) |
| H1–H7, dòng tiền, API và màn hình Radar | Viết mới cho đề tài này | Của nhóm |
| Bộ sinh dữ liệu `scripts/vnpt` | Viết mới, theo phương pháp công bố của FinRCA-AI-Bench `76c93ec` (MIT, Copyright (c) 2026 Pratik11) | Không chép mã, dữ liệu hay kết quả của FinRCA |
| Dữ liệu demo, dev, holdout | Tự sinh từ seed 44 | Không đọc dữ liệu Hack4Biz |
| Thông báo mẫu `datasets/vnpt/notice.*` | Nhóm tự soạn | Ảnh do máy dựng, không phải bản scan thật |
| Đọc ảnh thông báo | Tesseract và mô hình `vie` của tessdata_fast (Apache-2.0), tesserocr (MIT) | Chạy trên máy, thay cho VNPT SmartReader |
| Phát hiện sổ thiếu dòng (`witness.py`) | Viết mới, theo ý của FinRCA-AI-Bench (MIT): chỉ kết luận "không có" khi bảng đủ dòng | Không chép mã |
| Gemma `gemma-4-26b` | Máy chủ của trường UIT | Mô hình Gemma 4 theo Apache-2.0. Gợi ý tham khảo, tắt được |

Mười sáu khiếu nại, ảnh biên nhận mẫu và 300 ca lịch sử của phần điều tra (`datasets/vnpt/mei-*.json`, `bien-nhan-*`) do `scripts/vnpt/mei_world.py` tự sinh, không có dữ liệu người thật.

`datasets/vnpt/policy-passages.json`: Điều 6 Thông tư 15/2024/TT-NHNN, cắt nguyên văn từ [bản hợp nhất 75/VBHN-NHNN](https://datafiles.chinhphu.vn/cpp/files/vbpq/2026/7/75-vbhn-nhnn.signed.pdf) trên cổng Chính phủ, lấy ngày 24/12/2026, bỏ số trang và chú thích cuối trang. Bốn thông báo đối tác trong cùng tệp là mô phỏng.
Lịch nghỉ 24/11/2026, 01/01/2027 và 04–10/02/2027 lấy từ báo chí đưa tin thông báo của Bộ Nội vụ, cần đối chiếu văn bản gốc.

`BTC_PROFILE` trong code là tên định dạng 18 bảng còn lại từ dự án cũ, không phải dữ liệu.
Dữ liệu mở: [Online Retail II](https://doi.org/10.24432/C5CG6D), Daqing Chen, UCI Machine Learning Repository, CC BY 4.0. Chỉ lấy tổng tiền và
thời điểm từng đơn để đo cách ghép (`scripts/vnpt/real_orders.py`), đổi sang đồng và làm tròn nghìn. Không đưa tệp vào repo.

## Giấy phép phần mềm bên thứ ba

Kiểm tra ngày 24/12/2026. Tất cả đều cho phép dùng thương mại.

| Thành phần | Dùng để | Giấy phép |
|---|---|---|
| openpyxl, et-xmlfile | Đọc Excel | MIT |
| RapidFuzz | Gợi ý khi mã đơn gõ sai hoặc bị cắt | MIT |
| pypdf, pypdfium2 | Đọc PDF | BSD-3-Clause, Apache-2.0 |
| defusedxml | Đọc XML an toàn | PSF |
| cryptography | Mã hóa bản sao lưu | Apache-2.0 hoặc BSD-3-Clause |
| tesserocr, Tesseract, mô hình `vie` | OCR tiếng Việt | MIT, Apache-2.0 |
| Pillow, numpy, opencv-python-headless | Xử lý ảnh | MIT-CMU, BSD-3-Clause và các giấy phép mở kèm theo, Apache-2.0 |
| Be Vietnam Pro, Plus Jakarta Sans | Font giao diện | SIL OFL 1.1. Dùng trong sản phẩm được, không bán riêng font |
| Gemma 4 | Gợi ý nguyên nhân | Apache-2.0 |
| pytest, PyYAML, Playwright | Chỉ dùng khi kiểm thử | MIT, MIT, Apache-2.0 |

Mã Finora cũ còn đầu nối tùy chọn tới Gemini và GPT, là dịch vụ có điều khoản riêng. Radar không dùng chúng.
Đầu nối VNPT AI do nhóm tự viết. Thông tin về dạng API lấy từ mã công khai của các đội trước, không chép mã của họ.

## Nhập liệu và sau đối soát

Bộ ca công khai trong datasets/vnpt/public-cases và kênh giả lập do nhóm tạo. So sánh dòng ghi có trong credit_trace.py có dùng một đoạn của ReconPilot, bản e05496e, theo MIT. Giữ thông báo tại src/backend/investigation/ReconPilot.LICENSE. Thử nghiệm xếp hạng dùng scikit-learn (BSD-3-Clause) và RapidFuzz (MIT). Các trọng số thử nghiệm bên ngoài không nằm trong gói.
