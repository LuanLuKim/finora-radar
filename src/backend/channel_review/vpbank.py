"""Map scoped collection needs to a dated VPBank product snapshot."""
from backend.policy_catalog.vpbank import QR_PAYMENT_SOURCE, VPBankProfile


_CARD_TARIFF = ('https://www.vpbank.com.vn/-/media/vpbank-latest/tai-lieu-bieu-mau/'
                'bieu-mau/sme/bieu-phi-cac-dich-vu-chap-nhan-thanh-toan-the.pdf')
_SEPAY = 'https://sepay.vn/blog/sepay-hop-tac-cung-vpbank-tich-hop-cong-thanh-toan-ecompay/'


def fee_reference(alt):
    """A separately scoped public example for the UI, never an offer for the current rail."""
    channel, method, product = (alt.get(k) for k in ('channel', 'method', 'product'))
    if (not alt.get('sources') or alt.get('partner') == 'VPBANK' or method == 'CASH'
            or not product or product_fit(channel, method)[0] != product
            or alt.get('status') not in ('incomplete', 'no_direct_equivalent')):
        return None
    if product == 'MerchantQR':
        return dict(scope='qr_payment', url=QR_PAYMENT_SOURCE, from_date='2026-01-01', through='2026-12-31')
    if product not in ('EcomPay', 'POS/SmartPOS'):
        return None
    online = product == 'EcomPay'
    # Ordinary merchants below 10,000 transactions/month. Card use in Vietnam only.
    result = dict(scope='web_card' if online else 'pos_card', from_date='2024-08-01',
                  url=_CARD_TARIFF + ('#page=2' if online else '#page=1'),
                  napas_bps=70, napas_fixed_vnd=1500 if online else 0,
                  international_bps=[140, 160] if online else [120, 220],
                  international_fixed_vnd=3000 if online else 0)
    if online:
        result.update(monthly_per_mid_vnd=700000, volume_below=10000, higher_volume_fixed_vnd=2000,
                      partner_example=dict(name='SePay', url=_SEPAY, date='2025-11-06',
                                           settlement='T+1', bps=220, fixed_vnd=2200))
    else:
        result.update(rental_vnd={'POS 3G': 176000, 'SmartPOS': 220000})
    return result


def public_terms(alt):
    """Dated examples, separate from the merchant's quote and net benefit."""
    if alt.get('status') != 'incomplete' or not alt.get('sources'):
        return None
    rail = alt['channel'], alt['method'], alt['product']
    pos = rail == ('POS', 'CARD', 'POS/SmartPOS')
    if pos or rail == ('WEB','CARD','EcomPay'):
        return dict(kind='tariff', effective_from='2024-08-01', url=_CARD_TARIFF+('#page=1' if pos else '#page=2'),
                    title='Biểu phí nhận thẻ tại quầy' if pos else 'Biểu phí nhận thẻ trực tuyến',
                    notes=['Áp dụng cho đơn vị chấp nhận thẻ triển khai mới từ 01/08/2024. Tỷ lệ dưới đây chưa gồm VAT.',
                           'Trong Việt Nam, ghi nợ NAPAS 0,7%, thẻ quốc tế ' + ('1,2–2,2%.' if pos else '1,4–1,6%.'),
                           'Ngoài Việt Nam, thẻ quốc tế 2,4–3,0%.',
                           'Thuê mỗi máy một tháng, đã gồm VAT, 176.000 đ với POS 3G hoặc 220.000 đ với SmartPOS. Xác nhận điều kiện miễn thuê.'
                           if pos else 'Đơn vị thông thường trả thêm 1.500 đ/giao dịch nội địa. Thẻ quốc tế thêm 3.000 đ/giao dịch dưới 10.000 giao dịch/tháng, 2.000 đ khi vượt ngưỡng. Cần hỏi ở đúng ngưỡng. Duy trì thẻ quốc tế 700.000 đ/MID/tháng. Kiểm tra phí token nếu có.'])
    if alt['product'] == 'MerchantQR' and alt['method'] == 'VIETQR':
        return dict(kind='promotion', title='Chương trình QR Payment năm 2026',
                    url=QR_PAYMENT_SOURCE,
                    notes=['VPBank công bố Zero Fee cho đơn vị đăng ký QR Payment trong năm 2026. Cần xác minh loại mã, nguồn tiền, thời hạn và phí được miễn. Không mặc định áp dụng cho VietQR chuyển khoản.'])
    return None


def product_fit(channel: str, method: str) -> tuple[str | None, bool]:
    """Return the preferred product key and whether the fit is direct."""
    if method in {"VIETQR", "TRANSFER"}:
        return "MerchantQR", True
    if channel == "POS" and method == "CARD":
        return "POS/SmartPOS", True
    if channel == "WEB" and method in {"CARD", "EWALLET", "QR_GATEWAY"}:
        return "EcomPay", True
    if method == "COD":
        return ("EcomPay" if channel == "WEB" else "MerchantQR"), False
    if channel == "POS" and method in {"EWALLET", "QR_GATEWAY"}:
        return "MerchantQR", False
    if method in {"EWALLET", "CARD", "QR_GATEWAY", "ESCROW"}:
        return "EcomPay", False
    return None, False


def focused_comparison(comparisons, channel, focus):
    """A missing cash or in-house comparator must never borrow a different rail."""
    return next((row for row in comparisons if row.get("channel") == channel and
                 all(row.get(key) == focus[key] for key in ("method", "partner"))), None)


def comparison(segment: dict, decision: str, profile: VPBankProfile | None, *, peers=()) -> dict | None:
    """Compare only evidenced fit; do not invent terms or imply an offer."""
    channel, method, partner = segment["channel"], segment["method"], segment["partner"]
    if method == "CASH" or partner == "VPBANK":
        return None
    product, direct = product_fit(channel, method)
    if product is None:
        return None
    if profile and direct:
        direct = method in profile["methods"] and (not profile["channels"] or channel in profile["channels"])
    metrics = segment["metrics"]
    if not profile:
        difference = "Chưa xác minh được phạm vi sản phẩm trong tài liệu VPBank."
    elif direct:
        difference = {
            "MerchantQR": "MerchantQR cho phép khách quét mã để chuyển khoản. Cần kiểm tra mã đơn trên sao kê.",
            "POS/SmartPOS": "POS và SmartPOS nhận thẻ tại quầy. Cần kiểm tra chi phí thiết bị và cách xuất bảng kê.",
            "EcomPay": "EcomPay nhận thanh toán trực tuyến. Cần kiểm tra khả năng tích hợp và dữ liệu trả về theo đơn.",
        }[product]
    elif method == "COD":
        difference = f"{product} có thể hỗ trợ trả trước, không thay thu hộ lúc giao hàng hay việc hãng chuyển tiền thu hộ."
    elif method == "ESCROW":
        difference = "EcomPay phù hợp thanh toán trên web riêng, không thay cơ chế giữ tiền hoặc bảo vệ đơn của sàn."
    elif channel == 'POS' and method in ('EWALLET', 'QR_GATEWAY'):
        difference = "MerchantQR hỗ trợ quét mã tại quầy. Chưa xác nhận khách có thể dùng đúng ví hoặc cổng đang dùng."
    else:
        difference = "Chưa chứng minh có phương án thay thế tương đương cho cách thu hiện tại."
    result = dict(product=profile["product"] if profile else product, channel=channel, method=method, partner=partner,
                  decision=decision, order_count=metrics.get('order_count', {}).get('value'),
                  top_choice=None, ranking_status='insufficient_comparable_evidence',
                  comparator=dict(role='incumbent', provider=partner if partner != 'unknown' else None),
                  comparison=difference,
                  status=("incomplete" if direct or (product and not profile) else "no_direct_equivalent"),
                  status_reason=("Chưa xác minh báo giá, cam kết chuyển tiền, điều kiện đăng ký hoặc bảng kê đối chiếu của VPBank cho cửa hàng này."
                                 if profile else "Chưa có hồ sơ sản phẩm VPBank phù hợp để đối chiếu."),
                  when_better=["Xác minh điều kiện đăng ký và thử trên cùng nhóm khách.",
                               "Chỉ ưu tiên nếu tổng chi phí sau tích hợp thấp hơn hoặc tiền về sớm hơn "
                               "mà vẫn đối soát được từng đơn và khách vẫn thanh toán thuận tiện."],
                  sources=[dict(path=profile["source"], observed_on=profile["as_of"])] if profile else [],
                  incumbent_fee_bps=metrics["effective_fee_bps"],
                  incumbent_settlement_days=metrics["settlement_business_days"],
                  vpbank_fee_bps=dict(value=None, basis="assumed", unit="bps"),
                  vpbank_settlement_days=dict(value=None, basis="assumed", unit="business_days"))
    if direct and profile:
        # One all-in ceiling for migrating the whole comparable checkout mix.
        # This is the incumbent contract cost, never a VPBank quote.
        sample = [s.get('ordinary_payouts', {}) for s in (peers or [segment])
                  if s['channel'] == channel and s['partner'] != 'VPBANK'
                  and product_fit(channel, s['method']) == (product, True) and s['method'] in profile['methods']]
        totals = {key: sum(row.get(key, 0) for row in sample)
                  for key in ('count', 'base_vnd', 'fee_vnd', 'assumed_rails')}
        if totals['base_vnd'] > 0:
            rate = totals['fee_vnd'] * 100 / totals['base_vnd']
            result['break_even'] = dict(totals, percent=round(rate, 6), basis='incumbent_contract',
                                        scope='channel_product')
            limit = f"{rate:.2f}%".replace('.', ',')
            amount = f"{totals['fee_vnd']:,} đ / {totals['base_vnd']:,} đ".replace(',', '.')
            note = (f"Nhóm {channel} có thể so với {product}, {totals['count']} đơn thường. "
                    f"Phí xử lý hiện tại {amount}, hòa vốn khoảng {limit}. "
                    "Chỉ ưu tiên khi tổng phí và chi phí tích hợp phân bổ thấp hơn mức này, "
                    "tiền về và tỷ lệ thanh toán thành công không kém hơn."
                    if totals['fee_vnd'] else
                    "Phí xử lý hiện tại bằng 0 đ. Chỉ ưu tiên khi lợi ích đo được bù hơn toàn bộ chi phí mới.")
            if totals['assumed_rails']:
                note += ' Mẫu có giả định thẻ nội địa. Cần xác minh trước khi so giá.'
            result['when_better'] = [note, 'Cần báo giá VPBank, xác minh điều kiện đăng ký và đối soát từng đơn.']
    if method == "COD":
        result["when_better"].insert(0, "Chỉ áp dụng với khách chấp nhận trả trước. Giữ COD ở nơi vẫn cần.")
    elif method == "ESCROW":
        result["when_better"].insert(0, "Chỉ áp dụng cho giao dịch riêng mà cửa hàng kiểm soát bước thanh toán.")
    return result
