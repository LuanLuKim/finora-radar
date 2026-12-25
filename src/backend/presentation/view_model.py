"""Presentation view model (C13 side): project an engine release into what the screens show.

It never decides money. Every amount, code, date and counterparty comes from the release; this module only
chooses Vietnamese wording and groups records per screen. Buyer PII is not read: order summaries use product
names only.

Bundle schema ``finora-ui/2``: ``{schema, as_of, engine_version, merchants, releases, stores, cases, flows, bills}``;
each store also carries ``orders`` (every sales order of the merchant) for the order lookup.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

from backend.financial_intelligence.context import EvaluationContext
from backend.contracts.cases import BOOKS_CODES, case_refs
from backend.financial_intelligence.model import Dim, FinancialStateRelease

SCHEMA = "finora-ui/2"

PROVIDER = {"GHN": "GHN", "GHTK": "GHTK", "JNT": "J&T", "MOMO": "MoMo", "ZALOPAY": "ZaloPay", "VNPAY": "VNPAY",
            "ONEPAY": "OnePay", "VIETQR": "VietQR", "BANK_TRANSFER": "Chuyển khoản", "SHOPEE": "Shopee",
            "TIKTOK": "TikTok Shop", "LAZADA": "Lazada", "GRABFOOD": "GrabFood", "SHOPEEFOOD": "ShopeeFood",
            "CASH": "Tiền mặt"}
CHANNEL_GROUP = {"COD": "Thu hộ COD", "CARD": "Thẻ", "EWALLET": "Ví điện tử", "QR_GATEWAY": "QR cổng",
                 "VIETQR": "Chuyển khoản", "TRANSFER": "Chuyển khoản", "CASH": "Tiền mặt"}
MARKETPLACE_METHODS = {"ESCROW"}
BOOKS_TITLES = {
    "FEE_NOT_ACCRUED": ("Phí cổng chưa ghi vào sổ", "Phí trên bảng kê đúng hợp đồng, tiền đã về, nhưng sổ chưa ghi chi phí."),
    "STALE_FEE_SCHEDULE": ("Sổ đang dùng biểu phí cũ", "Bảng kê đúng biểu phí hiện hành, sổ vẫn tính theo phiên bản hợp đồng trước."),
    "COMMISSION_NOT_ACCRUED": ("Hoa hồng sàn chưa ghi vào sổ", "Sàn đã trừ hoa hồng đúng hợp đồng, sổ chưa ghi nên công nợ còn treo."),
    "WITHHOLDING_NOT_ACCRUED": ("Khoản khấu trừ sàn chưa ghi vào sổ", "Sàn đã khấu trừ đúng hợp đồng mô phỏng, sổ chưa ghi."),
    "PLATFORM_SUBSIDY_MISSING": ("Trợ giá sàn chưa ghi doanh thu", "Tiền trợ giá đã về nhưng đang treo trên 3387 thay vì ghi doanh thu."),
    "REFUND_NOT_SYNCED": ("Đã hoàn tiền nhưng sổ chưa đảo", "Cổng đã hoàn khách và trừ vào payout, doanh thu trong sổ chưa được đảo."),
    "ORDER_MAPPING_ERROR": ("Giao dịch gắn nhầm đơn", "Mã đơn trên OMS khác mã đơn phía cổng. Theo mã cổng, tiền thuộc đơn khác."),
    "TRANSFER_UNMATCHED": ("Tiền chuyển khoản chưa gắn vào đơn", "Báo có đã khớp duy nhất với đơn theo số tiền, thời gian và tên người chuyển, cần cấn công nợ."),
    "ENG_BOOKS_MISMATCH": ("Bút toán lệch chứng từ", "Số ghi trên sổ khác bảng kê, hoặc sổ cái khác sổ chi tiết phải thu. Tiền không thiếu."),
}


def transfer_title(rule_id: str | None) -> str:
    return 'Tiền về chưa rõ của đơn nào' if rule_id == 'DX-TRF-03' else 'Một khoản tiền khớp nhiều đơn'


# Câu mô tả của engine là tiếng Anh, đầy thuật ngữ; người dùng đọc câu dưới đây (khóa là rule_id).
FINDING_VI = {
    "BK-GL-01": "Sổ cái ghi khác sổ chi tiết phải thu của cùng đơn. Kiểm tra tài khoản hạch toán.",
    "DX-DUP-02": "Số tiền thu vượt giá trị đơn sau khi trừ các khoản đã hoàn.",
    "DX-CANC-02": "Đơn đã hủy vẫn còn tiền cần đối chiếu với khách.",
    "DX-BATCH-01": "Cần đối chiếu các dòng chi tiết, tổng lô và giao dịch trên sao kê.",
    "DX-SUB-01": "Bảng kê thiếu phần trợ giá dự kiến. Kiểm tra điều kiện hưởng trợ giá của sàn.",
    "CV-01": "Chưa đủ giấy tờ để kết luận đơn này.",
    "CV-02": "Chứng từ khác có nhắc tới giao dịch này, nhưng sổ đang thiếu dòng. Chưa kết luận.",
    "DX-MAP-01": "Phần mềm bán hàng và cổng thanh toán ghi khoản tiền này cho hai đơn khác nhau. Tạm tính theo cổng thanh toán.",
    "DX-PART-01": "Hàng đã giao nhưng khách mới trả một phần tiền.",
    "DX-PART-02": "Hàng đã giao nhưng tổng tiền khách đã trả ít hơn giá trị đơn.",
    "DX-TRF-02": "Một khoản tiền vào tài khoản khớp số tiền và ngày của nhiều đơn. Chưa đủ căn cứ chọn đơn nào.",
    "DX-TRF-03": "Hàng đã giao, đơn còn chờ chuyển khoản. Có tiền khách chuyển vào quanh ngày đó nhưng chưa rõ trả cho đơn nào.",
    "DX-TRF-01": "Ngân hàng đã nhận một khoản chuyển khoản khớp với đơn này, chỉ cần gắn tiền vào đơn.",
    "DX-TRF-04": "Khách chuyển nhiều hơn giá trị đơn. Đơn này đã đủ tiền, phần dư đang để riêng chờ xử lý.",
    "DX-FPS-01": "Cửa hàng ghi là đã thu tiền, nhưng không có giao dịch thành công và ngân hàng cũng không nhận được tiền.",
    "DX-NOCAP-01": "Đơn này chưa được thanh toán.",
    "DX-DUP-01": "Khách bị trừ tiền hai lần cho cùng một đơn.",
    "DX-CANC-01": "Đơn đã hủy nhưng tiền chưa trả lại cho khách.",
    "DX-CB-01": "Đối tác thanh toán đã trừ lại tiền của đơn này từ tài khoản cửa hàng.",
    "DX-COD-01": "Đơn vị giao hàng đã thu tiền của khách nhưng quá hạn vẫn chưa chuyển cho cửa hàng.",
    "DX-LATE-01": "Khách đã trả tiền nhưng quá hạn cửa hàng vẫn chưa nhận được.",
    "DX-TRANSIT-01": "Tiền chưa đến hạn về tài khoản, chưa cần làm gì.",
    "DX-HOLD-01": "Đối tác đang giữ khoản tiền này và đã quá hạn trả.",
    "DX-TRANSIT-02": "Đối tác đang tạm giữ khoản tiền này, chưa quá hạn.",
    "DX-SHIP-01": "Đối tác trả thiếu đúng bằng phí giao hàng khách đã trả.",
    "DX-FEE-01": "Đối tác trừ phí cao hơn mức trong hợp đồng.",
    "DX-NET-01": "Bảng kê có dòng phạt. Cần kiểm tra mốc tính phạt trong hợp đồng.",
    "DX-RES-01": "Số tiền nhận được lệch so với hợp đồng và chưa rõ vì sao.",
    "BK-FEE-01": "Đối tác đã trừ phí nhưng sổ kế toán chưa ghi.",
    "BK-FEE-02": "Sổ kế toán đang tính phí theo hợp đồng cũ.",
    "BK-GEN-01": "Số phí trong sổ kế toán khác với số đối tác đã trừ.",
    "BK-COMM": "Sàn đã trừ hoa hồng nhưng sổ kế toán chưa ghi.",
    "BK-WITH": "Sàn đã khấu trừ một khoản nhưng sổ kế toán chưa ghi.",
    "BK-SUB-01": "Tiền sàn trợ giá đã về nhưng sổ kế toán chưa tính vào doanh thu.",
    "BK-REF-01": "Đã hoàn tiền cho khách nhưng sổ kế toán vẫn tính doanh thu của đơn này.",
    "DX-CASH-01": "Đếm tiền mặt cuối ngày bị thiếu. Tạm ghi vào đơn tiền mặt lớn nhất hôm đó.",
    "DX-CASH-02": "Đếm tiền mặt cuối ngày bị thiếu, dù hôm đó không có đơn trả tiền mặt.",
}


def ddmm(d) -> str:
    return d.strftime("%d/%m") if d else ""


def vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".") + " ₫"


def initials(name: str) -> str:
    words = [w for w in name.split() if w[:1].isalpha()]
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper() if words else "FN"


def method_label(pay) -> str:
    if pay is None:
        return "Chưa có thanh toán"
    prov, meth = pay.get("provider_code"), pay.get("method_code")
    name = PROVIDER.get(prov, prov)
    if meth == "COD":
        return f"COD · {name}"
    if meth == "CARD":
        return f"Thẻ · {name}"
    if meth == "EWALLET":
        return f"Ví {name}"
    if meth == "QR_GATEWAY":
        return f"QR · {name}"
    return name


def channel_name(pay) -> str:
    meth = pay.get("method_code")
    return PROVIDER.get(pay.get("provider_code")) if meth in MARKETPLACE_METHODS else CHANNEL_GROUP.get(meth, meth)


# ------------------------------------------------------------------------------------------ per merchant
class MerchantView:
    def __init__(self, ctx: EvaluationContext, rel: FinancialStateRelease):
        snap = ctx.snapshot
        self.snap, self.rel, self.mid = snap, rel, snap.merchant_id
        self.case_refs = case_refs(rel)
        self.orders = {o.key: o for o in snap.records("sales_orders")}
        self.pays = defaultdict(list)
        resolved = {l.source.key: l.target.key for l in rel.links if l.relation == "payment->order" and l.status == "confirmed"}
        for p in snap.records("payments"):
            if p.key in resolved:
                self.pays[resolved[p.key]].append(p)
        self.lines = defaultdict(list)
        for ol in snap.records("order_lines"):
            self.lines[ol.get("order_id")].append(ol)
        self.state = {s.order_id: s for s in rel.orders}
        self.fin = {f.finding_key: f for f in rel.findings}
        self.impacts = defaultdict(list)
        for i in rel.impact_items:
            self.impacts[i.impact_key.rsplit(":", 2)[0]].append(i)
        self.obl = {o.obligation_id: o for o in rel.obligations}
        self.policy = ctx.policy
        self.as_of = rel.as_of
        m = next(iter(snap.records("merchants")), None)
        self.merchant = m

    # -- order helpers
    def pay(self, oid):
        ps = sorted(self.pays.get(oid, ()), key=lambda p: ((p.get("completed_at") or p.get("initiated_at")).isoformat(), p.key))
        ok = [p for p in ps if p.get("status") in ("success", "collected_by_carrier")]
        return (ok or ps or [None])[0]

    def summary(self, oid) -> str:
        names = [l.get("product_name") for l in sorted(self.lines.get(oid, ()), key=lambda x: x.key) if l.get("product_name")]
        if not names:
            return "Đơn hàng"
        head = ", ".join(names[:2])
        return head + (f" +{len(names) - 2} món" if len(names) > 2 else "")

    def bill(self, oid, note=""):
        o, p = self.orders[oid], self.pay(oid)
        t = (p.get("completed_at") or p.get("initiated_at")) if p else o.get("order_time")
        return [ddmm(t), t.strftime("%H:%M"), self.summary(oid), method_label(p), note]

    def party(self, oid, f=None) -> str:
        if f is not None:
            for oid_ in f.obligation_ids:
                cp = self.obl[oid_].counterparty
                if cp and cp not in ("customer", "merchant_finance", "store", "pos"):
                    return PROVIDER.get(cp, cp)
        p = self.pay(oid)
        return PROVIDER.get(p.get("provider_code"), p.get("provider_code")) if p else "Cửa hàng"

    def amount(self, f, dim: Dim) -> int:
        return sum(i.amount_vnd or 0 for i in self.impacts.get(f.finding_key, ()) if i.dimension is dim)

    # -- cases
    def build(self):
        cases, flows, bills = {}, {}, {}
        for ref in self.case_refs:
            oid = ref.case_key
            if oid.startswith('BOOKS-'):
                continue
            if oid.startswith('BATCH-'):
                finding = next(self.fin[key] for key in ref.finding_keys if self.fin[key].code == ref.primary_code)
                cases[oid] = dict(shop=self.mid, title=f"Lô {finding.scope_id} chưa khớp",
                                  party="Đối soát", type="unknown", icon="search", code=finding.code,
                                  amount=ref.amount_at_stake_vnd, stage="needs", approval=1, evidence="record",
                                  description=FINDING_VI[finding.rule_id], need="đối chiếu bảng kê chi tiết, tổng lô và sao kê",
                                  choices=["Yêu cầu đối chiếu lô"])
                continue
            st = self.state[oid]
            fs = [self.fin[key] for key in ref.finding_keys]
            exc = [item for item in fs if item.is_exception and item.code not in BOOKS_CODES]
            if exc:
                primary = next(item for item in exc if item.code == ref.primary_code)
                case, flow = self.money_case(oid, st, primary, exc)
                cases[oid], flows[oid] = case, flow
                bills[oid] = self.bill(oid, case.get("note", ""))
            elif st.primary_code == "IN_TRANSIT":
                case, flow = self.transit_case(oid, st, next(f for f in fs if f.code == "IN_TRANSIT"))
                cases[oid], flows[oid] = case, flow
                bills[oid] = self.bill(oid)
            elif st.primary_code == "ENG_AMBIGUOUS_MATCH":
                rule = next((f.rule_id for f in fs if f.code == "ENG_AMBIGUOUS_MATCH"), "DX-TRF-02")
                cases[oid] = {"shop": self.mid, "title": transfer_title(rule), "party": "Đối soát",
                              "type": "unknown", "icon": "search", "amount": ref.amount_at_stake_vnd, "stage": "needs",
                              "approval": 1, "evidence": "none", "description": FINDING_VI[rule],
                              "need": "nội dung chuyển khoản hoặc biên nhận của khách để biết tiền thuộc đơn nào",
                              "choices": ["Xin chứng từ phân biệt"]}
                bills[oid] = self.bill(oid)
            elif st.money_state == "unknown":
                cases[oid] = {"shop": self.mid, "title": "Chưa đủ dữ liệu để kết luận", "party": "Nguồn dữ liệu",
                              "type": "unknown", "icon": "search", "amount": None, "stage": "needs", "approval": 1,
                              "evidence": "none", "description": "Thiếu nguồn dữ liệu cần thiết nên Finora chưa kết luận về tiền của đơn này.",
                              "need": "bổ sung bảng kê quyết toán hoặc sao kê ngân hàng còn thiếu",
                              "choices": ["Yêu cầu bổ sung dữ liệu"]}
                bills[oid] = self.bill(oid)
        for ref in self.case_refs:
            if not ref.case_key.startswith('BOOKS-'):
                continue
            code, cid = ref.primary_code, ref.case_key
            items = sorted((self.fin[key].scope_id, key) for key in ref.finding_keys)
            title, desc = BOOKS_TITLES[code]
            rows = []
            for oid, key in items:
                f = self.fin[key]
                gap = self.amount(f, Dim.ACCOUNTING) or abs(self.amount(f, Dim.ALLOCATION)) or self.amount(f, Dim.UNAPPLIED)
                rows.append([oid, self.summary(oid), method_label(self.pay(oid)), gap])
            cases[cid] = {"shop": self.mid, "title": title, "party": "Sổ kế toán", "type": "books", "icon": "book",
                          "amount": None, "orders": rows, "stage": "proposed", "approval": 2, "evidence": "record",
                          "description": f"{desc} Có {len(rows)} đơn cần rà soát, tách biệt với trạng thái thu tiền.",
                          "choices": ["Lập hồ sơ để kế toán rà soát sổ"], "code": code}
            flows[cid] = ["Tiền không lệch, sổ chưa khớp",
                          [["Thu tiền", "ok", "Đã đối chiếu với bảng kê và sao kê"], ["Ghi sổ", "bad", f"{len(rows)} đơn chưa khớp"],
                           ["Kế toán đối chiếu sổ", "wait", "Cần 2 người duyệt"]],
                          f"Tiền không thiếu. Lệch nằm ở sổ: {len(rows)} đơn."]
        return cases, flows, bills

    def money_case(self, oid, st, f, exc):
        e = st.expected
        o = self.orders[oid]
        party = self.party(oid, f)
        short = sum(self.amount(x, Dim.SHORTFALL) for x in exc)
        refund = st.customer_refund_gross_vnd
        code = f.code
        due = f.details.get("due_with_grace") or e.due_with_grace
        p = self.pay(oid)
        paid = (p.get("amount_vnd") if p else None) or o.get("customer_payable_vnd") or 0
        when = (p.get("completed_at") or p.get("initiated_at")) if p else o.get("order_time")
        evidence = "none" if f.verification_status != "record_backed" else "record"
        base = {"shop": self.mid, "party": party, "stage": "detected", "approval": 1, "evidence": evidence, "code": code}
        steps_pay = ["Khách thanh toán", "ok", f"{ddmm(when)} · {vnd(paid)}"]
        if code == "COD_NOT_REMITTED":
            c = {**base, "title": f"{party} chưa nộp tiền thu hộ", "type": "short", "icon": "truck", "amount": short,
                 "description": f"{party} đã thu {vnd(paid)}. Sau phí, cửa hàng còn phải nhận {vnd(short)}. Hạn nộp hết {ddmm(due)}, đến 02/12 chưa có báo có.",
                 "choices": [f"Tra soát với {party}", "Theo dõi thêm và đặt lịch nhắc"]}
            fl = [f"Đã giao, {party} thu hộ {vnd(paid)}", [["Giao hàng và thu tiền", "ok", f"{ddmm(o.get('order_time'))} · {vnd(paid)}"],
                  [f"{party} nộp lại tiền", "bad", f"Hết hạn {ddmm(due)}, chưa nộp"], ["Tiền về tài khoản", "bad", "Chưa thấy báo có đến 02/12"]],
                  f"Kẹt ở bước {party} nộp lại tiền thu hộ, đã quá hạn từ {ddmm(due)}."]
        elif code in ("SETTLEMENT_LATE", "PROVIDER_HOLD"):
            hold = code == "PROVIDER_HOLD"
            c = {**base, "title": f"{party} {'đang giữ tiền' if hold else 'chưa trả tiền đơn'}", "type": "short",
                 "icon": "warning" if hold else "wallet", "amount": short,
                 "description": (f"Giao dịch bị {party} giữ ({f.details.get('hold_reason') or 'chưa rõ lý do'}) và đã quá hạn nội bộ {ddmm(due)}."
                                 if hold else f"Giao dịch thành công nhưng chưa có dòng quyết toán. Hết hạn kể cả ân hạn ngày {ddmm(due)}."),
                 "choices": [f"Soạn hồ sơ tra soát {party}", "Đề nghị đối tác bổ sung bảng kê"]}
            fl = ["Khách đã trả", [steps_pay, [f"{party} quyết toán", "bad", f"Quá hạn từ {ddmm(due)}"], ["Tiền về tài khoản", "bad", "Chưa thấy báo có đến 02/12"]],
                  f"Kẹt ở bước {party} quyết toán cho cửa hàng, đã quá hạn."]
        elif code == "PAYOUT_NETTING":
            c = {**base, "title": f"Đối chiếu khoản phạt của {party}", "type": "short", "icon": "warning",
                 "amount": short, "description": f"Tiền về thấp hơn dự kiến {vnd(short)}. "
                 "Giờ giao khách chưa đủ để kết luận khoản phạt đúng hay sai.",
                 "choices": [f"Xin {party} căn cứ tính phạt và hạn khiếu nại", "Đối chiếu chứng từ bàn giao"]}
            fl = ["Bảng kê có khoản phạt", [steps_pay, [f"{party} quyết toán", "bad", "Cần xác minh mốc tính phạt"],
                  ["Tiền về tài khoản", "ok", f"Thấp hơn dự kiến {vnd(short)}"]],
                  "Kiểm tra hợp đồng dùng giờ bàn giao cho hãng hay giờ giao khách."]
        elif code == "FEE_OVERCHARGE" and e.rail_basis == "domestic_fallback":
            note = " ".join(e.assumptions)
            c = {**base, "title": "Cần xác minh loại thẻ", "type": "short", "icon": "card", "amount": short,
                 "stage": "needs", "note": note, "need": "xác nhận loại thẻ và biểu phí",
                 "description": f"{note} Dự kiến sau phí {vnd(e.contractual_net_vnd)}, chênh cần kiểm {vnd(short)}.",
                 "choices": ["Xin xác nhận loại thẻ và biểu phí"]}
            fl = ["Phí chờ xác minh", [steps_pay, [f"{party} quyết toán", "wait", note]], note]
        elif code in ("FEE_OVERCHARGE", "SHIPPING_OMITTED"):
            title = {"FEE_OVERCHARGE": f"{party} trừ phí cao hơn hợp đồng", "SHIPPING_OMITTED": f"{party} trả thiếu tiền ship"}[code]
            why = {"FEE_OVERCHARGE": "Phí thực trừ cao hơn biểu phí hiệu lực", "SHIPPING_OMITTED": "Dòng bán chỉ có tiền hàng, thiếu phí ship khách đã trả"}[code]
            c = {**base, "title": title, "type": "short", "icon": "card" if code == "FEE_OVERCHARGE" else "warning", "amount": short,
                 "description": f"{why}. Cửa hàng nhận thiếu {vnd(short)}.", "choices": [f"Đề nghị {party} hoàn phần chênh", "Bổ sung bảng kê chi tiết"]}
            if evidence == "none":
                c["need"] = "xác nhận loại thẻ (nội địa hay quốc tế) để chọn đúng biểu phí"
            fl = ["Đã quyết toán nhưng thiếu", [steps_pay, [f"{party} quyết toán", "bad", why], ["Tiền về tài khoản", "ok", f"Về thiếu {vnd(short)}"]],
                  f"Kẹt ở bước {party} quyết toán: thiếu {vnd(short)}."]
        elif code == "PARTIAL_PAYMENT":
            c = {**base, "party": "Khách hàng", "title": "Khách thanh toán thiếu", "type": "short", "icon": "wallet", "amount": short,
                 "description": f"Đã giao hàng, khách mới trả {vnd(paid)}. Còn thiếu {vnd(short)}.", "choices": ["Nhắc khách thanh toán phần còn lại", "Xuất điều chỉnh nếu đồng ý giảm giá"]}
            fl = ["Đã giao, khách trả một phần", [["Khách thanh toán", "bad", f"Mới trả {vnd(paid)}"], ["Tiền về tài khoản", "ok", "Phần đã trả"]], f"Khách còn nợ {vnd(short)}."]
        elif code == "FALSE_PAYMENT_SUCCESS":
            c = {**base, "title": "Máy báo đã thu nhưng không có tiền", "type": "short", "icon": "warning", "amount": short,
                 "description": f"OMS và sổ ghi đã thu {vnd(short)}, nhưng cổng không có giao dịch thành công và sao kê không có báo có.",
                 "choices": ["Đối chiếu log máy với cổng", "Xin xác nhận giao dịch, chưa thu lại"]}
            fl = ["Sổ ghi đã thu, tiền không có", [["Khách thanh toán", "bad", "Cổng không ghi nhận thành công"], ["Tiền về tài khoản", "bad", "Không có báo có"]],
                  "Kẹt ngay bước thanh toán: không có giao dịch thành công."]
        elif code in ("CHARGEBACK", "CASH_DRAWER_SHORT"):
            cash = code == "CASH_DRAWER_SHORT"
            day = f.details.get("business_date")
            c = {**base, "party": "Thu ngân" if cash else party, "title": f"Két tiền mặt thiếu ngày {ddmm(day)}" if cash else f"{party} trừ tiền tranh chấp thẻ",
                 "type": "loss", "icon": "wallet" if cash else "card", "amount": short,
                 "description": (f"Kiểm quỹ ngày {ddmm(day)} thiếu {vnd(short)} so với POS. Báo cáo gắn vào đơn tiền mặt lớn nhất trong ngày."
                                 if cash else f"{party} đã ghi nợ {vnd(short)} cho tranh chấp của đơn này."),
                 "choices": ["Truy ca thu ngân, lập biên bản"] if cash else ["Lập hồ sơ khiếu nại trong hạn", "Ghi nhận dự phòng"]}
            fl = ["Đã mất tiền", [steps_pay, ["Đối chiếu", "bad", "Thiếu quỹ" if cash else "Bị ghi nợ tranh chấp"]], f"Đã mất {vnd(short)}."]
        elif code in ("DUPLICATE_CAPTURE", "CANCEL_NOT_REFUNDED"):
            dup = code == "DUPLICATE_CAPTURE"
            held = -st.open_exposure_vnd if st.open_exposure_vnd and st.open_exposure_vnd < 0 else 0
            c = {**base, "title": "Khách bị trừ tiền hai lần" if dup else "Đơn đã hủy nhưng chưa hoàn tiền", "type": "refund", "icon": "refund",
                 "amount": refund, "approval": 2,
                 "description": f"{'Khách bị thu thêm' if dup else 'Đơn đã hủy, khách đã trả'} {vnd(refund)}. Cửa hàng đang giữ {vnd(held)} sau phí. Hồ sơ hoàn tiền kèm rà soát sổ cần hai người duyệt.",
                 "choices": ["Lập hồ sơ hoàn tiền và rà soát sổ"]}
            fl = ["Tiền của khách đang ở cửa hàng", [steps_pay, ["Khách bị thu lần 2" if dup else "Đơn bị hủy", "bad", vnd(refund)],
                  ["Hoàn tiền cho khách", "bad", "Chưa có chứng từ hoàn"]], f"Tiền của khách đang nằm ở cửa hàng, chưa hoàn lại {vnd(refund)}."]
        else:
            c = {**base, "title": FINDING_VI.get(f.rule_id, f.summary), "type": "unknown", "icon": "search", "amount": short or None, "description": FINDING_VI.get(f.rule_id, f.summary),
                 "choices": ["Đối chiếu chứng từ"]}
            fl = ["Cần đối chiếu", [["Đối chiếu", "wait", f.rule_id]], FINDING_VI.get(f.rule_id, f.summary)]
        c["trail"] = [x for x in [[ddmm(when), "Khách thanh toán" if code != "COD_NOT_REMITTED" else "Đã giao và thu tiền", method_label(p)],
                                  [ddmm(e.expected_payout_date or e.investigation_payout_date), "Ngày tiền về dự kiến", "Theo hợp đồng và lịch làm việc"] if (e.expected_payout_date or e.investigation_payout_date) else None,
                                  [ddmm(due), "Hết ân hạn", "SLA + 1 ngày làm việc"] if due else None,
                                  ["02/12", "Chốt dữ liệu", f"{len(f.evidence)} chứng từ đối chiếu"]] if x]
        return c, fl

    def transit_case(self, oid, st, f):
        e = st.expected
        party = self.party(oid, f)
        due = f.details.get("due_with_grace") or e.due_with_grace
        expected = e.expected_payout_date or e.investigation_payout_date or due
        c = {"shop": self.mid, "title": f"Tiền {party} còn trong hạn", "party": party, "type": "transit", "icon": "clock",
             "amount": st.transit_vnd, "stage": "watch", "approval": 0, "evidence": "record", "code": "IN_TRANSIT",
             "description": f"Dự kiến về {ddmm(expected)}. Còn trong hạn đến {ddmm(due)}. Finora kiểm lại ngày {ddmm(st.recheck_on)}.",
             "expected": expected.isoformat() if expected else None,
             "trail": [[ddmm(expected), "Ngày tiền về dự kiến", "Theo hợp đồng"], [ddmm(due), "Hết ân hạn", "Còn trong hạn tại mốc 02/12"]]}
        fl = ["Đã thanh toán, chờ quyết toán", [["Khách thanh toán", "ok", "Đã ghi nhận"], [f"{party} quyết toán", "wait", f"Dự kiến {ddmm(expected)}"],
              ["Tiền về tài khoản", "wait", "Chờ quyết toán"]], f"Chưa có vấn đề. Còn trong hạn đến {ddmm(due)}, Finora kiểm lại ngày {ddmm(st.recheck_on)}."]
        return c, fl

    # -- money buckets and channels
    def store(self, cases):
        received_rows = []
        for oid, st in sorted(self.state.items()):
            p = self.pay(oid)
            amt = st.attributed_receipt_vnd or 0
            if p is not None and p.get("method_code") == "CASH" and st.money_state == "received":
                amt = st.expected.investigation_net_vnd or 0
            if amt:
                b = self.bill(oid)
                received_rows.append([oid, b[0], b[1], b[2], b[3], amt])
        received = sum(r[5] for r in received_rows)
        transit = sum(s.transit_vnd for s in self.state.values())
        short = sum(c["amount"] for c in cases.values() if c["type"] in ("short", "loss") and c["amount"])
        loss = sum(c["amount"] for c in cases.values() if c["type"] == "loss" and c["amount"])
        refund = sum(s.customer_refund_gross_vnd for s in self.state.values())
        total = received + transit + short
        waits = [[cid, f"{c['party']} quyết toán", c["amount"], c["expected"]] for cid, c in sorted(cases.items())
                 if c["type"] == "transit"]
        channels = self.channels()
        expensive = channels[0][0] if channels else ""
        m = self.merchant
        return {"name": m.get("trade_name") or self.mid, "initials": initials(m.get("trade_name") or ""),
                "location": f"{m.get('industry_name') or ''} · {m.get('city') or ''}", "received": received,
                "transit": transit, "short": short, "loss": loss, "refund": refund,
                "receivedShare": (f"{received / total * 100:.1f}%".replace(".", ",") if total else "0%"),
                "provider": "VPBank EcomPay" if any(c[0] in PROVIDER.values() and c[0] not in CHANNEL_GROUP.values() for c in channels[:1]) else "VPBank MerchantQR",
                "expensive": expensive, "waits": waits, "channels": channels, "receivedRows": received_rows,
                "releaseId": self.rel.release_id, "profile": self.profile()}

    def profile(self) -> dict:
        """Merchant record for the profile screen. The bank account number is cut to its last four digits here."""
        m = self.merchant
        bank = next(iter(self.snap.records("bank_accounts")), None)
        number = str((bank.get("account_no") if bank else None) or m.get("bank_account_no") or "")
        day = self.as_of.date() if hasattr(self.as_of, "date") else date.fromisoformat(str(self.as_of)[:10])
        iso = lambda value: value.isoformat() if hasattr(value, "isoformat") else value or None
        terms = sorted((c for c in self.policy.contracts if c.merchant_id == self.mid and c.effective_on(day)),
                       key=lambda c: c.contract_id)
        return {
            "legalName": m.get("legal_name"), "tradeName": m.get("trade_name"), "businessType": m.get("business_type"),
            "taxId": m.get("mst"), "industry": m.get("industry_name"), "city": m.get("city"),
            "district": m.get("district"), "address": m.get("address"),
            "vatRegistered": str(m.get("vat_registered")) in ("1", "True"), "sizeBand": m.get("size_band"),
            "channels": [c for c in str(m.get("channels") or "").split("|") if c],
            "contactEmail": m.get("contact_email"), "onboardedDate": iso(m.get("onboarded_date")),
            "bank": {"name": (bank.get("bank_name") if bank else None) or m.get("bank_name"),
                     "accountLast4": number[-4:],
                     "accountName": (bank.get("account_name") if bank else None) or m.get("bank_account_name"),
                     "currency": bank.get("currency") if bank else None,
                     "openingDate": iso(bank.get("opening_date")) if bank else None,
                     "openingBalance": bank.get("opening_balance_vnd") if bank else None},
            "contracts": [{"provider": c.provider_code, "method": c.method_code, "rail": c.rail_code,
                           "percentBps": c.percent_bps, "fixedFee": c.fixed_fee_vnd, "commissionBps": c.commission_bps,
                           "paymentFeeBps": c.payment_fee_bps, "withholdingBps": c.withholding_bps,
                           "slaDays": c.sla_business_days, "cutoffHour": c.cutoff_hour,
                           "from": c.effective_from.isoformat()} for c in terms],
        }

    def orders_table(self, cases: dict) -> list[list]:
        """Every sales order of the merchant, newest first:
        [id, dd/mm, HH:MM, summary, method, payable, money_state, books_state, primary_code, received, case_id]."""
        books_case = {}
        for cid, c in cases.items():
            for row in c.get("orders") or ():
                books_case.setdefault(row[0], cid)
        rows = []
        for oid, o in self.orders.items():
            st = self.state.get(oid)
            t = o.get("order_time")
            rows.append([oid, ddmm(t), t.strftime("%H:%M") if t else "", self.summary(oid), method_label(self.pay(oid)),
                         o.get("customer_payable_vnd") or 0, st.money_state if st else "unknown",
                         st.books_state if st else "unknown", st.primary_code if st else "NONE",
                         (st.attributed_receipt_vnd or 0) if st else 0,
                         oid if oid in cases else books_case.get(oid), t.isoformat() if t else ""])
        rows.sort(key=lambda r: (r[11], r[0]), reverse=True)
        return [r[:11] for r in rows]

    def channels(self):
        agg = defaultdict(lambda: {"sales": 0, "fees": 0, "days": []})
        for oid, st in self.state.items():
            p = self.pay(oid)
            if p is None or p.get("status") not in ("success", "collected_by_carrier"):
                continue
            g = agg[channel_name(p)]
            g["sales"] += p.get("amount_vnd") or 0
            comps = st.expected.components or {}
            g["fees"] += -sum(comps.get(k, 0) for k in ("payment_fee", "commission", "withholding", "shipping_fee"))
        for key, m in self.rel.metrics["by_provider_method"].items():
            prov, meth = key.split("/")
            name = PROVIDER.get(prov) if meth in MARKETPLACE_METHODS else CHANNEL_GROUP.get(meth, meth)
            if m["settlement_bd_median"] is not None and name in agg:
                agg[name]["days"].extend([m["settlement_bd_median"]] * max(1, m["settlement_n"]))
        rows = []
        for name, g in agg.items():
            days = sorted(g["days"])[len(g["days"]) // 2] if g["days"] and name not in ("Chuyển khoản", "Tiền mặt") else None
            rows.append([name, g["sales"], g["fees"], days])
        if not any(r[0] == "QR cổng" for r in rows):
            qr = [c for c in self.policy.contracts if c.method_code == "QR_GATEWAY"]
            rows.append(["QR cổng", 0, 0, qr[0].sla_business_days if qr else 1, qr[0].percent_bps if qr else 0])
        else:
            qr = next(r for r in rows if r[0] == "QR cổng")
            if qr[3] is None:
                qr[3] = 1
        rows.sort(key=lambda r: (r[0] == "QR cổng", -r[2], -r[1], r[0]))
        return rows


def merchant_order(mids, featured: tuple[str, ...] = ()) -> list[str]:
    """Featured merchants first (deployment configuration, e.g. the demo pair), then the rest by id."""
    return sorted(mids, key=lambda m: (m not in featured, featured.index(m) if m in featured else 0, m))


def merchant_bundle(ctx: EvaluationContext, rel: FinancialStateRelease) -> dict:
    """View model of one merchant: store (with all orders), cases, flows and bills keyed for the bundle."""
    mv = MerchantView(ctx, rel)
    c, fl, b = mv.build()
    store = mv.store(c)
    store["orders"] = mv.orders_table(c)
    return {"store": store, "cases": c, "flows": fl, "bills": b}


def build_bundle(per_merchant: dict[str, dict], releases: dict[str, str], as_of: datetime, engine_version: str,
                 featured: tuple[str, ...] = ()) -> dict:
    """Combine merchant bundles into the ``finora-ui/2`` document."""
    mids = merchant_order(per_merchant, featured)
    data = {"schema": SCHEMA, "as_of": as_of.date().isoformat(), "engine_version": engine_version,
            "source": "C01 ingest -> C02 evaluate", "releases": {m: releases[m] for m in mids}, "merchants": mids,
            "stores": {}, "cases": {}, "flows": {}, "bills": {}}
    for mid in mids:
        mb = per_merchant[mid]
        data["stores"][mid] = mb["store"]
        for part in ("cases", "flows", "bills"):
            data[part].update({f'{key}-{mid}' if key.startswith('BOOKS-') else key: value
                               for key, value in mb[part].items()})
    return data
