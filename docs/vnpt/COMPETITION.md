# So sánh với sản phẩm hiện có

Kiểm tra ngày 24/12/2026 trên trang công khai của từng hãng. "Không thấy nêu" nghĩa là **không có trong các trang đã đọc**, không có
nghĩa là hãng không làm được. Các tỷ lệ 99% trên trang bán hàng không kèm cách đo nên không dùng để so.

| Tính năng | Finora Radar | Simetrik | Hyperswitch Recon (Juspay) | Oracle Account Reconcile | Sapo | MISA | Blnk (mã mở) |
|---|---|---|---|---|---|---|---|
| Đối soát nhiều nguồn | Đơn, cổng thanh toán, ngân hàng | Có, luật cấu hình được | Đơn, cổng thanh toán, ngân hàng | Có | Doanh thu và tiền sàn trả | Sổ kế toán và ngân hàng | Sổ cái và tệp ngoài |
| Quản lý khoản lệch | Có | Có | Có, có nhật ký thao tác | Có | Chỉ ra chênh lệch | Cảnh báo số dư lệch | Không thấy nêu |
| AI gợi ý luật hoặc nguyên nhân | Gợi ý nguyên nhân có dẫn chứng từ | Gợi ý luật, phát hiện bất thường, trợ lý | Không thấy nêu | Gợi ý cặp ghép | Không thấy nêu | Gợi ý chứng từ khớp | Không thấy nêu |
| Tìm đơn bị ảnh hưởng trước khi đổi luật (H3). Settler đã có, xem dưới | Có | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Tự sinh phản ví dụ để chặn luật sai (H4) | Có | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Chấm đủ bằng chứng cho từng kết luận (H6) | Có, 5 mức | Không thấy nêu | Hai loại lệch: khác nhau, chưa có đối ứng | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Chứng từ đổi thì kết luận nào đổi (H5) | Có | Không thấy nêu | Tự tính lại sau khi xử lý khoản lệch | Không thấy nêu | Không thấy nêu | Không thấy nêu | Không thấy nêu |
| Quy mô, kết nối thật | **Chưa có** | Có khách hàng doanh nghiệp | Có | Có | Có | Có | Có |

**Duco** cũng là đối thủ gần: có môi trường thử riêng và trợ lý viết luật. Trang của họ chặn truy cập tự động nên nhóm chưa kiểm được.
Hãy mở tay hai trang [xuất nhập giữa các môi trường](https://support.du.co/hc/en-us/articles/360034105133-Import-export-processes-across-sandbox-testing-and-production-environments)
và [thông cáo trợ lý viết luật](https://www.businesswire.com/news/home/20250929875030/en) trước khi viết về Duco.

## So về cách điều tra khiếu nại

| Hành vi | Finora | [Osfin](https://www.osfin.ai/products/exception-desk) | [Duvo](https://www.duvo.ai/platform) | [AxonFlow](https://github.com/getaxonflow/axonflow) |
|---|---|---|---|---|
| Chọn bằng chứng giúp phân biệt nhất so với chi phí | Có | Chưa xác minh | Chưa xác minh | Chưa xác minh |
| Dừng khi đủ, nêu nguồn còn thiếu và ai có | Có | Một phần: chuyển ca còn lại cho người phù hợp | Một phần: chuyển chứng từ thiếu cho người phụ trách | Chưa xác minh |
| Phát hiện AI và người cùng sai | Có, khi có chứng từ muộn | Chưa xác minh | Chưa xác minh, có chấm lần chạy của AI | Chưa xác minh |
| Thử cách điều tra mới trên ca để riêng | Có | Nêu có học từ mỗi lần sửa, chưa rõ cách thử | Nêu có người duyệt khi đổi luật | Có thử chính sách trên lịch sử |
| Tạm dừng bài học đã bị bác bỏ | Có | Chưa xác minh | Chưa xác minh | Chưa xác minh |
| Khách hàng và kết nối thật | **Chưa có** | Có sản phẩm thương mại | Có sản phẩm thương mại | Có bản cộng đồng, README ghi giấy phép BSL 1.1 |

Chỉ đọc trang giới thiệu, chưa dùng thử. Trang tài liệu của AxonFlow cần đăng nhập nên chưa đọc được. "Chưa xác minh" là không thấy trong trang đã đọc.

## Dự án mã mở gần nhất

| Dự án | Đã có gì trùng với Radar | Radar khác ở đâu |
|---|---|---|
| [Settler](https://github.com/Hardonian/Settler) (MIT) | Thử luật mới trên giao dịch cũ và so trước, sau ([mã](https://github.com/Hardonian/Settler/blob/HEAD/packages/reconciliation-core/src/counterfactual-policy-sandbox.ts)). Có API tìm tác động của chính sách trên đồ thị | Radar tự sinh ca **ngoài lịch sử** để tìm lỗi của luật |
| [ReconForge](https://github.com/aadityaprabu/recon-forge) (MIT) | AI đề xuất sửa luật phí, hạn trả. Chạy thử trên lịch sử, người duyệt, có thể quay lui | Như trên. Radar còn chấm đủ bằng chứng cho từng kết luận |
| [FinTrace](https://github.com/HarshitR2004/fintrace) (chưa ghi giấy phép) | Đồ thị giao dịch, AI điều tra, gói bằng chứng, giữ mở khi chưa đủ | Radar chỉ ra bước cần xem tiếp và kết luận nào đổi khi chứng từ bị rút |

Mới đọc README và một phần mã của ba dự án này, chưa chạy thử.

**Kết luận dùng được**
- **Không phải điểm mới:** đối soát nhiều nguồn, quản lý khoản lệch, AI điều tra, đồ thị bằng chứng, chạy thử luật trên lịch sử trước khi duyệt.
- **Chưa thấy ở các nguồn đã đọc:** tự sinh phản ví dụ ngoài lịch sử để chặn luật sai (H4), chấm năm mức đủ bằng chứng cho từng kết luận (H6),
  tìm kết luận bị ảnh hưởng khi chứng từ đến muộn hoặc bị rút (một phần của H5).
- Điểm khác nên nhấn là **cách kết hợp** cho bài toán thu hộ và quyết toán cho cửa hàng, không phải từng phần riêng lẻ.
- Viết "chưa thấy trong các nguồn đã khảo sát", không viết "chưa ai làm".

**Nguồn:** [Simetrik AI](https://simetrik.com/reconciliation-software/simetrik-ai/),
[Hyperswitch: xử lý ngoại lệ](https://docs.hyperswitch.io/features/core/payments-modules/reconciliation-product/exception-handling.md),
[Hyperswitch: khái niệm](https://docs.hyperswitch.io/features/core/payments-modules/reconciliation-product/core-concepts.md),
[Oracle: gợi ý ghép](https://docs.oracle.com/en/cloud/saas/account-reconcile-cloud/raarc/reconcile_trans_match_matching_dialog_suggest_matches.html),
[Sapo: phiếu đối soát](https://www.sapo.vn/cap-nhat-tinh-nang/dieu-chinh-nghiep-vu-tinh-nang-phieu-doi-soat) (31/03/2025),
[MISA: đối chiếu ngân hàng](https://helpact.misa.vn/kb/doi_chieu_ngan_hang/), [Blnk](https://github.com/blnkfinance/blnk) (Apache-2.0).
