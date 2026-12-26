# Hồ sơ lệch FINORA

Các đường dẫn bên dưới nằm trong `/api/merchants/{merchant_id}/assurance/discrepancies`. Mỗi POST dùng `release_id`, `expected_version` từ trường `version` mới nhất của GET danh sách và một `request_id` riêng. Khi thử lại chính yêu cầu đó, giữ nguyên mã yêu cầu.

1. POST hồ sơ theo `case` trong `datasets/vnpt/discrepancy-demo.json`. Khai đúng danh sách `order_ids`. Chỉ nhận VND. Dùng `net` nếu số dự kiến đã trừ phí.
2. POST từng phần tử `stages` tới `/{id}/documents`. Mỗi tệp là **toàn bộ** phiên bản của một `doc_key`, giữ nguyên loại. Dòng bị hủy hoặc biến mất sẽ rút căn cứ cũ của chính tệp đó. Cùng tệp nạp lại với mã yêu cầu mới được lưu thêm một bản nhưng không tăng phiên bản kết luận nếu kết quả giữ nguyên.
3. GET `/{id}` để xem các bản chứng từ trong `documents`, từng sự kiện, dòng cần kiểm tra, phiên bản kết luận và lịch sử xử lý. Người nạp tự chọn loại chứng từ. FINORA chưa xác thực bên phát hành. Người duyệt cần đối chiếu loại, nội dung gốc trong `data` (base64), mã đơn, mã dòng, thời điểm và số tiền trước khi duyệt.
4. POST `/{id}/events` chỉ nhận `events` gồm các phản bác với `kind=dispute`, `refers` trỏ tới mã chứng từ đã nạp hoặc mã sự kiện từ chứng từ đó và `note` tùy chọn. Thư CUSTOMER và NOTE gửi qua đường dẫn documents chỉ ghi nhận phản bác ở cấp hồ sơ.
5. Người duyệt gửi `decision` của mẫu tới `/{id}/decision` với `version_no` hiện hành. Gửi tiếp `reopen` tới `/{id}/documents` để kiểm tra tự mở lại. Không có bước chuyển tiền hay ghi sổ.

## Tệp chứng từ

Gửi `doc_type`, `doc_key`, `file_name`, `issued_at` có múi giờ và `data` là base64 của CSV UTF-8 hoặc XLSX một trang tính. Thư dùng văn bản UTF-8.

```csv
Mã đơn,Mã dòng,Loại khoản,Số tiền,Trạng thái,Thời điểm
DH01,P1,payment_fee,-200000,Hoàn tất,2026-12-20T10:00:00+07:00
DH01,R1,refund,-100000,Hoàn tất,2026-12-20T11:00:00+07:00
```

Khoản trừ ghi âm. PARTNER_STATEMENT nhận payment_fee, commission, shipping_fee, withholding, voucher, not_due, held, cod_pending, refund và adjustment. BANK và REFUND_LEDGER nhận refund và adjustment. BOOKS nhận missing_entry. Có thể thêm cột `Mã tham chiếu` ở CSV hoặc XLSX. Khi có mã này, FINORA ghép theo nguyên nhân, đơn, loại khoản, mã tham chiếu và ngày giao dịch theo giờ Việt Nam. Ví dụ, hai sổ có dòng R1 và H9 cùng ghi một khoản hoàn của cùng đơn, chung mã hoàn và ngày thì chỉ tính một lần. Khác tiền thì giữ mâu thuẫn để rà soát. Nếu không có cột hoặc ô trống, FINORA dùng nguyên nhân và mã dòng như trước. Cần ghi mã tham chiếu nhất quán ở cả hai sổ hoặc dùng cùng mã dòng khi cả hai thiếu tham chiếu. Dòng ngoài danh sách đơn, thiếu mã, sai loại hoặc chưa hoàn tất nằm trong `open_leads`.

## Xử lý chứng từ cần rà soát

Người có quyền duyệt và chưa từng nhập hồ sơ, gửi chứng từ hay thêm phản bác được POST `/{id}/resolve`. Gửi `event_digest` lấy từ `events[].digest` trong hồ sơ cùng `note` giải thích lý do. Thao tác loại đúng bản sự kiện đó khỏi phép tính và lưu quyết định ở `resolutions`. Nếu hai sự kiện cùng mã có nội dung khác nhau, chọn theo digest của bản cần bỏ. Kiểm tra lại các tin đang chờ sau khi bỏ căn cứ. Có thể phải xử lý riêng từng tin. Dùng phiên bản kết luận mới nhất để duyệt. Người đã xử lý có thể duyệt. Mọi phiên bản và sự kiện gốc vẫn tra cứu được.

## Dữ liệu đối soát

Khi nhận hồ sơ, FINORA lấy phí, hoàn tiền, khoản chưa đến hạn, nợ đối tác và COD chưa nộp của các đơn trong release. Với `net`, phần phí đã nằm trong số dự kiến. Xem `evidence_ids` để truy chứng từ của ENGINE, `missing_order_ids` để tìm đơn vắng trong release và `open_leads` để kiểm tra các dòng chưa đủ căn cứ. Khi có cả ENGINE và tệp, hệ thống so sánh tổng từng chiều tiền theo đơn và nguyên nhân. Hai bên khớp thì chỉ tính một lần. Chênh nhau thì cần rà soát.

Khi đổi release, gửi lại hồ sơ trên release mới với mã yêu cầu mới để cập nhật trước khi duyệt. ENGINE chỉ rút các căn cứ của chính nó đã mất. Chứng từ người dùng nạp vẫn còn trong hồ sơ.

## Sao kê và tiền trả bù

Bảng AUTHORITY dùng tạm, chưa có kế toán xác nhận.

BANK còn nhận sao kê có các cột `Ngày giao dịch`, `Mã giao dịch`, `Số tiền`, `Mã đối chiếu`. Cột nội dung không dùng để ghép. Mã đối chiếu phải trùng toàn bộ `external_case_id`. Hồ sơ cần chốt `received_amount` tại `as_of`. Dòng ghi có phải sau mốc này và mã giao dịch chưa có trong `evidence_refs`. Nếu số thực nhận đã bao gồm giao dịch sau mốc chốt, cần khai mã đó trong `evidence_refs`. Khi hồ sơ đổi mốc chốt, FINORA xét lại các giao dịch.

Mỗi mã giao dịch tính một lần trong kỳ. Xem `payments` và `paid_later_vnd` riêng với `by_cause`. Trả quá phần còn thiếu thì `status=SURPLUS`, `surplus_vnd` dương và `unexplained_vnd` âm. Nếu các khoản trừ đã vượt chênh lệch trước khi nhận tiền bù, hồ sơ vẫn báo xung đột.

## Chọn chứng từ và bàn giao

GET `/{id}/dossier` trả `file_name`, văn bản `text`, kế hoạch `plan` và các mã dòng từng được dùng nhưng nay mất căn cứ trong `removed_line_ids`. Bản nháp chưa gửi. Nếu hai sổ mâu thuẫn, kiểm tra từng số tiền với mã dòng và phiên bản chứng từ. Có thể cần hỏi người giữ chứng từ dù đã dừng đọc thêm nguồn. Ghi chú phản bác vẫn xem được từ GET hồ sơ.

`plan.next` là chứng từ nên đọc. `plan.question` là câu hỏi dự kiến, tách riêng với việc đọc tự động. `plan.waiting` liệt kê bên giữ nguồn chưa sẵn sàng và thông tin chờ nếu có. `plan.stop_reason` cho biết lý do dừng. Chi phí là đơn vị mô phỏng. GET danh sách trả thêm `case_count` theo cửa hàng. Khi chính người góp dữ liệu xử lý hoặc duyệt hồ sơ, API trả HTTP 400 với mã `independent_reviewer_required`.

## Chấm lại các ví dụ công khai

Trong app, chạy lệnh sau với thư mục trống để lưu từng kết quả JSON. Bộ ví dụ cần ở thư mục bàn giao 26/12/2026 cạnh app.

```bash
out=$(mktemp -d)
FINORA_SAMPLE_REPORT_DIR="$out" FINORA_AI_MODE=off PYTHONPATH=src ../.venv/bin/python -B -m pytest -q -s tests/backend/api/test_vnpt_discrepancy_samples.py
```

Mỗi ca chạy qua HTTP cục bộ với SQLite riêng. Dữ liệu đầu vào được phát lại trước khi mở đáp án. Lần gửi lặp cùng phiên bản hồ sơ giữ mốc chốt ban đầu. Số hồ sơ lấy từ API danh sách. Việc giữ bản cũ được kiểm tra bằng cách đối chiếu nguyên phiên bản API trả trước và sau thao tác duyệt. Khi có mâu thuẫn, đối chiếu từng cặp mã dòng và số tiền, bỏ qua tổng tiền theo quy ước chấm. Tệp đơn hàng và hợp đồng chưa có đường nhập trong luồng này, được liệt kê ở `tep_chua_ho_tro`. Xem `dat` của từng ca. Test kiểm tra bộ chấm có thể đạt khi một trường được báo đúng là “chưa có”.
