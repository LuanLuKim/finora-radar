# So sánh với sản phẩm hiện có

Kiểm tra ngày 24/12/2026 trên trang công khai của từng hãng. "Không thấy nêu" nghĩa là **không có trong các trang đã đọc**, không có
nghĩa là hãng không làm được. Các tỷ lệ 99% trên trang bán hàng không kèm cách đo nên không dùng để so.

| Tính năng | Finora Radar | Simetrik | Hyperswitch Recon (Juspay) | Oracle Account Reconcile | Sapo | MISA | Blnk (mã mở) |
|---|---|---|---|---|---|---|---|
| Đối soát nhiều nguồn | Đơn, cổng thanh toán, ngân hàng | Có, luật cấu hình được | Đơn, cổng thanh toán, ngân hàng | Có | Doanh thu và tiền sàn trả | Sổ kế toán và ngân hàng | Sổ cái và tệp ngoài |
| Quản lý khoản lệch | Có | Có | Có, có nhật ký thao tác | Có | Chỉ ra chênh lệch | Cảnh báo số dư lệch | Không thấy nêu |
| AI gợi ý luật hoặc nguyên nhân | Gợi ý nguyên nhân có dẫn chứng từ | Gợi ý luật, phát hiện bất thường, trợ lý | Không thấy nêu | Gợi ý cặp ghép | Không thấy nêu | Gợi ý chứng từ khớp | Không thấy nêu |
| Tìm đơn bị ảnh hưởng trước khi đổi luật (H3) | Có | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Tự sinh phản ví dụ để chặn luật sai (H4) | Có | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Chấm đủ bằng chứng cho từng kết luận (H6) | Có, 5 mức | Không thấy nêu | Hai loại lệch: khác nhau, chưa có đối ứng | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Chứng từ đổi thì kết luận nào đổi (H5) | Có | Không thấy nêu | Tự tính lại sau khi xử lý khoản lệch | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Quy mô, kết nối thật | **Chưa có** | Có khách hàng doanh nghiệp | Có | Có | Có | Có | Có |

**Duco** cũng là đối thủ gần: có môi trường thử riêng và trợ lý viết luật. Trang của họ chặn truy cập tự động nên nhóm chưa kiểm được.
Hãy mở tay hai trang [xuất nhập giữa các môi trường](https://support.du.co/hc/en-us/articles/360034105133-Import-export-processes-across-sandbox-testing-and-production-environments)
và [thông cáo trợ lý viết luật](https://www.businesswire.com/news/home/20250929875030/en) trước khi viết về Duco.

**Kết luận dùng được**
- Đối soát nhiều nguồn, quản lý khoản lệch và AI gợi ý **không phải điểm mới**. Nhiều hãng đã làm và làm ở quy mô lớn hơn.
- Bốn phần H3, H4, H5, H6 trên bảy phần cốt lõi không thấy nêu đầy đủ ở các trang đã đọc. Đây là căn cứ cho tiêu chí khác biệt từ 30%.
- Không viết "chưa ai làm". Viết "chưa thấy trong tài liệu công khai của các sản phẩm nhóm đã khảo sát".

**Nguồn:** [Simetrik AI](https://simetrik.com/reconciliation-software/simetrik-ai/),
[Hyperswitch: xử lý ngoại lệ](https://docs.hyperswitch.io/features/core/payments-modules/reconciliation-product/exception-handling.md),
[Hyperswitch: khái niệm](https://docs.hyperswitch.io/features/core/payments-modules/reconciliation-product/core-concepts.md),
[Oracle: gợi ý ghép](https://docs.oracle.com/en/cloud/saas/account-reconcile-cloud/raarc/reconcile_trans_match_matching_dialog_suggest_matches.html),
[Sapo: phiếu đối soát](https://www.sapo.vn/cap-nhat-tinh-nang/dieu-chinh-nghiep-vu-tinh-nang-phieu-doi-soat) (31/03/2025),
[MISA: đối chiếu ngân hàng](https://helpact.misa.vn/kb/doi_chieu_ngan_hang/), [Blnk](https://github.com/blnkfinance/blnk) (Apache-2.0).
