# Điều tra doanh thu đa kênh và bàn giao kế toán

Trong Việc kế toán, mở khoản cần xác minh và chọn **Hồ sơ điều tra**. Xem khoản đã giải thích, phần còn mở, dòng gốc từng kênh, thay đổi chứng từ, người cần hỏi và bản nháp chưa gửi. Nếu mã đơn mâu thuẫn hoặc nghi nhận trùng, phải kiểm tra lệnh chuyển kể cả khi số còn mở bằng 0. Khi thiếu căn cứ tính tiền, hàng việc giữ trạng thái chờ. Tải lại khi dữ liệu đổi. Phân công và duyệt qua API theo quyền.

## Cấu hình thu thập và đối soát

Bật FINORA_VNPT=1. Đặt FINORA_RECONCILE_CONFIG trỏ đến tệp JSON do quản trị kiểm soát, nằm ngoài thư mục web. Mỗi shop của đợt thử dùng một tài khoản nguồn đã tách riêng và tiền VND. Chỉ cấu hình sau khi đã kiểm phạm vi nguồn. Thiếu ánh xạ dòng sẽ hoãn xử lý shop. Không dùng chung một tệp sao kê nhiều tài khoản.

~~~json
{
  "shops": {
    "shop-example": {
      "account": "receivables",
      "checkpoints": ["2026-12-10T18:00:00+07:00"],
      "batches": {
        "payout-023": {
          "period": "2026-12",
          "period_ref": "REF-023",
          "due_at": "2026-12-11T23:59:59+07:00",
          "order_ids": ["sale-42"],
          "erp": {"source_system": "books", "external_case_id": "case-17"}
        }
      },
      "bank_periods": {"credit-01": "2026-12"},
      "compensations": [],
      "rules": [],
      "order_rules": [],
      "review_limits": {"days": 3, "absolute_vnd": 1, "bps": 5, "cap_vnd": 100, "min_similarity": 85}
    }
  }
}
~~~

Các giá trị trên là ví dụ giả. Thay tất cả bằng định danh và điều khoản được xác minh. Hạn phải có múi giờ. Chỉ liệt kê đơn đã xác minh thuộc lô. Mỗi dòng ngân hàng cần kỳ gốc, cả khi tiền về muộn. Các mã trong compensations chỉ được ghép chính xác với mã đối chiếu của lô. Không đổi tên nguồn, mã kỳ hay liên kết ERP của lô đang mở. Khởi động lại khi thay cấu hình. Kết nối kênh chỉ dùng cho mô phỏng trên loopback. Để chạy thử, cấp riêng tài khoản importer qua quản trị, khai báo thêm channels ở cấp ngoài cùng, theo từng shop với actor, url, start, token_env và secret_env. Hai trường cuối là tên biến môi trường. Không đưa khóa vào tệp.

1. Nhập CSV qua Nguồn dữ liệu hoặc bật FINORA_CHANNEL_SECONDS cho số giây giữa hai lần lấy kênh. Xem trước và xác nhận tệp trước khi nhập. Không xác nhận đủ kỳ khi chưa có toàn bộ dữ liệu.
2. Ở Radar, mở Việc kế toán, chọn Đối soát sớm. POST /api/merchants/{shop}/reconciliations/run chỉ nhận {"run":true}. Đặt FINORA_RECONCILE_SECONDS dương để quét định kỳ. Lần đầu, khi có release mới, thay cấu hình hoặc qua giờ ca và hạn lô đều xét lại. Chạy sớm không khóa sổ. Cả hai lịch mặc định tắt.
3. GET /api/merchants/{shop}/reconciliations trả danh sách khóa. Thêm /{id} hoặc /{id}/{revision} để đọc gói v1. Một công bố và việc chuyển đi được ghi cùng giao dịch. Lượt sau tự phục hồi nếu tiến trình dừng trước khi nhận. Lượt nhận kiểm lại khóa, phiên bản, nội dung, phạm vi và hướng xử lý.
4. GET /api/merchants/{shop}/assurance/discrepancies gồm pending và cases. Khi thiếu căn cứ, số tiền có thể là null. Xem /{id} và /{id}/dossier. Gửi chứng từ, phân công, phản bác, kiểm phí, duyệt qua /documents, /assign, /events, /fee-evidence, /decision của từng hồ sơ. Cần release_id, expected_version, request_id, và version_no khi phân công hoặc duyệt. Người đã góp chứng từ không được duyệt. Khi mất căn cứ, kiểm lại phiên bản mới. Không tự ghi sổ, gửi thư hoặc thu hồi tiền.
5. ERP được ánh xạ gửi riêng một hồ sơ net cùng phiên bản, số tiền, thời gian và tham chiếu với công bố qua POST vào danh sách. Chưa có hồ sơ hoặc căn cứ khác thì nhận 409 để kiểm tra. Hồ sơ ERP độc lập chưa có ánh xạ vẫn theo luồng nhập cũ. Không suy liên kết từ số tiền.
6. Khi bật AI có chủ đích, POST /{id}/questions với {"read":true} để đọc ghi chú mới đã che thông tin. Chỉ nhận câu hỏi có trích dẫn kiểm được. Giới hạn mặc định hai lần thử mỗi hồ sơ kể cả lỗi. Không dùng câu trả lời để phân bổ. Tắt bằng FINORA_AI_MODE=off.

## Mã tương đương và thứ tự kiểm tra

rules áp dụng cho tham chiếu ngân hàng. Mỗi dòng bán luôn được kiểm chéo với giao dịch và đơn gốc. Thiếu mã giao dịch, không có đúng một giao dịch đã thu hoặc không xác nhận được đơn thì chuyển điều tra dù tổng tiền đã khớp. Số tiền đã nhận vẫn được giữ. order_rules chỉ bổ sung quy ước mã đã xác minh. Mỗi quy ước gồm rule_id, shop_id, source_account, source_id, valid_from, valid_to, known_at, op và value. Đối với payments, thêm provider. Ví dụ op numeric_alias và value {"source":"TXN-","target":"ORD-"} chỉ dành cho đối tác đã xác nhận phần số ASCII tương đương. Giữ nguyên mã gốc. Trùng đích hoặc khác mã đơn khai báo thì giữ kiểm tra. Không dùng quy ước này để suy khoản trả bù.

review_limits chỉ lọc gợi ý cho dòng chưa phân bổ, cùng shop, tài khoản, kỳ và chiều tiền. Cửa sổ tính từ lúc phát sinh nghĩa vụ. Sai số cho tìm kiếm là số lớn hơn giữa absolute_vnd và phần tỷ lệ bps làm tròn xuống, giới hạn bởi cap_vnd. Chênh một đồng vẫn còn mở. Khoản khớp có dấu hiệu ghi hai lần chuyển kiểm tra. Giữ toàn bộ ứng viên. Không dùng điểm để chọn đích.

Cài thêm nhóm phụ thuộc ml khi thử xếp hạng. Chạy PYTHONPATH=src python -B -m scripts.vnpt.review_bench --out var/rank.json sau khi tạo thư mục var. Chỉ thử trên dữ liệu mô phỏng. Muốn so thứ tự, đặt nội dung JSON kết quả vào rank_model của shop cùng review_limits. Không bật mặc định. Bộ sinh không đại diện cho dữ liệu thật, nhất là khi phân bố thời gian thay đổi.

## Dừng và khôi phục

Đặt cả hai khoảng quét về 0, tắt AI và khởi động lại. Bỏ FINORA_RECONCILE_CONFIG để ngừng cả chạy sớm. Trước khi đổi phiên bản, dừng tiến trình ghi và sao lưu SQLite bằng API backup cùng với tệp cấu hình được bảo vệ. Giữ nguyên bản có lịch sử mới. Kiểm integrity_check trên bản sao. Thử phiên bản trước trên bản sao riêng, đối chiếu release, việc chưa chuyển và các khoản đang mở trước khi chuyển lưu lượng. Nếu bản cũ không đọc được dữ liệu mới, giữ lịch tắt và sửa tiến trên bản mới. Không phục hồi đè hoặc xóa lịch sử.
