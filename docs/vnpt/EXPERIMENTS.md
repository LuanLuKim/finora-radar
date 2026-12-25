# Thí nghiệm

Đo ngày 24/12/2026. Đáp án do mã riêng tính, không dùng mã sản phẩm. Trừ thí nghiệm có ghi "đơn thật", mọi dữ liệu là tự sinh:
kết quả cho thấy cách làm đúng logic và chạy được, **không phải độ chính xác ngoài thực tế**.

## Chức năng chính: điều tra khiếu nại (MEI)

4.000 ca mỗi tình huống (10 seed × 400), học từ 500 ca đã xác minh. Mọi cách dùng chung một tiêu chuẩn bằng chứng và một ngân sách. Chi phí mỗi ca đúng = (chi phí
đọc + 15 cho ca chuyển người + 40 cho ca sai) ÷ số ca đúng. Độ tin cậy của nguồn và các đơn vị chi phí đều do nhóm giả định.

| Cách đọc | Đối tác khác nhau: chi phí / ca sai | Đối tác như nhau | Nguồn đổi sau khi học |
|---|---:|---:|---:|
| Đọc hết | 14,19 / 11 | 15,06 / 8 | 14,64 / 13 |
| Theo tần suất | 8,46 / 36 | 9,20 / 24 | 8,92 / 22 |
| Theo tần suất của từng đối tác | 7,16 / 30 | 9,20 / 29 | 8,44 / 25 |
| Thứ tự cố định | 6,95 / 41 | 7,64 / 42 | 7,55 / 30 |
| MEI chưa học | 6,95 / 41 | 7,64 / 42 | 7,55 / 30 |
| **MEI đã học** | **6,76 / 33** | 7,64 / 42 | 7,60 / 25 |
| MEI đã học, bắt buộc hai nguồn | 7,93 / 11 | 8,57 / 8 | 8,51 / 13 |
| B: kiểm trạng thái trước, hai nguồn từ 1 triệu | 6,34 / 20 | 6,88 / 27 | 6,71 / 16 |
| **C: B, cộng nguy cơ học từ ca đã xác minh (đang dùng)** | **6,34 / 17** | **6,92 / 17** | **6,73 / 14** |

- Rẻ hơn đọc hết khoảng một nửa, chủ yếu nhờ dừng đúng lúc. So với thứ tự cố định chỉ rẻ hơn khoảng 3%, và chỉ khi các đối tác khác nhau.
- Nguồn đổi sau khi học: MEI kém cố định một chút, sau 250 ca mới thì còn 7,31.
- Học thêm giúp ít: 6,95 (0 ca), 6,83 (50), 6,85 (100), 6,81 (250), 6,76 (500), 6,80 (1.000).
- Ca sai chủ yếu do bảng phân bổ sai mà vẫn đúng kỳ. Chế độ hai nguồn giảm từ 33 xuống 11 ca, tốn thêm 17%.
- Mục tiêu nội bộ giảm 40% so với cách cố định **chưa đạt**.
- Bài học trên web được thử trên 100 ca để riêng. Ca lịch sử của đối tác P03 được dựng sao cho nguồn đổi sau lúc học, để minh họa khi nào bài học có ích.

### Hướng C, đang dùng trong sản phẩm

- So với MEI trước đó: ca sai 100 xuống 48 (cộng ba tình huống), chi phí mỗi ca đúng giảm 6–11%, lượt đọc giảm 7–14%, thêm 61 ca giữ mở.
- B và C ở bảng trên giả định mọi nguồn hỏng đều lộ ở mốc đồng bộ và việc kiểm là miễn phí. Khi 30% không lộ, chi phí của B chỉ giảm 1–7%.
- Phần gom khiếu nại ở dưới đo trước khi có bước kiểm trạng thái. Giờ mỗi ca tự biết nguồn hỏng, nên lợi ích còn lại chủ yếu là soạn một yêu cầu chung.

**Ai cũng có thể sai.** 12.000 ca, bảng phân bổ sai 3%, sổ hóa đơn sai 1%, 2% ca bị sổ giao dịch thiếu dòng. Khi 30% khách nói ngược và 30% biên nhận sai: chỉ đọc nguồn sai 209 ca, Finora so và hỏi lại sai 163, tin luôn lời khách sai 1.073. Đổi lại Finora giữ mở 1.060 ca thay vì 783. Mọi ca sai đều mang nhãn kết luận tạm, không ca nào sai mà im lặng.

**Gemma 4 26B tách ý trong lời khách**

| Bộ câu | Khách nói mấy khoản | Đúng cả bốn ý |
|---|---:|---:|
| 60 câu do GPT 6.2 Sol viết kèm đáp án | 59/60 (từ khóa 34/60) | 59/60 |
| 32 câu khó do nhóm viết | 27/32 | 26/32 |

Câu do mô hình viết thường nói rõ ý hơn người thật, nên số 27/32 đáng tin hơn cho ca khó.

### Gom ca dùng chung sổ, treo ca chờ sổ về

19.200 ca, cấu hình C, 30% nguồn hỏng không lộ khi kiểm trước. Đo thăm dò, không có tiêu chí chốt trước.

| Cách | Chi phí mỗi ca đúng | Chuyển người | Ca sai |
|---|---:|---:|---:|
| C | 6,88 | 8,0% | 89 |
| C, gom 5 ca | 5,20 | 8,0% | 89 |
| C, gom 20 ca | 3,12 | 8,0% | 89 |
| C, treo ca | 5,84 | 2,2% | 97 |
| C, gom 20 ca và treo | 2,06 | 2,2% | 97 |

- Giả định thuận lợi: ca trong nhóm cùng tháng, sổ đã mở dùng lại miễn phí, 60% sổ thiếu sẽ về, thời gian chờ không tính phí.
- Trong phí của C, đọc sổ chiếm 78%, chuyển người 19%, kết luận sai 3%. Kiểm chéo hai nguồn chỉ chiếm 5%.

### Gom khiếu nại cùng nguyên nhân

6.000 ca mỗi dòng (10 seed). "Nhớ" là không đọc lại nguồn mà ít nhất hai ca cùng đối tác vừa thấy hỏng trong 4 giờ, và không ca nào thấy dùng được. Chi phí mỗi ca đúng / ca sai / ca giữ mở:

| Nhóm | Cố định | Cố định, có nhớ | MEI | MEI, có nhớ |
|---|---:|---:|---:|---:|
| Chung nguồn, 3 ca | 7,00 / 69 / 389 | 6,80 / 69 / 389 | 6,76 / 53 / 389 | **6,61** / 53 / 389 |
| Chung nguồn, 5 ca | 6,91 / 58 / 381 | 6,45 / 58 / 381 | 6,70 / 41 / 381 | **6,35** / 41 / 381 |
| Chung nguồn, 10 ca | 7,11 / 76 / 426 | 6,41 / 76 / 426 | 6,91 / 61 / 426 | **6,39** / 61 / 426 |
| Nguồn hỏng ngẫu nhiên, 10 ca | 6,69 / 61 / 337 | 6,77 / 57 / 376 | 6,50 / 49 / 337 | 6,58 / 49 / 363 |

- MEI có nhớ rẻ hơn cố định không nhớ 6%, 8% và 10%, không thêm ca sai khi các ca thật sự chung nguồn.
- Phần lớn lợi ích đến từ việc nhớ: thứ tự cố định có nhớ gần bằng MEI có nhớ ở nhóm 10 ca.
- Nếu nguồn hỏng ngẫu nhiên từng ca thì nhớ có hại: thêm ca giữ mở. Người dùng có nút "Đọc lại mọi nguồn". Giả định các ca chung trạng thái nguồn **chưa được kiểm với dữ liệu thật**.

## Phần mở rộng H1–H7

| | Câu hỏi | Kết quả | Cách làm đơn giản để so |
|---|---|---|---|
| H1 | Tách khoản chênh đúng không? | 27/27 chỉ tiêu, sai 0 đồng, 115 đơn | — |
| H2 | Gợi ý chứng từ có giúp tìm nguyên nhân? | 3/3 lô, **mẫu quá nhỏ** | Đọc theo thứ tự cố định: 2/3, chi phí bằng nhau |
| H3 | Đổi luật ghép thì tìm đủ đơn bị ảnh hưởng? | 58/58, đọc 290 dòng | Tính lại hết: 394 dòng |
| H4 | Chặn được luật sai? | 12/12 luật sai, không chặn nhầm 2 luật đúng | — |
| H5 | Chứng từ đổi thì tìm đủ kết luận bị ảnh hưởng? | 672/672 đơn, 581/581 lần trùng tính lại toàn bộ, đọc 8.593 dòng | Chỉ xem đơn đang cảnh báo: 68/672. Tính lại hết: 182.521 dòng |
| H6 | Có kết luận "đã nhận tiền" khi chưa đủ bằng chứng? | 0 sai, 0 bỏ sót trên 1.868 đơn | Tin tệp đối tác: 570 sai. Thấy mã lô trong sao kê: 221 sai |
| H6 | Có kết luận "đúng số tiền" sai? | 0 sai, 0 bỏ sót | Tin tệp đối tác: 749 sai. Thấy mã lô và đơn không có cảnh báo: 308 sai, 17 bỏ sót |
| H7 | Tính đúng khi đổi phí hoặc hạn trả? | 2.000/2.000 con số, 250 phương án | Đếm ngày lịch thay ngày làm việc: sai ngày ở 5.224/9.340 đơn |

## Ghép đơn với giá trị đơn hàng thật

40.076 đơn thật của một cửa hàng ở Anh, 604 ngày ([Online Retail II](https://doi.org/10.24432/C5CG6D), Chen, UCI, CC BY 4.0). Tổng tiền và
thời điểm là thật. Tệp cổng thanh toán, việc đổi định dạng mã từ giữa kỳ và tỷ giá 33.000 đồng là mô phỏng.

| Cách ghép | Đủ dòng: đúng / sai / giữ lại | Tệp cổng thiếu 5%: đúng / sai / giữ lại |
|---|---:|---:|
| Dò đúng mã | 20.454 / 0 / 19.622 | 19.408 / 0 / 20.668 |
| Số tiền và ngày, lấy khoản đầu | 39.783 / 293 / 0 | 37.802 / 293 / 1.981 |
| Số tiền và ngày, chỉ khi có một khoản | 39.525 / 0 / 551 | 37.566 / 22 / 2.488 |
| Radar với luật đã xác nhận | 40.076 / 0 / 0 | 38.065 / 0 / 2.011 |

Radar được cho đúng luật và mã đơn không trùng, nên đây là trường hợp thuận lợi. Dò theo số tiền cũng khá tốt: điểm hơn của Radar là
không ghép sai khi tệp thiếu dòng, không phải tỷ lệ ghép.

## Lỗi tìm thấy khi đo

- Bộ chấm H6 ban đầu bỏ sót việc mất sao kê một ngày ảnh hưởng mọi lô của ngày đó (7 đơn). Đã sửa bộ chấm, không sửa sản phẩm.
- Bộ chấm H7 lấy giờ đặt hàng thay cho giờ trả tiền xong, lệch một ngày ở đơn sát giờ chốt. Đã sửa bộ chấm.
- Bộ lỗi của H6 do chính nhóm nghĩ ra (12 loại). Lỗi ngoài danh sách này chưa được thử.
- Số dòng đọc của H3 và H5 không gồm chi phí dựng chỉ mục.

## Chạy lại

```
python -B -m scripts.vnpt.mei_bench                      # điều tra khiếu nại, dưới 1 phút
python -B -m scripts.vnpt.mei_group_bench                # gom khiếu nại, dưới 1 phút
python -B -m scripts.vnpt.evaluate --split holdout        # H1–H4
python -B -m scripts.vnpt.evidence_bench --seeds 10       # H5–H7, khoảng 10 giây
python -B -m scripts.vnpt.real_orders --help              # đơn thật
```

## Cả dây chuyền sau đối soát, 1.000 ca (25/12/2026)

Đối soát, luật, agent điều tra và agent phương án chạy với Gemma. **Dữ liệu tự sinh, tỷ lệ loại ca do nhóm chọn, không phải kết quả thực tế.** Bộ sinh ca cần gói dữ liệu mẫu cũ nên không có trong repo này.

| Kết quả | Số ca |
|---|---:|
| Tự đóng đúng | 620 |
| Báo đúng việc, đúng tiền | 134 |
| Agent đề xuất đúng, chờ kế toán duyệt | 81 |
| Agent ghép trúng nhưng căn cứ yếu | 29 |
| Để mở | 127 |
| Kết luận sai, đều do luật khi sổ thiếu dòng mà không khai | 9 |
| Bỏ sót | 0 |

Còn yếu: tiền tip chưa gỡ được ca nào (0/24), bộ chặn câu ra lệnh cho AI bắt nhầm 6 lời nhắn trả gộp, và bài học chưa giúp tăng số ca gỡ được.

## Nghiên cứu liên quan

| Bài | Kết quả chính | Ý nghĩa với Radar |
|---|---|---|
| [FinRCA-Bench](https://arxiv.org/abs/2608.18534), mã MIT | Trên 2.250 ca đối soát tự sinh: luật đạt 84,97%, học máy cổ điển 95,44%. Cùng một mô hình ngôn ngữ, độ đúng tăng từ 2,05% lên 72,44% khi tìm được đúng chứng từ | Ủng hộ việc để luật tính tiền và chọn chứng từ trước khi hỏi AI (H2, H6). Radar học cách sinh dữ liệu và tiêm lỗi, không chép mã |
| [FinBalance](https://arxiv.org/abs/2606.15949), CC BY 4.0 | Sáu mô hình ngôn ngữ đạt cao nhất 46% khi tự lập bảng cân đối từ chứng từ | Ủng hộ nguyên tắc AI không tính số tiền |
| [Ditto](https://github.com/megagonlabs/ditto), Apache-2.0 | Mô hình ghép bản ghi bằng BERT | Ứng viên cho phần gợi ý cặp ghép khi có nhãn thật |

## Dữ liệu mở đã xem

| Bộ dữ liệu | Thật? | Quyền dùng | Quyết định |
|---|---|---|---|
| Online Retail II (UCI) | Thật | CC BY 4.0 | **Đang dùng** |
| [CORD](https://huggingface.co/datasets/naver-clova-ix/cord-v2), 1.000 biên lai Indonesia | Thật | CC BY 4.0 | Dùng được để thử OCR, nhưng không phải tiếng Việt |
| [IBM AML](https://github.com/IBM/AML-Data) | Tự sinh | CDLA-Sharing-1.0 | Chưa cần, hợp với chống rửa tiền hơn |
| [PaySim](https://github.com/EdgarLopezPhD/PaySim) | Tự sinh | GPL-3.0 | Không dùng |
| Olist, đơn và thanh toán ở Brazil | Thật | Nguồn phụ ghi CC BY-NC-SA, chưa kiểm ở trang gốc | Không dùng nếu muốn thương mại |
| Berka (ngân hàng Séc), MC-OCR (biên lai Việt) | Thật | Chưa tìm thấy giấy phép | Chưa dùng |

Chưa tìm thấy bộ dữ liệu mở nào có đủ đơn bán, tệp cổng thanh toán và sao kê của cùng một cửa hàng.

**Chưa huấn luyện mô hình riêng.** Nhãn hiện có do nhóm tự sinh nên mô hình sẽ chỉ học lại quy tắc sinh dữ liệu. CNN hợp với ảnh, không hợp
với bảng giao dịch. Khi có vài nghìn cặp ghép do kế toán xác nhận, nên bắt đầu bằng mô hình cây (LightGBM, giấy phép MIT) để xếp hạng gợi ý.
