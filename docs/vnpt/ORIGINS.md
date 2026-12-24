# Nguồn gốc và quyền sử dụng

| Phần | Nguồn | Tình trạng |
|---|---|---|
| Engine, kho phiên, phân quyền, khung giao diện | Finora, `main` tại `8ef0d00` | Dự án của nhóm, nhóm đồng ý dùng lại (24/12/2026) |
| H1–H4, dòng tiền, API và màn hình Radar | Viết mới cho đề tài này | Của nhóm |
| Bộ sinh dữ liệu `scripts/vnpt` | Viết mới, theo phương pháp công bố của FinRCA-AI-Bench `76c93ec` (MIT, Copyright (c) 2026 Pratik11) | Không chép mã, dữ liệu hay kết quả của FinRCA |
| Dữ liệu demo, dev, holdout | Tự sinh từ seed 44 | Không đọc dữ liệu Hack4Biz |
| Thông báo mẫu `datasets/vnpt/notice.*` | Nhóm tự soạn | Ảnh do máy dựng, không phải bản scan thật |
| Đọc ảnh thông báo | Tesseract và mô hình `vie` của tessdata_fast (Apache-2.0), tesserocr (MIT) | Chạy trên máy, thay cho VNPT SmartReader |
| Gemma `gemma-4-26b` | Máy chủ của trường UIT | Gợi ý tham khảo, tắt được |

`BTC_PROFILE` trong code là tên định dạng 18 bảng còn lại từ dự án cũ, không phải dữ liệu.
Dữ liệu mở dự kiến dùng sau: UCI Online Retail II, trang UCI ghi CC BY 4.0. Chưa tải và chưa dùng.
