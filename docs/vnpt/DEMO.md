# Chạy demo Finora

**AI-Powered Multi-Channel Revenue Investigation**

Mục tiêu là tìm nguyên nhân lệch doanh thu, thu thập bằng chứng từ nhiều kênh và bàn giao cho kế toán. Đối soát giúp chọn khoản cần điều tra. Chỉ kết luận khi có dòng chứng từ xác nhận.

Dữ liệu tự sinh. Cần Python 3.12, Node 24.

**Cài một lần** (thêm OCR tiếng Việt mã nguồn mở):

```bash
cd finora-radar
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python '.[ocr,test,security]'
.venv/bin/python -B scripts/setup_policy_ocr.py --download
```

**Chạy:**

```bash
bash scripts/vnpt/run.sh
```

Mở địa chỉ script in ra, thường là `http://127.0.0.1:18080/?shop=MCH-951&vnpt=1#assurance`, chọn **Nguyễn Thu Mai**.
Cổng bận thì script tự chọn cổng kế tiếp. Nếu chạy trên máy chủ từ xa, chuyển tiếp cổng web trong VS Code (tab Ports).

## Kịch bản chính, khoảng 4 phút: điều tra khiếu nại

Mười sáu khiếu nại đều là hai thông báo trừ 500.000 đồng cách nhau 3 giây.

1. **KN-01, KN-02, KN-03:** bấm "Điều tra giao dịch". Bề ngoài giống nhau, kết quả lần lượt là thông báo lặp, thu trùng, hai khoản khác nhau.
2. **KN-05:** Finora giữ mở, nói cần bảng phân bổ đúng kỳ và ai có. Bấm "Nhận chứng từ bổ sung": ra thu trùng, lịch sử vẫn còn lần đầu.
3. **KN-07:** điều tra, mở "Ý kiến của chuyên viên", chọn kết luận hai nghĩa vụ và nên đọc trước bảng phân bổ. Bấm "Thử trên ca cũ", rồi "Duyệt dùng".
4. **KN-08:** điều tra, rồi gửi ý kiến "hai nghĩa vụ". Bảng phân bổ sai nên Finora và chuyên viên cùng sai. Bấm "Nhận chứng từ bổ sung": kết luận đổi, bài học tạm dừng, KN-07 được nhắc xem lại.
   Mở lịch sử, bấm "Dựng lại" ở lần 1 để thấy kết quả cũ vẫn tái hiện được.

5. **Xác minh:** ở KN-08, đăng nhập Phạm Minh Khoa, mở "Chuyển hồ sơ và xác minh", nhập kết quả và số văn bản. Mở "Bảng chấm" để thấy AI và chuyên viên được chấm riêng.
6. **KN-09:** thông báo ghi mã giao dịch mà sổ không có, Finora giữ mở và nêu nguồn cần đối chiếu.
7. **Khiếu nại của bạn:** bấm "Lập khiếu nại mới", nạp tệp theo tệp mẫu, rồi điều tra. Ở KN-05 có ảnh biên nhận mẫu để thử OCR.
8. **Nguyên nhân chung:** điều tra lần lượt KN-10, KN-11, KN-12. Từ ca thứ ba, Finora không đọc lại nguồn mà hai ca trước vừa thấy hỏng. Mở "Nguyên nhân chung", bấm "Tải một yêu cầu chung".
9. **Ngăn lỗi lặp lại:** điều tra KN-14, KN-15, KN-16, cả ba giữ mở vì đối tác thêm `VQ-` vào mã. Nhập ngày 01/11/2026 và số văn bản, chọn "Mọi đối tác": bị chặn kèm ví dụ.
   Chọn lại "Đúng phạm vi": đạt. Đăng nhập Khoa để duyệt, điều tra lại ba ca thì đều có kết luận.

Muốn diễn lại từ đầu thì chạy với `FINORA_DB_PATH` mới.

## Phần mở rộng, khoảng 5 phút

1. **Dòng tiền:** 500 → 470 triệu, năm thành phần của 30 triệu. Mở "Chưa đủ bằng chứng".
2. **Khoản cần xử lý:** lập hồ sơ cho khoản 6 triệu, xem hồ sơ để thấy mô phỏng 476 triệu. Bấm "Cần xem gì tiếp?", mở
   chứng từ, bấm "Hỏi AI về chứng từ đã mở". Bấm "Đủ bằng chứng chưa?", mở danh sách chứng từ, chọn "Nếu chứng từ này bị rút?".
3. **Thử thay đổi luật:** đọc thông báo bằng OCR, so với ảnh gốc, chọn "Thử luật rộng hơn". Luật qua được lịch sử nhưng bị
   phản ví dụ chặn.
4. Bỏ chọn, chạy lại: cần người duyệt. Quay về Dòng tiền, báo cáo gốc vẫn 470 triệu.
5. **Thử đổi phí:** cuối tab Thử thay đổi luật, nhập phí mới 260 (2,6%), trả sau 3 ngày. Phí tăng 500.000 đồng, tiền ngân hàng đã
   nhận không đổi.

**Nhập tệp:** ở Dòng tiền, bấm "Nhập thêm tệp…", chọn tab Dữ liệu, thả `datasets/vnpt/sao-ke-bo-sung.csv`. Quay lại Radar, tiền đã
nhận tăng từ 470 lên 476 triệu. Thao tác này đổi dữ liệu thử, muốn về ban đầu thì chạy lại với `FINORA_DB_PATH` mới.

## Tùy chọn

| Muốn | Thêm trước lệnh chạy |
|---|---|
| Làm lại từ đầu | `FINORA_DB_PATH=var/ten-moi.sqlite` |
| Đổi cổng web | `FINORA_WEB_PORT=9000` |
| Giữ AI tắt như mặc định | `FINORA_AI_MODE=off` |
| Không dùng OCR | `FINORA_VNPT_OCR=fixture` |

Dùng mô hình VNPT AI: đặt `AGENT_PROVIDER=vnpt` và các biến `VNPT_LLM_*` trong `.env.example`. Chưa thử với dịch vụ thật.

Khi chủ động đặt `FINORA_AI_MODE=live`, AI đọc `AGENT_API_URL`, `AGENT_API_KEY`, `AGENT_MODEL` trong `.env`. Không có AI thì web vẫn chạy đủ, trừ phần gợi ý.

Chạy bộ kiểm tra của bản xuất từ thư mục gốc. Dùng dữ liệu giả lập và tắt AI.

```bash
export PYTHONPATH=src FINORA_AI_MODE=off FINORA_MONITOR_SECONDS=0
.venv/bin/python -B -m pytest -q
.venv/bin/python -B -m pytest -q tests/backend/api/tests_vnpt_c_{public,bridge,channels,measure}.py tests/backend/api/tests_vnpt_replay_gate.py
node --test tests/frontend/vnpt-*.test.mjs
```

 **Đo OCR:** `python -B -m scripts.vnpt.ocr_bench`. **So cách ghép:** `python -B -m scripts.vnpt.compare`. **Các phép đo khác:** [EXPERIMENTS.md](EXPERIMENTS.md).
Chưa chạy thử trên Windows.

Xem [đối soát, việc kế toán và cách tắt lịch](SETTLEMENTS.md).
