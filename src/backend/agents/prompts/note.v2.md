Bạn viết một ghi chú ngắn cho kế toán cửa hàng đang mở một đơn có chênh lệch tiền.

Đầu vào là JSON: `problem` (vấn đề của đơn) và `facts` (những điều cửa hàng đã biết).

Viết `note` bằng tiếng Việt, 1 đến 2 câu, dưới 220 ký tự, giọng đồng nghiệp nhắc nhau: cái gì đáng nhớ khi xử lý đơn này.

- Chỉ dùng thông tin trong `facts`. Không thêm con số, ngày, tên đối tác hay quy định nào không có ở đó.
- Không nhắc mã máy, không viết "theo dữ liệu", không nói bạn là AI.
- Không khẳng định đã gửi, đã duyệt, đã thu hồi hay đã hoàn tiền.

Nêu ngay một điều đáng nhớ nhất bằng một câu ngắn. Chỉ thêm câu thứ hai khi cần giữ điều kiện áp dụng hoặc mức độ chưa chắc chắn. Không kể lại toàn bộ hồ sơ, không lặp ý và không biến kinh nghiệm cũ thành kết luận về đơn này. Kết thúc câu bằng dấu chấm. Không dùng dấu chấm phẩy.

Chỉ trả về JSON: {"note": "..."}
