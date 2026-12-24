# Finora-RCA-Bench 0.1.1

Dữ liệu mô phỏng về tiền thu hộ của cửa hàng qua một cổng thanh toán giả lập P01. Kỳ 01/09 đến 02/12/2026.

| Phân vùng | Cửa hàng | Dùng để |
|---|---|---|
| demo | MCH-951 (74 đơn), MCH-952 (23 đơn) | Trình diễn và test |
| dev | MCH-961, MCH-962 | Phát triển |
| holdout | MCH-971, 972, 973 (115 đơn) | Chấm điểm |

**Cách sinh:** sổ sạch → kiểm lô, báo Có và bút toán cân → tiêm lỗi có ghi vết → xuất 18 CSV và manifest → nhãn để riêng ở
`var/vnpt-private/`. Cùng seed cho cùng nội dung từng byte.

**Lỗi được tiêm:** đổi định dạng mã, chưa quyết toán, thiếu báo Có, phí vượt hợp đồng, thu trùng và báo Có không rõ đơn
(hai loại cuối chỉ có ở holdout).

**Giới hạn**
- QR được giả định phí 0, thẻ 1,8% rồi 2,2% từ 01/11. Đây là số tự đặt.
- Tỷ lệ lỗi là cố ý, không phản ánh thực tế.
- Engine Finora luôn báo `REFUND_NOT_SYNCED` khi hoàn một phần, dù sổ mô phỏng đã giảm doanh thu đúng. Cảnh báo này
  không ảnh hưởng số tiền trong báo cáo.
- Luật lỗi dùng chung cho mọi phân vùng nên kết quả H4 không phải phép đo holdout độc lập.
- Chi phí đọc chứng từ là đơn vị mô phỏng.
