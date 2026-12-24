"""Clean payment world: orders, captures, refunds, batches, credits and books. Faults are added by injectors.py.

The method (clean world first, invariants, then traced mutations) follows the published FinRCA-Bench methodology.
The code and the domain are our own: money collected for a merchant, not money a buyer pays to a vendor.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from random import Random

VN = timezone(timedelta(hours=7))
DAY = timedelta(days=1)
UNIT = 10_000
HOLIDAYS = {date(2026, 9, 2)}
CUTOFF, SLA_DAYS, GRACE_DAYS = 17, 1, 1
CARD_V2 = date(2026, 11, 1)
CARD_BPS = {1: 180, 2: 220}
OPENING_BALANCE = 50_000_000


@dataclass(frozen=True)
class Sale:
    """One order with one intended capture. Observed problems are explicit fields, never a label."""
    merchant_id: str
    store_id: str
    rail: str
    amount: int
    at: datetime
    slot: str                         # stable identity before numbering
    code: str = ''                    # reference the shop printed
    partner_code: str = ''            # reference the partner reports
    refund: int = 0
    extra_fee: int = 0
    captures: int = 1
    settled: bool = True              # the partner put it in a batch
    batch_tag: str = ''               # keeps some orders in a batch of their own
    credited: bool = True             # the bank shows the batch


@dataclass
class World:
    split: str
    seed: int
    config: dict
    merchants: list[dict]
    sales: list[Sale]
    mutations: list[dict] = field(default_factory=list)
    stray_credits: list[dict] = field(default_factory=list)


def rng_for(seed: int, *stage: str) -> Random:
    """Each stage draws from its own stream, so adding one stage never shifts another."""
    return Random(int.from_bytes(sha256('|'.join([str(seed), *stage]).encode()).digest()[:8], 'big'))


def working(day: date) -> bool:
    return day.weekday() < 5 and day not in HOLIDAYS


def plus_working(day: date, count: int) -> date:
    while count:
        day += DAY
        count -= working(day)
    return day


def payout_day(at: datetime) -> date:
    day = at.date()
    if not working(day) or at.hour >= CUTOFF:
        day = plus_working(day, 1)
    return plus_working(day, SLA_DAYS)


def split_total(rng: Random, total: int, count: int) -> list[int]:
    """Whole multiples of UNIT that add up to the total exactly."""
    units = total // UNIT
    if total % UNIT or units < count:
        raise ValueError('total cannot be split into whole units')
    weights = [rng.lognormvariate(0, .55) for _ in range(count)]
    parts = [max(1, int(units * w / sum(weights))) for w in weights]
    parts[parts.index(max(parts))] += units - sum(parts)
    return [part * UNIT for part in parts]


def _moment(rng: Random, start: date, end: date) -> datetime:
    day = start + rng.randrange((end - start).days + 1) * DAY
    return datetime(day.year, day.month, day.day, rng.randrange(8, 21), rng.randrange(60), tzinfo=VN)


def _merchant_plan(rng: Random, mid: str, split: str) -> dict:
    """Random composition for dev and holdout. Totals are not tuned to the demo figures."""
    size = lambda low, high: rng.randrange(low, high) * UNIT
    return dict(merchant_id=mid, name=f'Cửa hàng mô phỏng {mid[-3:]}', stores=[f'S{mid[-3:]}-01', f'S{mid[-3:]}-02'],
                card_v1=size(900, 2500), card_v2=size(900, 2500), qr_received=size(3000, 6000), orders=[6, 6, 18],
                refund=size(10, 40), pending=[size(20, 200) for _ in range(rng.randrange(1, 4))],
                late=[size(20, 200) for _ in range(rng.randrange(1, 4))],
                claimed=[size(20, 200) for _ in range(rng.randrange(1, 4))], overcharge=rng.randrange(1, 9) * 5_000,
                duplicate=size(20, 120) if split == 'holdout' else 0,
                stray=size(20, 120) if split == 'holdout' else 0, named=False)


def plans(config: dict, split: str, seed: int) -> list[dict]:
    return [item if isinstance(item, dict) else _merchant_plan(rng_for(seed, split, item, 'plan'), item, split)
            for item in config['splits'][split]]


def build_clean(config: dict, split: str, seed: int) -> World:
    merchants, sales = plans(config, split, seed), []
    for plan in merchants:
        mid, rng = plan['merchant_id'], rng_for(seed, split, plan['merchant_id'], 'sales')
        store = lambda: plan['stores'][rng.randrange(len(plan['stores']))]

        def add(rail, amounts, start, end, slot, **extra):
            for number, amount in enumerate(amounts):
                sales.append(Sale(mid, store(), rail, amount, _moment(rng, start, end), f'{mid}/{slot}/{number}', **extra))

        n1, n2, nq = plan['orders']
        add('CARD', split_total(rng, plan['card_v1'], n1), date(2026, 9, 3), date(2026, 10, 30), 'card1')
        add('CARD', split_total(rng, plan['card_v2'], n2), CARD_V2, date(2026, 11, 24), 'card2')
        named = []
        if plan['named']:
            # Q1 fits the changed code, Q2 also lacks a confirmed fee, Q3 is from before the change.
            named = [('q1', 4_200_000, datetime(2026, 10, 3, 10, 5, tzinfo=VN), '123'),
                     ('q2', 2_350_000, datetime(2026, 10, 6, 11, 20, tzinfo=VN), '999'),
                     ('q3', 3_100_000, datetime(2026, 9, 29, 15, 40, tzinfo=VN), '456')]
        refund_sale = max(plan['refund'] * 2, UNIT * 2)
        rest = plan['qr_received'] - refund_sale - sum(row[1] for row in named)
        sales += [Sale(mid, plan['stores'][0], 'VIETQR', amount, at, f'{mid}/{slot}/0', code=code)
                  for slot, amount, at, code in named]
        add('VIETQR', split_total(rng, rest, nq), date(2026, 9, 3), date(2026, 11, 24), 'qr')
        add('VIETQR', [refund_sale], date(2026, 11, 3), date(2026, 11, 20), 'returned', refund=plan['refund'])
        add('VIETQR', plan['late'], date(2026, 11, 16), date(2026, 11, 20), 'november')
        when = datetime(2026, 11, 18, 10, rng.randrange(30), tzinfo=VN)     # one batch, before the cutoff
        sales += [Sale(mid, store(), 'VIETQR', amount, when + timedelta(minutes=7 * i), f'{mid}/shared/{i}',
                       batch_tag='shared') for i, amount in enumerate(plan['claimed'])]
        # Captured on the last working day of the period: the payout is not due yet.
        sales += [Sale(mid, store(), 'VIETQR', amount, datetime(2026, 12, 2, 9 + i, 15, tzinfo=VN), f'{mid}/recent/{i}')
                  for i, amount in enumerate(plan['pending'])]
        if plan.get('duplicate'):
            add('CARD', [plan['duplicate']], date(2026, 11, 3), date(2026, 11, 20), 'twice')
    sales.sort(key=lambda s: (s.merchant_id, s.at, s.slot))
    out, used = [], defaultdict(set)
    for sale in sales:
        used[sale.merchant_id].add(sale.code)
    for sale in sales:
        code = sale.code
        if not code:
            code = str(500_000 + int(sha256(f'{seed}|{sale.slot}'.encode()).hexdigest()[:8], 16) % 400_000)
            while code in used[sale.merchant_id]:
                code = str(int(code) + 1)
            used[sale.merchant_id].add(code)
        out.append(replace(sale, code=code, partner_code=code))
    return World(split, seed, config, merchants, out)


def order_id(world: World, index: int) -> str:
    base = {'demo': 510_000, 'dev': 610_000, 'holdout': 710_000}[world.split]
    return f'ORD-{base + index + 1}'


def card_version(day: date) -> int:
    return 2 if day >= CARD_V2 else 1


def fee_of(sale: Sale) -> int:
    """Contract fee of one capture. QR carries no fee in this synthetic schedule."""
    if sale.rail != 'CARD':
        return 0
    return (sale.amount * CARD_BPS[card_version(sale.at.date())] + 5000) // 10000


def iso(day: date, hour: int, minute: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=VN).isoformat()


def render(world: World) -> dict[str, list[dict]]:
    """Write one world as source tables. It only sees recorded facts, never the name of a fault."""
    t, as_of = defaultdict(list), datetime.fromisoformat(world.config['as_of'])
    partner = world.config['partner']['id']
    account = lambda mid: 'SYN' + mid[-3:]
    for plan in world.merchants:
        mid, title = plan['merchant_id'], plan['name']
        t['merchants'].append(dict(merchant_id=mid, legal_name=title, trade_name=title, business_type='household',
            mst=f'SYN-{mid[-3:]}', industry_code='RETAIL', industry_name='Bán lẻ', city='Thành phố mô phỏng',
            vat_registered=0, size_band='small', bank_name='Ngân hàng mô phỏng', bank_account_no=account(mid),
            bank_account_name=title, onboarded_date='2026-08-01', channels='POS'))
        t['bank_accounts'].append(dict(merchant_id=mid, bank_name='Ngân hàng mô phỏng', account_no=account(mid),
            account_name=title, currency='VND', opening_date='2026-09-01', opening_balance_vnd=OPENING_BALANCE))
        shared = dict(merchant_id=mid, provider_code=partner, fixed_fee_vnd=0, commission_bps=0, payment_fee_bps=0,
                      withholding_bps=0, sla_business_days=SLA_DAYS, cutoff_hour=CUTOFF, notes='Hợp đồng mô phỏng')
        t['merchant_provider_contracts'] += [
            dict(shared, contract_id=f'CTR-{mid[-3:]}-QR', rail_code='VIETQR', method_code='VIETQR',
                 effective_from='2026-08-01', effective_to='', percent_bps=0),
            dict(shared, contract_id=f'CTR-{mid[-3:]}-CARD-1', rail_code='CARD_DOM', method_code='CARD',
                 effective_from='2026-08-01', effective_to='2026-10-31', percent_bps=CARD_BPS[1]),
            dict(shared, contract_id=f'CTR-{mid[-3:]}-CARD-2', rail_code='CARD_DOM', method_code='CARD',
                 effective_from='2026-11-01', effective_to='', percent_bps=CARD_BPS[2])]

    batches = defaultdict(list)
    for index, sale in enumerate(world.sales):
        oid, day, n = order_id(world, index), sale.at.date(), index + 1
        keys = dict(order_id=oid, merchant_id=sale.merchant_id)
        due = payout_day(sale.at)
        arrived = sale.settled and due <= as_of.date() and iso(due, 16) <= as_of.isoformat()
        fee = fee_of(sale) + sale.extra_fee
        done = (sale.at + timedelta(minutes=2)).isoformat()
        t['sales_orders'].append(dict(**keys, channel_code='POS', channel_order_ref=sale.code,
            order_time=sale.at.isoformat(), fulfillment_status='delivered',
            promise_deliver_by=(sale.at + DAY).isoformat(), delivered_at=(sale.at + timedelta(minutes=30)).isoformat(),
            oms_payment_status='paid', oms_settlement_status='settled' if arrived and sale.credited else 'pending',
            oms_paid_amount_vnd=sale.amount, currency='VND', gmv_vnd=sale.amount, discount_merchant_vnd=0,
            discount_platform_vnd=0, shipping_customer_vnd=0, shipping_merchant_vnd=0, seller_basis_vnd=sale.amount,
            customer_payable_vnd=sale.amount, vat_rate_bps=0, vat_base_vnd=0, vat_amount_vnd=0,
            einvoice_status='not_required', customer_name=f'Khách mô phỏng {n}'))
        t['order_lines'].append(dict(line_id=f'ITM-{oid[4:]}', order_id=oid, sku='SYN-01', product_name='Hàng mô phỏng',
            qty=1, unit_price_vnd=sale.amount, line_amount_vnd=sale.amount))
        banked = 0
        for copy in range(sale.captures):
            txn = f'P1T{world.seed:03d}{oid[4:]}{copy}'
            t['payments'].append(dict(**keys, payment_id=f'PAY-{oid[4:]}-{copy + 1}', channel_code='POS',
                provider_code=partner, method_code=sale.rail, provider_txn_id=txn, provider_order_ref=sale.partner_code,
                initiated_at=(sale.at + timedelta(minutes=1 + 3 * copy)).isoformat(),
                completed_at=(sale.at + timedelta(minutes=2 + 3 * copy)).isoformat(), status='success',
                amount_vnd=sale.amount, fee_vnd=fee_of(sale), net_vnd=sale.amount - fee_of(sale),
                payer_name=f'Khách mô phỏng {n}', description=f'Thanh toan {sale.partner_code}'))
            if arrived:
                lines = [('sale', sale.amount, 'Doanh số'), ('payment_fee', -fee, 'Phí xử lý'),
                         ('refund', -sale.refund if copy == 0 else 0, 'Hoàn tiền')]
                for kind, value, memo in lines:
                    if value:
                        batches[sale.merchant_id, due, sale.batch_tag or sale.rail, sale.credited].append(
                            (sale.partner_code, txn, kind, value, memo))
                        banked += value
        if sale.refund:
            t['refunds'].append(dict(**keys, refund_id=f'REF-{oid[4:]}', payment_id=f'PAY-{oid[4:]}-1',
                provider_refund_id=f'P1R{oid[4:]}', requested_at=(sale.at + timedelta(hours=1)).isoformat(),
                completed_at=(sale.at + timedelta(hours=2)).isoformat(), status='completed', amount_vnd=sale.refund,
                reason_code='CUSTOMER_REQUEST', reason_text='Khách trả lại một phần hàng'))
        _books(t, keys, sale, banked if arrived and sale.credited else 0, fee * sale.captures if arrived and sale.credited else 0,
               iso(due, 19) if arrived else done)

    credits = []
    for number, ((mid, due, _, credited), lines) in enumerate(sorted(batches.items(), key=lambda kv: kv[0][:3])):
        sid = f'STL-{ {"demo": 51, "dev": 61, "holdout": 71}[world.split] }{number + 1:04d}'
        ref, net = f'P1E2E{sid[4:]}', sum(line[3] for line in lines)
        common = dict(settlement_id=sid, merchant_id=mid, provider_code=partner)
        for i, (code, txn, kind, value, memo) in enumerate(lines, 1):
            t['settlement_lines'].append(dict(**common, line_id=f'{sid}-{i:03d}', channel_order_ref=code,
                provider_txn_id=txn, line_type=kind, amount_vnd=value, description=memo))
        t['settlements'].append(dict(**common, settlement_date=due.isoformat(), status='paid',
            gross_credit_vnd=sum(l[3] for l in lines if l[3] > 0), gross_debit_vnd=-sum(l[3] for l in lines if l[3] < 0),
            net_vnd=net, bank_reference=ref, bank_account_no=account(mid), paid_out_at=iso(due, 16)))
        if credited:
            credits.append(dict(merchant_id=mid, day=due, amount=net, who=partner, memo=f'Quyet toan {sid}', e2e=ref))
    credits += world.stray_credits
    balance = defaultdict(lambda: OPENING_BALANCE)
    for number, row in enumerate(sorted(credits, key=lambda c: (c['merchant_id'], c['day'], c['e2e'], c['amount'])), 1):
        balance[row['merchant_id']] += row['amount']
        t['bank_statement'].append(dict(statement_line_id=f'BST-{number:06d}', merchant_id=row['merchant_id'],
            bank_name='Ngân hàng mô phỏng', account_no=account(row['merchant_id']), booking_date=row['day'].isoformat(),
            value_date=row['day'].isoformat(), amount_vnd=row['amount'], balance_after_vnd=balance[row['merchant_id']],
            counterparty=row['who'], description=row['memo'], bank_ref=f'SYNBANK{number:06d}', end_to_end_id=row['e2e'],
            transaction_at=iso(row['day'], 16, 30)))
    _reference(t, partner)
    return t


def _books(t, keys, sale: Sale, bank: int, fee: int, stamp: str) -> None:
    held = sale.amount * (sale.captures - 1)
    revenue = sale.amount - sale.refund
    entries = [('131', '511', sale.amount, 'Doanh thu'), ('131', '3387', held, 'Tiền khách chờ xử lý'),
               ('511', '131', sale.refund, 'Giảm doanh thu do hoàn tiền'), ('642', '131', fee, 'Phí thanh toán'),
               ('112', '131', bank, 'Báo Có quyết toán')]
    t['ar_subledger'].append(dict(**keys, invoice_ar_vnd=revenue + held, vat_amount_vnd=0, revenue_511_vnd=revenue,
        fee_booked_vnd=fee, commission_booked_vnd=0, withholding_booked_vnd=0, shipping_expense_booked_vnd=0,
        bank_booked_vnd=bank, cash_booked_vnd=0, open_ar_vnd=revenue + held - fee - bank, liability_3387_vnd=held,
        updated_at=stamp))
    for part, (debit, credit, amount, memo) in enumerate(entries, 1):
        for line, code in enumerate((debit, credit), 1) if amount else ():
            t['gl_journal'].append(dict(**keys, journal_id=f'JRN-{keys["order_id"][4:]}-{part}', line_no=line,
                posted_at=stamp, account_code=code, debit_vnd=amount if line == 1 else 0,
                credit_vnd=amount if line == 2 else 0, memo=memo))


_ACCOUNTS = {'111': 'Tiền mặt', '112': 'Tiền gửi ngân hàng', '131': 'Phải thu', '3387': 'Tiền giữ hộ khách',
             '511': 'Doanh thu', '642': 'Phí thanh toán', '6422': 'Hoa hồng', '641': 'Chi phí giao hàng', '811': 'Khấu trừ',
             '3331': 'Thuế GTGT'}
# Codes are the engine's vocabulary. Names, definitions and actions are written for this project.
_CAUSES = [
    ('NONE', 0, 'none', '', 'Không lệch', 'Tiền và chứng từ khớp.', 'Không cần xử lý.'),
    ('IN_TRANSIT', 0, 'in_transit', '', 'Còn trong hạn', 'Chưa tới hạn chuyển tiền.', 'Theo dõi tới hạn.'),
    ('SETTLEMENT_LATE', 1, 'at_risk', 'payment_ops', 'Quá hạn quyết toán', 'Hết ân hạn mà chưa nhận tiền.', 'Yêu cầu đối tác xác nhận lô.'),
    ('FEE_OVERCHARGE', 1, 'at_risk', 'payment_ops', 'Thu phí vượt', 'Phí trừ cao hơn hợp đồng.', 'Đề nghị hoàn phần phí vượt.'),
    ('DUPLICATE_CAPTURE', 1, 'excess', 'payment_ops', 'Thu trùng', 'Một đơn bị thu nhiều lần.', 'Đối chiếu và hoàn khách.'),
    ('REFUND_NOT_SYNCED', 1, 'accounting', 'merchant_finance', 'Sổ chưa ghi hoàn', 'Doanh thu cần rà lại sau hoàn tiền.', 'Kiểm tra bút toán giảm doanh thu.'),
    ('FEE_NOT_ACCRUED', 1, 'accounting', 'merchant_finance', 'Sổ thiếu phí', 'Phí đã trừ nhưng chưa ghi sổ.', 'Bổ sung bút toán phí.'),
    ('STALE_FEE_SCHEDULE', 1, 'accounting', 'merchant_finance', 'Sổ dùng biểu phí cũ', 'Phí ghi theo phiên hợp đồng khác.', 'Sửa bút toán phí.'),
    ('PROVIDER_HOLD', 1, 'at_risk', 'payment_ops', 'Đối tác giữ tiền', 'Khoản thu bị giữ quá hạn.', 'Hỏi lý do giữ tiền.'),
    ('ORDER_MAPPING_ERROR', 1, 'allocation', 'payment_ops', 'Gắn sai đơn', 'Hai mã trỏ tới hai đơn.', 'Kiểm tra mã giao dịch.'),
]


def _reference(t, partner: str) -> None:
    rule = 'Tính từ ngày làm việc của giao dịch, sau giờ chốt chuyển sang ngày làm việc kế tiếp. Dữ liệu mô phỏng.'
    t['sla_policies'] = [dict(provider_code=partner, method_code=method, sla_business_days=SLA_DAYS,
        cutoff_hour_local=CUTOFF, grace_business_days=GRACE_DAYS, rule_vi=rule) for method in ('CARD', 'VIETQR')]
    t['chart_of_accounts'] = [dict(account_code=k, account_name=v) for k, v in sorted(_ACCOUNTS.items())]
    names = ('root_cause_code', 'is_exception', 'loss_stage', 'default_owner', 'name_vi', 'definition_vi', 'default_action_vi')
    t['root_causes'] = [dict(zip(names, row), difficulty='') for row in _CAUSES]
