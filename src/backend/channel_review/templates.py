"""Reviewed Vietnamese copy for channel reviews. Every figure comes from the released facts.

{G} is the payment group, {P} its partner, {n}/{N} affected orders, {E} separate events, {A} the amount.
"""
from backend.common.labels import PARTNER_VI

_BRANDS = {**PARTNER_VI, 'MOMO': 'MoMo', 'ZALOPAY': 'ZaloPay', 'ONEPAY': 'OnePay', 'TIKTOK': 'TikTok Shop',
           'VIETQR': 'VietQR', 'BANK_TRANSFER': 'ngân hàng'}
_GROUPS = {'CARD': 'thẻ qua {P}', 'EWALLET': 'ví {P}', 'QR_GATEWAY': 'QR qua {P}', 'COD': 'COD qua {P}',
           'ESCROW': 'sàn {P}', 'VIETQR': 'chuyển khoản VietQR', 'TRANSFER': 'chuyển khoản ngân hàng',
           'CASH': 'tiền mặt'}
PLAN_FIELDS = ('current_title', 'current', 'current_effect', 'title', 'owner', 'impact', 'comparison',
               'tradeoff', 'measure')
SHORTFALL, BOOKS = 'merchant_cash_shortfall', 'accounting_adjustment'

CAUSES = {
    'SHIPPING_OMITTED': dict(
        current_title='Bảng kê {P} bỏ sót phí giao hàng khách đã trả',
        current='Khách đã trả phí giao hàng, nhưng bảng kê {P} không tính khoản này ở {n}/{N} đơn, lặp lại qua {E}.',
        current_effect='Cửa hàng đang nhận thiếu {A}. Khoản này nhỏ trên từng đơn nên khó thấy nếu chỉ nhìn tổng tiền về.',
        title='Kiểm tra riêng phí giao hàng trước khi chốt bảng kê {P}',
        owner='Đề nghị {P} tách tiền hàng và phí giao hàng theo từng đơn trên bảng kê. Chỉ chốt bảng kê khi hai khoản '
              'cộng lại bằng số khách đã trả.',
        accountant='Khi nhận bảng kê {P}, ghép theo mã đơn rồi so dòng tiền bán với tiền hàng cộng phí giao hàng. '
                   'Đơn lệch đúng bằng phí giao hàng thì tách ra để tra soát, các đơn khớp vẫn chốt bình thường.',
        impact='Phí giao hàng bị bỏ sót được thấy ngay khi nhận bảng kê. Trong kỳ này, khoản cần {P} giải thích là {A}.',
        comparison='So tổng tiền cả lô chỉ biết là thiếu. So riêng phí giao hàng chỉ ra đúng đơn và đúng khoản.',
        tradeoff='Kế toán thêm một bước cho mỗi bảng kê. Nếu {P} chưa đổi được mẫu, cửa hàng phải tự ghép phí giao hàng '
                 'từ đơn hàng.',
        measure='Số đơn {G} thiếu phí giao hàng ở kỳ tới, so với {n}/{N} đơn hiện nay. Mục tiêu là không còn đơn nào.',
        ask='xin thêm bảng kê mẫu có tách tiền hàng và phí giao hàng theo từng đơn'),
    'PAYOUT_NETTING': dict(
        current_title='{P} trừ tiền phạt ở đơn giao đúng hạn',
        current='{n}/{N} đơn {P} bị trừ tiền phạt qua {E}, trong khi mốc giao thực tế không trễ hơn cam kết.',
        current_effect='Cửa hàng đang nhận thiếu {A}. Chưa biết {P} có căn cứ nào khác để trừ hay không.',
        title='Lưu mốc giao hàng để phản hồi tiền phạt của {P}',
        owner='Giao một người lưu ảnh bàn giao và mốc giao của từng đơn {P} ngay trong ngày. Có bằng chứng sẵn, '
              'cửa hàng khiếu nại được ngay khi bị trừ sai.',
        accountant='Với mỗi bảng kê {P}, lọc các dòng phạt và ghép mã đơn với mốc giao thực tế. Đơn giao đúng hạn thì '
                   'gửi khiếu nại kèm bằng chứng, đơn giao trễ thì ghi nhận chi phí.',
        impact='Mỗi khoản phạt đều được kiểm tra trước khi chấp nhận. Trong kỳ này có {A} cần {P} giải thích, '
               'chưa chắc lấy lại được toàn bộ.',
        comparison='Có sẵn mốc giao hàng thì biết ngay khoản nào nên khiếu nại, không phải tìm lại chứng từ của đơn cũ.',
        tradeoff='Lưu bằng chứng tốn thêm công lúc đóng gói. Đơn giao trễ thật thì vẫn phải chịu phạt.',
        measure='Số đơn {P} bị phạt dù giao đúng hạn ở kỳ tới, so với {n}/{N} đơn hiện nay.'),
    'COD_NOT_REMITTED': dict(
        current_title='{P} chưa chuyển tiền thu hộ của đơn đã giao',
        current='{n}/{N} đơn {P} đã giao và đã thu tiền khách, nhưng quá hạn vẫn chưa thấy tiền về tài khoản.',
        current_effect='Cửa hàng chưa dùng được {A} để nhập hàng hay trả chi phí. Đây là khoản cần đòi, '
                       'chưa kết luận là mất.',
        title='Chốt ngày trả tiền thu hộ với {P} và giảm đơn mới nếu vẫn trễ',
        owner='Thống nhất với {P} ngày chuyển tiền và bảng kê theo từng vận đơn. Nếu kỳ tới vẫn trễ, giảm số đơn COD mới '
              'giao qua {P} cho đến khi họ trả đủ.',
        accountant='Hằng ngày ghép vận đơn đã giao với bảng kê và sao kê. Vận đơn vừa quá hạn thì gửi danh sách cho {P} '
                   'trong ngày, ghi rõ số tiền sau phí.',
        impact='Bạn biết đơn trễ ngay ngày đầu quá hạn để chủ động tiền nhập hàng. Hiện có {A} cần {P} trả lời.',
        comparison='Theo dõi từng vận đơn cho biết chính xác đơn nào trễ. Chỉ nhìn tổng tiền chuyển về thì không thấy.',
        tradeoff='Chuyển đơn sang hãng khác có thể làm cước cao hơn hoặc giao chậm hơn ở một số khu vực. '
                 'Cần hỏi giá trước.',
        measure='Số đơn {P} quá hạn chưa trả tiền ở kỳ tới, so với {n}/{N} đơn hiện nay. '
                'Chỉ tăng đơn trở lại khi không còn đơn quá hạn.'),
    'CHARGEBACK': dict(
        current_title='Tiền thẻ đã về lại bị thu hồi do khách khiếu nại',
        current='{n}/{N} đơn {G} đã có tiền về, sau đó tài khoản bị trừ lại vì tranh chấp thẻ, qua {E}.',
        current_effect='Cửa hàng bị trừ {A}. Nếu hàng đã giao, thiệt hại gồm cả tiền hàng lẫn phí xử lý.',
        title='Lưu bằng chứng giao hàng để phản hồi tranh chấp thẻ đúng hạn',
        owner='Đặt mức giá trị đơn cần gọi xác nhận trước khi giao. Với các đơn này, lưu hóa đơn và biên nhận giao hàng '
              'ngay trong ngày.',
        accountant='Khi sao kê có dòng trừ vì tranh chấp, ghép với đơn gốc ngay trong ngày. Gửi hóa đơn và biên nhận cho '
                   '{P} trước hạn phản hồi, đồng thời ghi riêng tiền bị trừ và phí xử lý.',
        impact='Cửa hàng có đủ hồ sơ để giải trình khi bị khiếu nại. Khoản bị trừ trong kỳ là {A}, '
               'chưa chắc lấy lại được.',
        comparison='Bằng chứng có sẵn từ lúc giao nên phản hồi được ngay, không phải tìm lại khi sắp hết hạn.',
        tradeoff='Gọi xác nhận làm đơn giao chậm hơn, một số khách có thể bỏ mua.',
        measure='Số đơn thẻ bị trừ lại tiền ở kỳ tới so với {n}/{N} đơn hiện nay, và số vụ đã phản hồi đúng hạn.',
        ask='hỏi thêm thời hạn và hồ sơ cần có để phản hồi tranh chấp thẻ'),
    'TRANSFER_UNMATCHED': dict(
        current_title='Tiền chuyển khoản đã về nhưng chưa biết của đơn nào',
        current='{n}/{N} đơn {G} đã có tiền vào tài khoản, nhưng nội dung chuyển khoản không có mã đơn '
                'nên đơn vẫn ở trạng thái chờ.',
        current_effect='{A} đã về mà đơn vẫn hiện chưa trả. Nhân viên dễ nhắc nhầm khách hoặc giữ hàng chưa giao.',
        title='Gắn sẵn mã đơn vào nội dung chuyển khoản',
        owner='Tạo mã QR riêng cho từng đơn, có sẵn số tiền và mã đơn. Khách tự chuyển thì nhân viên gửi nội dung '
              'để khách sao chép.',
        accountant='Cuối ngày lọc các dòng tiền vào không có mã đơn. Chỉ gắn khi số tiền và thời gian khớp với một đơn '
                   'duy nhất, các dòng còn lại để chờ khách xác nhận.',
        impact='Đơn chuyển sang đã trả ngay trong ngày tiền về. Nếu làm từ đầu, {A} trong kỳ này đã không bị treo.',
        comparison='Khách quét mã là có đúng nội dung, không phụ thuộc vào việc khách tự gõ mã đơn.',
        tradeoff='Nhân viên phải tạo mã cho từng đơn. Lúc đông khách mà dùng lại mã chung thì lỗi sẽ lặp lại.',
        measure='Số khoản chuyển khoản thiếu mã đơn ở kỳ tới, so với {n}/{N} đơn hiện nay.',
        ask='xin thêm sao kê mẫu để xem mã đơn có đi kèm từng giao dịch hay không'),
    'FEE_NOT_ACCRUED': dict(
        current_title='Sổ chưa ghi phí {P} đã trừ',
        current='{P} đã trừ phí khi trả tiền, nhưng sổ chưa ghi chi phí này ở {n}/{N} đơn.',
        current_effect='Lãi trên báo cáo đang cao hơn thực tế {A}. Công nợ với {P} cũng còn treo đúng khoản phí này.',
        title='Ghi phí {P} cùng lúc ghi nhận tiền về',
        owner='Chỉ dùng số lãi của kênh này khi phí {P} đã vào sổ. Kỳ nào còn đơn thiếu phí, kế toán báo bạn trước khi '
              'bạn chỉnh giá bán.',
        accountant='Khi ghi tiền về theo bảng kê {P}, ghi luôn dòng phí của từng đơn. Trước khi khóa kỳ, tổng phí trong sổ '
                   'phải bằng tổng phí trên bảng kê.',
        impact='Báo cáo lãi tính đủ phí {P}. Nếu làm từ đầu, chi phí trong kỳ này đã không bị ghi thiếu {A}.',
        comparison='Ghi phí và tiền về trong một bước thì cuối kỳ không phải dò lại các khoản công nợ nhỏ.',
        tradeoff='Phải chờ bảng kê mới ghi đủ phí, nên số lãi xem trong ngày chỉ là tạm tính.',
        measure='Số đơn {G} thiếu phí trong sổ khi khóa kỳ tới, so với {n}/{N} đơn hiện nay.',
        ask='xin thêm bảng kê mẫu có dòng phí riêng cho từng giao dịch'),
    'COMMISSION_NOT_ACCRUED': dict(
        current_title='Sổ chưa ghi hoa hồng {P} đã trừ',
        current='{P} đã giữ hoa hồng trước khi trả tiền, nhưng sổ chưa ghi khoản này ở {n}/{N} đơn.',
        current_effect='Các đơn này trông lãi hơn thực tế {A}. Dựa vào số đó để giảm giá thì dễ giảm quá mức.',
        title='Xem lãi từng đơn {P} sau khi trừ hoa hồng',
        owner='Duyệt giá bán và khuyến mãi trên {P} theo lãi sau hoa hồng. Đơn chưa có hoa hồng trong sổ thì chưa tính '
              'vào báo cáo lãi.',
        accountant='Nhập dòng hoa hồng trên bảng kê {P} theo mã đơn, ghi cùng kỳ với doanh thu. Đơn có doanh thu mà thiếu '
                   'hoa hồng thì xử lý xong mới khóa kỳ.',
        impact='Lãi từng đơn {P} không còn bị tính cao. Nếu làm từ đầu, chi phí trong kỳ này đã không bị ghi thiếu {A}.',
        comparison='Có lãi sau hoa hồng, bạn thấy ngay mặt hàng nào còn đủ lãi để khuyến mãi.',
        tradeoff='Báo cáo lãi có chậm hơn vì phải chờ bảng kê của {P}.',
        measure='Số đơn {P} có doanh thu nhưng thiếu hoa hồng khi khóa kỳ tới, so với {n}/{N} đơn hiện nay.'),
    'WITHHOLDING_NOT_ACCRUED': dict(
        current_title='Sổ chưa ghi khoản {P} khấu trừ trước khi trả tiền',
        current='{P} khấu trừ một phần tiền theo hợp đồng, nhưng sổ chưa ghi khoản này ở {n}/{N} đơn.',
        current_effect='Sổ vẫn báo {P} còn nợ {A} dù khoản này đã bị khấu trừ. Khi cần đối chiếu số đã khấu trừ, '
                       'cửa hàng không có đủ số liệu.',
        title='Tách khoản {P} khấu trừ thành một dòng riêng trong sổ',
        owner='Yêu cầu báo cáo {P} tách riêng tiền hàng, phí và khoản khấu trừ. Hỏi kế toán về tính chất của khoản này '
              'trước khi dùng cho hồ sơ thuế.',
        accountant='Lấy dòng khấu trừ trên bảng kê {P} theo mã đơn, ghi vào mục theo dõi riêng và lưu bảng kê làm chứng từ. '
                   'Cuối kỳ so tổng trên bảng kê với tổng trong sổ.',
        impact='Công nợ với {P} phản ánh đúng số còn phải thu. Nếu làm từ đầu, {A} trong kỳ này đã không bị treo.',
        comparison='Có dòng riêng thì tra được số đã khấu trừ theo từng đơn, không phải cộng lại từ các bảng kê cũ.',
        tradeoff='Thêm một mục phải đối chiếu mỗi kỳ. Ghi nhầm khoản khấu trừ thành phí sẽ làm sai chi phí.',
        measure='Chênh lệch giữa tổng khấu trừ trên bảng kê {P} và trong sổ ở kỳ tới, so với {A} hiện nay.'),
    'STALE_FEE_SCHEDULE': dict(
        current_title='Sổ vẫn tính phí {P} theo biểu phí cũ',
        current='{P} đã thu theo biểu phí đang có hiệu lực, nhưng sổ còn dùng mức của kỳ khác ở {n}/{N} đơn.',
        current_effect='Phí trong sổ lệch {A} so với phí thực trả. Nếu chưa sửa, các đơn mới sẽ tiếp tục lệch.',
        title='Cập nhật biểu phí {P} đúng ngày có hiệu lực',
        owner='Giao một người nhận thông báo đổi phí của {P} và báo kế toán trước ngày áp dụng. Mỗi lần phí đổi, '
              'xem lại giá bán và khuyến mãi của kênh này.',
        accountant='Lưu biểu phí {P} kèm ngày hiệu lực và tính phí theo ngày giao dịch của từng đơn. Sau mỗi lần đổi, '
                   'so đơn đầu tiên với dòng phí trên bảng kê.',
        impact='Phí trong sổ khớp với phí {P} thực thu ngay từ đơn đầu tiên. Nếu làm từ đầu, sổ kỳ này đã không lệch {A}.',
        comparison='Mỗi đơn lấy đúng mức phí theo ngày, không phải sửa hàng loạt sau khi phát hiện lệch.',
        tradeoff='Nhập sai ngày hiệu lực sẽ làm lệch cả nhóm đơn, nên cần người thứ hai kiểm tra lại.',
        measure='Số đơn {G} có phí trong sổ khác bảng kê ở kỳ tới, so với {n}/{N} đơn hiện nay.',
        ask='hỏi thêm ngân hàng báo trước bao lâu khi đổi biểu phí'),
    'PLATFORM_SUBSIDY_MISSING': dict(
        current_title='Sổ chưa ghi phần {P} trợ giá cho đơn hàng',
        current='Tiền {P} trả đã gồm phần sàn trợ giá, nhưng sổ chưa ghi phần này ở {n}/{N} đơn.',
        current_effect='Tiền về trông thừa {A} mà không rõ lý do, còn doanh thu của kênh thì thấp hơn thực tế.',
        title='Ghi riêng phần {P} trợ giá cho từng đơn',
        owner='Khi xem kết quả khuyến mãi, tách phần cửa hàng giảm và phần {P} trợ giá. Chưa tách được thì chưa kết luận '
              'đợt đó lãi hay lỗ.',
        accountant='Lấy dòng trợ giá trên bảng kê {P} theo mã đơn, ghi cùng kỳ với doanh thu của đơn. Chỉ để khoản tiền thừa '
                   'chờ xử lý khi bảng kê không có dòng tương ứng.',
        impact='Bạn thấy đúng doanh thu và phần giảm giá cửa hàng thực chịu. Nếu làm từ đầu, sổ kỳ này đã không thiếu {A}.',
        comparison='Tiền trợ giá có tên và mã đơn, không còn nằm lẫn trong khoản thừa phải giải thích cuối kỳ.',
        tradeoff='Kế toán phải nhập thêm một dòng cho mỗi đơn khuyến mãi, nhất là trong đợt bán lớn.',
        measure='Số đơn {P} có trợ giá trên bảng kê nhưng thiếu trong sổ ở kỳ tới, so với {n}/{N} đơn hiện nay.'),
    'REFUND_NOT_SYNCED': dict(
        current_title='Sổ vẫn ghi là bán được dù khách đã nhận tiền hoàn',
        current='{P} đã hoàn cho khách và trừ vào tiền trả cửa hàng, nhưng {n}/{N} đơn {G} chưa được ghi giảm doanh thu.',
        current_effect='Doanh thu và công nợ đang lệch {A}. Nhìn đơn chưa cập nhật, nhân viên có thể hoàn cho khách '
                       'lần thứ hai.',
        title='Ghi mã hoàn vào đơn trước khi đóng yêu cầu hoàn tiền',
        owner='Giao một người phụ trách hoàn tiền và ghi mã hoàn vào đơn ngay khi thực hiện. Nhân viên khác kiểm tra mã này '
              'trước khi hứa hoàn cho khách.',
        accountant='Hằng ngày ghép mã hoàn trên bảng kê {P} với giao dịch gốc, rồi ghi giảm doanh thu đúng kỳ hoàn. '
                   'Đơn thiếu mã hoàn thì chuyển lại cửa hàng xác nhận.',
        impact='Doanh thu được cập nhật ngay khi hoàn và tránh hoàn trùng. Nếu làm từ đầu, sổ kỳ này đã không lệch {A}.',
        comparison='Đơn, sổ và bảng kê cùng có một mã hoàn, nên ai mở đơn cũng biết đã hoàn hay chưa.',
        tradeoff='Dồn việc hoàn tiền cho một người có thể làm khách chờ lâu hơn khi người đó nghỉ.',
        measure='Số đơn {G} đã hoàn nhưng sổ chưa giảm ở kỳ tới, so với {n}/{N} đơn hiện nay.',
        ask='hỏi thêm cách ghép mã hoàn với giao dịch gốc trên bảng kê'),
}

CHANGES = {
    'change_provider': dict(
        current_title='Cửa hàng giữ lại được ít hơn khi thu qua {P} so với {Q}',
        current='Tính lại đúng {count} đơn theo hợp đồng cửa hàng đang có, phí xử lý là {from_fee} qua {P} '
                'và {to_fee} qua {Q}.',
        current_effect='Tiếp tục thu qua {P}, cửa hàng giữ lại ít hơn {gross} trên lượng đơn này.',
        title='Thử chuyển đơn mới từ {P} sang {Q}',
        owner='Bật {Q} cho đơn mới và vẫn giữ {P} trong lúc thử. Chỉ chuyển hẳn khi khách thanh toán bình thường và '
              'tiền về đủ, đúng hạn.',
        accountant='Đối soát riêng các đơn qua {Q} theo mã giao dịch và bảng kê. Tất toán hết đơn cũ qua {P} trước khi '
                   'ngừng dùng.',
        impact='Lợi ích ròng ước tính {net} cho lượng đơn như kỳ này, sau khi trừ {cost} chi phí chuyển đổi bạn đã nhập.',
        comparison='Hai bên được so trên cùng nhóm đơn. Lịch tiền về của {Q} theo hợp đồng không chậm hơn {P} ở đơn nào.',
        tradeoff='Khách quen dùng {P} có thể bỏ thanh toán. Mất vài đơn là đủ để khoản tiết kiệm không còn.',
        measure='So phí thực trả, tỷ lệ thanh toán thành công và ngày tiền về của {Q} với {P} sau một kỳ. '
                'Dừng thử nếu lợi ích ròng không còn dương.'),
    'add': dict(
        current_title='Có khách chưa mua được vì thiếu cách thanh toán phù hợp',
        current='Bạn đã xác nhận kênh này còn nhu cầu chưa phục vụ. Doanh thu của kênh trong kỳ là {revenue}.',
        current_effect='Theo số bạn nhập, cửa hàng đang bỏ lỡ khoảng {gross} lợi nhuận trong một kỳ như thế này.',
        title='Thử thêm một cách thanh toán cho nhóm khách còn thiếu',
        owner='Mở thêm cách thanh toán khách đang cần ở phạm vi nhỏ và giữ nguyên các cách hiện có. Chỉ mở rộng khi có thêm '
              'đơn mới, không phải khách cũ đổi cách trả.',
        accountant='Yêu cầu bảng kê có mã đơn ngay từ giao dịch đầu tiên. Ghi riêng doanh thu và chi phí của cách thanh toán '
                   'mới để tính đúng phần tăng thêm.',
        impact='Lợi ích ròng ước tính {net}, gồm {gross} lợi nhuận tăng thêm trừ {cost} chi phí. '
               'Đây là số bạn nhập, chưa phải kết quả đo được.',
        comparison='Khách cũ vẫn trả tiền như trước, còn khách đang thiếu cách thanh toán có thể mua được.',
        tradeoff='Thêm một cách thu là thêm một bảng kê phải đối soát. Nếu khách cũ chỉ đổi cách trả, cửa hàng tốn chi phí '
                 'mà không có thêm lãi.',
        measure='Số đơn của khách mới qua cách thanh toán này và lãi còn lại sau chi phí. Dừng thử nếu phần tăng thêm thấp '
                'hơn {cost}.'),
    'drop': dict(
        current_title='Giữ kênh này tốn hơn phần lãi kênh mang lại',
        current='Theo số bạn nhập, ngừng kênh sẽ bớt {gross} chi phí và mất {cost}, gồm lãi của kênh và chi phí ngừng.',
        current_effect='Mỗi kỳ như thế này, giữ kênh khiến cửa hàng thiệt khoảng {net}.',
        title='Ngừng nhận đơn mới ở kênh này theo từng bước',
        owner='Báo khách cách thanh toán thay thế trước, rồi mới ngừng nhận đơn mới. Chỉ đóng hẳn khi đơn cũ, '
              'tiền hoàn và tiền đối tác giữ đều đã tất toán.',
        accountant='Lập danh sách đơn chưa tất toán, khoản hoàn và tiền đối tác còn giữ. Xử lý hết các khoản này '
                   'rồi mới xác nhận đóng kênh và lưu lại bảng kê cuối.',
        impact='Lợi ích ròng ước tính {net} sau khi trừ {cost}. Đây là số bạn nhập, chưa phải kết quả đo được.',
        comparison='Bớt một kênh phải đối soát, trong khi khách vẫn có cách thanh toán thay thế bạn đã xác nhận.',
        tradeoff='Một số khách có thể không chuyển sang cách mới. Doanh thu kênh trong kỳ là {revenue}, '
                 'nên cần theo dõi phần mất thật.',
        measure='Số khách của kênh vẫn mua qua cách thay thế và tổng lãi sau một kỳ. '
                'Mở lại kênh nếu phần lãi mất đi vượt {gross}.'),
}


def money(amount):
    return f'{amount:,} đ'.replace(',', '.')


def partner(code):
    return _BRANDS.get(code, code)


def group(segment):
    """The payment group in running text, without a system code."""
    if 'unknown' in (segment['method'], segment['partner']):
        return 'nhóm chưa rõ cách thanh toán'
    return _GROUPS.get(segment['method'], '{P}').format(P=partner(segment['partner']))


def _sentence(text):
    return text[:1].upper() + text[1:]


def _fill(copy, values):
    return {field: _sentence(text.format(**values)) for field, text in copy.items() if field != 'ask'}


def process_plan(segment, signal):
    """The fixed remedy for one recurring cause, with this cohort's own figures."""
    return _fill(CAUSES[signal['code']], dict(
        G=group(segment), P=partner(segment['partner']), n=signal['affected'], N=signal['total'],
        E=f"{signal['events']} {signal['event_unit']}", A=money(signal['amount_vnd'])))


def change_plan(segments, scenario):
    """An owner scenario with a positive net benefit. Its amounts are never presented as measured results."""
    values = dict(gross=money(scenario['benefit_vnd']), cost=money(scenario['cost_vnd']),
                  net=money(scenario['net_benefit_vnd']),
                  revenue=money(sum(s['metrics']['sales_revenue_vnd']['value'] for s in segments)))
    if scenario['decision'] == 'change_provider':
        values.update(P=partner(scenario['from_partner']), Q=partner(scenario['to_partner']), count=scenario['count'],
                      from_fee=money(scenario['from_fee_vnd']), to_fee=money(scenario['to_fee_vnd']))
    return _fill(CHANGES[scenario['decision']], values)


def _price_reason(scenarios, context):
    """Why no provider change is recommended, in the order an owner would ask."""
    row = next(r for r in scenarios if r['decision'] == 'change_provider')
    if context.get('allow_provider_change') is False or 'change_provider' in context.get('rejected_decisions', ()):
        return 'Bạn đã chọn chưa đổi nhà cung cấp.'
    if 'from_partner' not in row:
        return 'Chưa có báo giá nào cho cùng nhóm giao dịch để chứng minh đổi sẽ lợi hơn.'
    if row['benefit_vnd'] <= 0:
        return 'Trong các hợp đồng cửa hàng đang có, chưa có đối tác nào lợi hơn trên cùng nhóm đơn.'
    gain = (f"Theo hợp đồng đang có, chuyển {row['count']} đơn từ {partner(row['from_partner'])} sang "
            f"{partner(row['to_partner'])} giữ lại thêm {money(row['benefit_vnd'])}")
    if row['cost_vnd'] is None:
        return (gain + '. Chỉ đáng đổi khi chi phí chuyển đổi thấp hơn mức này, và bạn chưa nhập chi phí đó. '
                f"Nếu xét đổi, xin thêm báo giá VPBank trên chính {row['count']} đơn này để so.")
    if row['net_benefit_vnd'] <= 0:
        return gain + f", không bù được {money(row['cost_vnd'])} chi phí chuyển đổi."
    return gain + ', nhưng bạn chưa xác nhận đủ điều kiện để đổi.'


def rationale(decision, scenarios, context, focus):
    if decision == 'process_change':
        signal = focus['signal']
        return (f"Nên giữ kênh này và sửa quy trình, vì cùng một lỗi lặp lại ở {signal['affected']}/{signal['total']} đơn "
                f"{group(focus)}. " + _price_reason(scenarios, context))
    if decision == 'keep':
        return 'Nên giữ cách thu hiện tại và xem lại sau kỳ tiền về kế tiếp. ' + _price_reason(scenarios, context)
    row = next(r for r in scenarios if r['decision'] == decision)
    return (f"Phương án này có lợi ích ròng ước tính cao nhất trong các lựa chọn bạn cho phép, "
            f"{money(row['net_benefit_vnd'])} sau khi trừ {money(row['cost_vnd'])} chi phí.")


def issue_reason(segment, signal):
    return (f"Lỗi này lặp lại ở {signal['affected']}/{signal['total']} đơn {group(segment)}, qua "
            f"{signal['events']} {signal['event_unit']}.")


def shortfall_action(segment):
    """Ask whoever holds the evidence for a missing amount."""
    method, code = segment['method'], segment['partner']
    if 'unknown' in (method, code):
        return 'Tìm chứng từ thanh toán của các đơn này để biết tiền đi qua đâu.'
    if method in ('VIETQR', 'TRANSFER'):
        return 'So sao kê với số khách cần trả, rồi hỏi khách phần còn thiếu.'
    if method == 'COD':
        return f'Gửi danh sách vận đơn cho {partner(code)} và hỏi ngày trả tiền.'
    if method == 'CASH':
        return 'Kiểm tra quỹ cuối ca của các đơn này.'
    return f'Gửi chứng từ cho {partner(code)} để tra soát từng đơn.'


def keep_review(kind, segment, value, review_on, shortfall=None):
    """What keeping the channel depends on: one weak point, one action, one condition and a date.

    Customer money leads. The channel's largest missing amount is still named, so it is never hidden behind it.
    """
    name, amount = group(segment), money(value)
    signal = segment.get('signal')
    if signal and (kind == 'recurring' or kind == 'shortfall' and signal['dimension'] == SHORTFALL
                   and signal['amount_vnd'] == value):
        plan = process_plan(segment, signal)
        weak, action = plan['current_title'] + '.', plan['title'] + '.'
        condition = f'Lỗi này không lặp lại ở các đơn {name} mới.'
    elif kind == 'excess':
        weak = f'Cửa hàng nhận thừa {amount} từ {name} so với số phải nhận, có thể là tiền của khách.'
        action = 'Kiểm tra khách có trả trùng hoặc chưa được hoàn tiền không, rồi xử lý trước các việc khác.'
        condition = 'Phần tiền thừa đã hoàn cho khách hoặc có lý do rõ ràng.'
    elif kind == 'shortfall':
        weak = f'{_sentence(name)} còn thiếu {amount} so với số phải nhận.'
        action = shortfall_action(segment)
        condition = 'Khoản thiếu đã về đủ hoặc có lý do rõ ràng, và không phát sinh thêm đơn thiếu.'
    elif kind == 'late':
        weak = f"{value}/{segment['timing']['due_orders']} đơn {name} có tiền về trễ."
        action = f"Hỏi {partner(segment['partner'])} lý do trễ và lịch trả tiền cho các đơn mới."
        condition = 'Các đơn mới có tiền về đúng hạn.'
    elif kind == 'exception':
        weak = f"{value}/{segment['metrics']['order_count']['value']} đơn {name} còn sai lệch cần làm rõ."
        action = 'Mở từng đơn trong Đối soát và bổ sung chứng từ còn thiếu.'
        condition = 'Các đơn này đã có kết luận và không xuất hiện sai lệch mới.'
    else:
        weak = 'Chưa thấy sai lệch trong kỳ này. Điểm còn thiếu là báo giá để so chi phí.'
        action = 'Tiếp tục đối soát theo từng bảng kê và xin báo giá cho cùng nhóm giao dịch.'
        condition = 'Tiền tiếp tục về đủ, đúng hạn và chưa có báo giá nào lợi hơn sau mọi chi phí.'
    if kind == 'excess' and shortfall:
        weak += f" Riêng {group(shortfall)} còn thiếu {money(shortfall['metrics']['open_shortfall_vnd']['value'])}."
        action += ' Song song: ' + shortfall_action(shortfall)[:1].lower() + shortfall_action(shortfall)[1:]
    basis = (f'Khi các đơn {name} mới đã đi hết một kỳ tiền về' if review_on else 'Sau kỳ đối soát kế tiếp')
    return dict(weak_point=weak, action=action, condition=condition, review_on=review_on, review_basis=basis,
                customer_money=kind == 'excess')


def vpbank_note(segment, option, service, code=None):
    """Name the nearest VPBank option and what is missing, or say plainly why there is none."""
    channel, method, name = segment['channel'], segment['method'], group(segment)
    if segment['partner'] == 'VPBANK':
        return 'Nhóm này đang dùng VPBank nên không có phương án VPBank khác để so.'
    if method == 'CASH':
        return 'Không có dịch vụ VPBank tương đương vì cửa hàng tự thu tiền mặt. MerchantQR chỉ là lựa chọn thêm cho khách muốn chuyển khoản.'
    if option is None:
        return 'Chưa rõ cách thanh toán của nhóm này nên chưa chọn được dịch vụ VPBank để so.'
    product = option['product']
    if method == 'COD':
        return (f'VPBank không có dịch vụ thay hãng thu hộ khi giao hàng. {product} chỉ hợp với khách chịu trả trước. '
                'Cần báo giá và thử trên nhóm khách đó trước khi giảm COD.')
    if method == 'ESCROW':
        return (f"VPBank không có dịch vụ thay việc {name} giữ và trả tiền. {product} chỉ dùng cho đơn khách mua thẳng "
                'trên website của cửa hàng.')
    if option['status'] != 'incomplete' or not service:
        if channel == 'POS' and method in ('EWALLET', 'QR_GATEWAY'):
            return (f'Dịch vụ VPBank gần nhất là {product}, nhưng khách phải chuyển khoản bằng mã QR thay cho {name}. '
                    'Cần báo giá và hỏi khách có chấp nhận hay không.')
        return f'Chưa có tài liệu chứng minh {product} thay được {name}. Cần báo giá và xác nhận phạm vi trước khi so.'
    paid = segment.get('ordinary_payouts') or {}
    if paid.get('base_vnd') and paid['fee_vnd']:
        rate = f"{paid['fee_vnd'] * 100 / paid['base_vnd']:.2f}".replace('.', ',')
        price = (f"{_sentence(name)} đang tốn {money(paid['fee_vnd'])} phí trên {money(paid['base_vnd'])}, khoảng {rate}%. "
                 'Cần báo giá VPBank và chỉ đổi khi tổng chi phí thấp hơn mức này, tiền về không chậm hơn.')
    elif paid.get('base_vnd'):
        price = (f'{_sentence(name)} hiện không mất phí xử lý. Cần báo giá VPBank và chỉ đổi khi việc đối soát dễ hơn '
                 'mà không phát sinh thêm chi phí.')
    else:
        price = 'Chưa đủ đơn để tính phí hiện tại. Cần báo giá VPBank trước khi so.'
    ask = CAUSES[code].get('ask') if code else None
    capability = service['capability_vi'][:1].lower() + service['capability_vi'][1:]
    return ' '.join(filter(None, (f'Dịch vụ VPBank gần nhất là {product}, {capability}', price,
                                  ask and f'Khi xin báo giá, {ask}.')))


def owner_questions(scenarios, context, segment, option):
    """Only answers that could change the decision."""
    rows = {row['decision']: row for row in scenarios}
    change, questions = rows['change_provider'], []
    if (context.get('allow_provider_change') is not False and change['cost_vnd'] is None
            and (change['benefit_vnd'] or 0) > 0):
        questions.append(f"Chuyển từ {partner(change['from_partner'])} sang {partner(change['to_partner'])} "
                         'tốn bao nhiêu cho cài đặt, tích hợp và hướng dẫn nhân viên?')
    if option and option['status'] == 'incomplete' and context.get('allow_provider_change') is not False:
        questions.append(f'VPBank báo giá, lịch tiền về và mẫu bảng kê thế nào cho {group(segment)}?')
    if context.get('allow_new_channel') and rows['add']['net_benefit_vnd'] is None:
        questions.append('Thêm cách thanh toán mới sẽ mang lại bao nhiêu lợi nhuận tăng thêm và tốn bao nhiêu?')
    if context.get('allow_drop') and rows['drop']['net_benefit_vnd'] is None:
        questions.append('Ngừng kênh này sẽ bớt được chi phí nào, mất bao nhiêu lãi, và khách chuyển sang cách trả nào?')
    return questions
