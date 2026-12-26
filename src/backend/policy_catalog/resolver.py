"""Deterministic S03 answers for the pinned BTC package. No model or network reads."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from backend.contracts import CaseRef
from backend.data_integration.models import NormalizedDataSnapshot, Record

from backend.common.money import FEE_ASSUMPTION
from . import ContractTerm, PolicySnapshot
from .amendments import apply_amendments
from .paths import penalty_decision, resolution_path


# How the source of a claim was found on the event date. `status` says whether the claim is settled:
# a clause can be in force and still leave the right unproven. `unknown` is never replaced by a guess.
LOOKUPS = ('resolved', 'not_found', 'expired', 'not_effective', 'conflict', 'unknown')


@dataclass(frozen=True)
class OrderEvidence:
    """Only C02 can supply the selected rail, amounts and payout schedule."""
    order: Record
    payment: Record | None
    contract_id: str | None
    rail: str | None
    rail_basis: str | None
    net: int | None
    processing_fee: int | None
    received: int | None
    payout: date | None
    grace_end: date | None
    recheck: date | None
    penalties: tuple[Record, ...]
    statements: tuple[Record, ...]


def _date(value: date) -> str:
    return value.strftime('%d/%m/%Y')


def _money(value: int) -> str:
    return f'{value:,} đ'.replace(',', '.')


def _rate(bps: int) -> str:
    return f'{bps / 100:.2f}%'.replace('.', ',')


def _source(record: Record, excerpt: str) -> dict:
    ref = record.ref
    folder = 'reference' if record.collection in {'merchant_provider_contracts', 'sla_policies', 'root_causes'} else 'data'
    return dict(document=f'{folder}/{ref.collection}.csv', reference=ref.key,
                version=ref.artifact_sha256[:12], locator=ref.locator, excerpt=excerpt)


def _claim(topic: str, title: str, answer: str, sources: list[dict], missing=(), status=None, lookup=None) -> dict:
    status = status or ('insufficient' if missing else 'resolved')
    return dict(topic=topic, title=title, answer=answer, sources=sources, missing=list(missing), status=status,
                lookup=lookup or (status if status in LOOKUPS else 'unknown'))


def _term_source(term: ContractTerm, record: Record) -> dict:
    end = f' đến hết {_date(term.effective_to)}' if term.effective_to else ''
    source = _source(record, f'{term.provider_code} · {term.rail_code} · từ {_date(term.effective_from)}{end}. '
                     f'Phí xử lý {_rate(term.percent_bps)} + {_money(term.fixed_fee_vnd)}, '
                     f'phí thanh toán {_rate(term.payment_fee_bps)}, hoa hồng {_rate(term.commission_bps)}, '
                     f'khấu trừ {_rate(term.withholding_bps)}. '
                     f'Giờ chốt {term.cutoff_hour:02d}h, quyết toán sau {term.sla_business_days} ngày làm việc.')
    return dict(source, effective_from=term.effective_from.isoformat(),
                effective_to=term.effective_to.isoformat() if term.effective_to else None)


def _fee(term: ContractTerm, order: OrderEvidence, grouped: bool) -> str:
    fees = [f'Phí xử lý {_rate(term.percent_bps)} trên số khách trả' if term.percent_bps else '']
    if term.min_vnd is not None:
        fees.append(f'mức tối thiểu {_money(term.min_vnd)}')
    if term.max_vnd is not None:
        fees.append(f'mức tối đa {_money(term.max_vnd)}')
    if term.fixed_fee_vnd:
        fees.append(f'phí cố định {_money(term.fixed_fee_vnd)}')
    if term.payment_fee_bps:
        fees.append(f'phí thanh toán {_rate(term.payment_fee_bps)} trên số khách trả')
    if term.commission_bps:
        fees.append(f'hoa hồng {_rate(term.commission_bps)} trên giá trị hàng sau giảm giá của shop')
    if term.withholding_bps:
        fees.append(f'khấu trừ mô phỏng {_rate(term.withholding_bps)} trên giá trị hàng sau giảm giá của shop')
    description = ', '.join(fee for fee in fees if fee) or 'Biểu phí không ghi khoản thu nào'
    answer = description[0].upper() + description[1:] + '.'
    if term.min_vnd is not None or term.max_vnd is not None:
        answer += ' ' + FEE_ASSUMPTION
    if grouped:
        return answer
    if term.method_code == 'COD' and order.net is not None and order.processing_fee is not None:
        answer += f' Hãng thu {_money(order.payment.get("amount_vnd"))}, phí {_money(order.processing_fee)}.'
    if order.net is not None:
        answer += f' Dự kiến nhận {_money(order.net)}.'
    return answer


def _schedule(policy: PolicySnapshot, order: OrderEvidence, term: ContractTerm, at: datetime,
              basis: str, sources: list[dict], rows: dict, as_of: date) -> dict:
    title = 'Lịch chuyển tiền và ân hạn'
    grace = policy.grace(term.provider_code, term.method_code)
    sla = rows.get(('sla_policies', f'{term.provider_code}|{term.method_code}'))
    if sla is None or grace is None or order.payout is None or order.grace_end is None:
        return _claim('settlement', title, 'Chưa đủ căn cứ xác định hạn chuyển tiền.',
                      sources, ['Xác nhận thanh toán và lịch quyết toán có ân hạn'])
    days = policy.cod_sla_business_days if term.method_code == 'COD' else term.sla_business_days
    base = policy.calendar.base_day(at, term.cutoff_hour)
    rule = _source(sla, f'Ân hạn {grace} ngày làm việc. Quá hạn từ ngày sau khi hết ân hạn.')
    if any(value != days for value in (term.sla_business_days, sla.get('sla_business_days'))) or (
            sla.get('cutoff_hour_local') != term.cutoff_hour):
        return _claim('settlement', title, 'Hợp đồng và bảng quy định ghi lịch quyết toán khác nhau.',
                      [*sources, rule], ['Xác nhận số ngày quyết toán và giờ chốt áp dụng'], 'conflict')
    if (policy.calendar.add_business_days(base, days) != order.payout or
            policy.calendar.add_business_days(order.payout, grace) != order.grace_end):
        return _claim('settlement', title, 'Mốc quyết toán không khớp lịch trong hồ sơ.',
                      [*sources, rule], ['Đối chiếu lịch và phiên bản hồ sơ'], 'conflict')
    relation = 'Đã qua ân hạn' if as_of > order.grace_end else 'Còn trong hạn'
    if order.received:
        relation = 'Đã có tiền về'
    answer = (f'Tính từ {basis} lúc {at:%H:%M ngày %d/%m/%Y} (UTC+7). '
              f'Ngày gốc {_date(base)}, cộng {days} ngày làm việc, dự kiến {_date(order.payout)}. '
              f'Ân hạn đến hết {_date(order.grace_end)}. {relation} tại ngày chốt.')
    return _claim('settlement', title, answer, [*sources, rule])


def _contract(policy: PolicySnapshot, order: OrderEvidence, rows: dict, grouped: bool,
              as_of: date) -> list[dict]:
    title = 'Biểu phí áp dụng'
    pay = order.payment
    if pay is None:
        return [_claim('fee', title, 'Chưa xác định được giao dịch gốc.', [], ['Mã giao dịch gắn đúng đơn'])]
    method = pay.get('method_code')
    if method == 'CASH':
        return []
    if method == 'COD':
        event, field, basis = order.order, 'order_time', 'giờ đặt đơn'
    elif pay.get('completed_at'):
        event, field, basis = pay, 'completed_at', 'giờ thanh toán xong'
    else:
        event, field, basis = pay, 'initiated_at', 'giờ khởi tạo'
    at = event.get(field)
    if not at or not at.tzinfo or at.date() > as_of:
        return [_claim('fee', title, 'Chưa xác định ngày tra hợp đồng.', [], ['Mốc giao dịch có múi giờ'])]
    event_source = _source(event, f'{field} = {at.isoformat()}')
    found = policy.resolve(policy.merchant_id, pay.get('provider_code'), method, at.date())
    refs = [_term_source(t, rows['merchant_provider_contracts', t.contract_id])
            for t in sorted(found.nearest or found.candidates, key=lambda t: t.contract_id)
            if ('merchant_provider_contracts', t.contract_id) in rows]
    if found.status in ('expired', 'not_effective'):
        ids = ', '.join(sorted(t.contract_id for t in found.nearest))
        limit = found.nearest[0]
        answer = (f'Hợp đồng {ids} đã hết hiệu lực sau ngày {_date(limit.effective_to)}.' if found.status == 'expired'
                  else f'Hợp đồng {ids} chỉ có hiệu lực từ ngày {_date(limit.effective_from)}.')
        return [_claim('fee', title, f'{answer} Chưa có bản áp dụng cho giao dịch ngày {_date(at)}.',
                       [*refs, event_source], ['Hợp đồng hoặc phụ lục có hiệu lực tại ngày giao dịch'],
                       lookup=found.status)]
    if found.status == 'conflict':
        return [_claim('fee', title, 'Nhiều biểu phí cùng hiệu lực trên một tuyến thanh toán.',
                       refs, ['Phụ lục xác nhận biểu phí ưu tiên'], 'conflict')]
    if order.rail_basis == 'domestic_fallback':
        return [_claim('fee', title, 'Tuyến thẻ nội địa chỉ là giả định để ước tính.',
                       [event_source], ['Xác nhận thẻ nội địa hay quốc tế từ cổng thanh toán'])]
    term = next((t for t in found.candidates if t.contract_id == order.contract_id and t.rail_code == order.rail), None)
    record = rows.get(('merchant_provider_contracts', order.contract_id))
    if not term or not record or order.rail_basis not in {'single_rail', 'fee_match'}:
        return [_claim('fee', title, f'Chưa có biểu phí phù hợp tại ngày {_date(at)}.',
                       [event_source], ['Hợp đồng của đúng cửa hàng, đối tác và phương thức'],
                       lookup='not_found' if found.status == 'not_found' else 'unknown')]
    sources = [_term_source(term, record), event_source]
    if event != pay:
        sources.append(_source(pay, f'{pay.get("provider_code")} · {method} · {_money(pay.get("amount_vnd"))}'))
    claims = [_claim('fee', title, _fee(term, order, grouped), sources)]
    claims[0]['contract'] = dict(contract_id=term.contract_id, provider_code=term.provider_code,
                                 method_code=term.method_code, rail_code=term.rail_code,
                                 effective_from=term.effective_from.isoformat(),
                                 effective_to=term.effective_to.isoformat() if term.effective_to else None,
                                 transaction_date=at.date().isoformat())
    if not grouped and (order.payout or order.recheck) and method != 'TRANSFER':
        claims.append(_schedule(policy, order, term, at, basis, sources, rows, as_of))
    return claims


def _deduction(order: OrderEvidence) -> dict:
    delivery = order.order.get('delivered_at')
    promise = order.order.get('promise_deliver_by')
    lines = [_source(line, f'penalty = {_money(line.get("amount_vnd"))}') for line in order.penalties]
    if not lines or not delivery or not promise:
        return _claim('deduction', 'Khoản phạt trên bảng kê', 'Chưa đối chiếu được khoản phạt với cam kết giao.',
                      lines, ['Dòng phạt gắn với đơn và hai mốc giao hàng'])
    shipment = _source(order.order, f'Giao {delivery:%H:%M %d/%m/%Y}, cam kết {promise:%H:%M %d/%m/%Y}.')
    answer = ('Khách nhận hàng trong thời gian cam kết.' if delivery <= promise else
              'Khách nhận hàng sau thời gian cam kết.')
    if len(order.penalties) == 1:
        answer += f' Bảng kê trừ {_money(-order.penalties[0].get("amount_vnd"))} tiền phạt.'
    if order.received is not None and order.net is not None:
        answer += f' Tiền về phân bổ cho đơn là {_money(order.received)} so với dự kiến {_money(order.net)}.'
    return _claim('deduction', 'Khoản phạt trên bảng kê', answer, [*lines, shipment])


def _events(order: OrderEvidence, claims: list[dict]) -> dict:
    events = {}
    if delivery := order.order.get('delivered_at'):
        events['delivered_at'] = (delivery.date(), [_source(order.order, f'Giao khách {delivery.isoformat()}')])
    if len(order.statements) == 1:
        row = order.statements[0]
        if row.get('settlement_date') and row.get('provider_code') == order.payment.get('provider_code'):
            events['settlement_date'] = (row.get('settlement_date'),
                                         [_source(row, f"Ngày lập bảng kê {_date(row.get('settlement_date'))}")])
    schedule = next((c for c in claims if c['topic'] == 'settlement' and c['status'] == 'resolved'), None)
    if schedule:
        events['expected_payout_date'] = (order.payout, schedule['sources'])
        events['due_with_grace'] = (order.grace_end, schedule['sources'])
    return events


def _changes(policy: PolicySnapshot, contracts: list[dict], rows: dict) -> list[dict]:
    changes = []
    for cid in dict.fromkeys(c['contract_id'] for c in contracts):
        term = next(c for c in policy.contracts if c.contract_id == cid and c.merchant_id == policy.merchant_id)
        history = policy.versions_of_rail(policy.merchant_id, term.provider_code, term.method_code, term.rail_code)
        prior = [t for t in history if t.effective_to and t.effective_to < term.effective_from]
        if not prior:
            continue
        end = max(t.effective_to for t in prior)
        nearest = [t for t in prior if t.effective_to == end]
        if len(nearest) != 1:
            continue
        prev, = nearest
        previous = rows.get(('merchant_provider_contracts', prev.contract_id))
        if not previous:
            continue
        differences = []
        for field, label, display in (
                ('percent_bps', 'Phí xử lý', _rate), ('fixed_fee_vnd', 'Phí cố định', _money),
                ('commission_bps', 'Hoa hồng', _rate), ('payment_fee_bps', 'Phí thanh toán', _rate),
                ('withholding_bps', 'Khấu trừ', _rate), ('cutoff_hour', 'Giờ chốt', str),
                ('sla_business_days', 'Số ngày làm việc', str)):
            before, after = getattr(prev, field), getattr(term, field)
            if before != after:
                differences.append(f'{label} từ {display(before)} sang {display(after)}')
        if differences:
            changes.append(dict(title=f'{term.provider_code} · thay đổi từ {_date(term.effective_from)}',
                                previous=_term_source(prev, previous),
                                current=_term_source(term, rows['merchant_provider_contracts', cid]),
                                differences=differences,
                                impact='Đối chiếu sổ theo biểu phí và lịch hiệu lực tại ngày giao dịch.'))
    return changes


def resolve_case(policy: PolicySnapshot, snapshot: NormalizedDataSnapshot, case: CaseRef, as_of: date,
                 orders: list[OrderEvidence], codes: list[str], *, amendments=(), penalty_notices=()) -> dict:
    if case.merchant_id != snapshot.merchant_id or case.merchant_id != policy.merchant_id:
        raise PermissionError('policy outside merchant scope')
    rows = {(r.collection, r.key): r for records in snapshot.reference_inputs.values() for r in records
            if r.merchant_id in (None, case.merchant_id)}
    claims = []
    grouped = case.money_state == 'books_only'
    for order in orders:
        if any(r.merchant_id != case.merchant_id for r in (order.order, order.payment, *order.penalties,
                                                          *order.statements) if r):
            raise PermissionError('evidence outside merchant scope')
        if not grouped and 'PAYOUT_NETTING' in codes:
            claims.append(_deduction(order))
        for claim in _contract(policy, order, rows, grouped, as_of):
            if grouped:
                claim['title'] += f' · {order.order.key}'
            claims.append(claim)
    contracts = [c.pop('contract') for c in claims if 'contract' in c]
    changes = _changes(policy, contracts, rows)
    amendments = tuple(amendments)
    paths = []
    for code in codes:
        cause = rows.get(('root_causes', code))
        sources = [_source(cause, cause.get('name_vi'))] if cause else []
        recheck = orders[0].recheck if len(orders) == 1 else None
        path = resolution_path(code, as_of, recheck, sources, claims)
        if amendments and len(contracts) == 1 and len(orders) == 1 and not grouped:
            changes.extend(apply_amendments(path, amendments, case.merchant_id, contracts[0],
                                            _events(orders[0], claims), policy.calendar, as_of))
        elif amendments:
            path['agreement_lookup'] = 'unknown'  # No single contract and event date to look an addendum up by.
        if code == 'PAYOUT_NETTING':
            order = orders[0] if len(orders) == 1 and len(contracts) == 1 else None
            delivered = order and order.order.get('delivered_at')
            promised = order and order.order.get('promise_deliver_by')
            verified = bool(delivered and promised and delivered <= promised and order.penalties and
                            all(line.get('provider_code') == contracts[0]['provider_code']
                                and (line.get('amount_vnd') or 0) < 0 for line in order.penalties))
            path['decision'] = penalty_decision(path, as_of, policy.calendar, verified_lines=verified,
                                                 notice_dates=penalty_notices)
            path['next_step'] = path['decision']['instruction']
            path['evidence'] = list(dict.fromkeys([*path['evidence'], *path['decision']['checklist']]))
        paths.append(path)
        first_claim = len(claims)
        if path['deadline_status'] != 'not_applicable':
            deadline_missing = [path['deadline_missing']] if path['deadline_missing'] else []
            path['missing'].extend([*path['right_missing'], *deadline_missing])
            claims.append(_claim('right', path['right_title'], path['right'], path['sources'],
                                 path['right_missing'], path['right_status'], path['agreement_lookup']))
            claims.append(_claim('deadline', 'Hạn phản hồi hoặc khiếu nại', path['deadline_answer'],
                                 path.get('deadline_sources', path['sources']), deadline_missing, path['deadline_status']))
        elif code != 'IN_TRANSIT' or not claims:
            claims.append(_claim('process', 'Bước kiểm tra nội bộ', path['next_step'], sources,
                                 [] if cause else ['Chứng từ xác định nguyên nhân'],
                                 lookup='resolved' if cause else 'not_found'))
        if len(codes) > 1:
            for claim in claims[first_claim:]:
                claim['path_code'] = code
    return dict(case_key=case.case_key, policy_id=policy.policy_id, release_id=case.release_id,
                as_of=as_of.isoformat(), claims=claims, contracts=contracts, resolution_paths=paths, changes=changes)
