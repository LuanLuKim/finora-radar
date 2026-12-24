"""Human review of local contract extracts. A clause never edits the financial release."""
from __future__ import annotations

from datetime import date, datetime, timezone
from hashlib import sha256
import hmac
import json
import re
import secrets
from uuid import uuid4

from backend.agents.pii import looks_personal
from backend.shared_state.errors import VersionConflict

from . import evidence, policy_sources
from .authz import require

KIND = 'contract_amendment'
REFERENCE_KIND = 'contract_reference'
EVENTS = ('delivered_at', 'settlement_date', 'expected_payout_date', 'due_with_grace')
_DRAFT_KEY = secrets.token_bytes(32)
FIELDS = {'release_id', 'contract_id', 'document', 'reference', 'excerpt', 'effective_from', 'effective_to',
          'signed_on', 'retroactive_reference', 'origin', 'source_verified',
          'deadline_event', 'deadline_days', 'day_type', 'penalty_basis', 'contact', 'evidence'}


def _text(value, limit=160, *, required=True):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f'Nội dung không hợp lệ hoặc vượt quá {limit} ký tự.')
    checked = re.sub(r'>=?(?=\s*\d)', '', value) if limit == 1600 else value
    if looks_personal(value) or re.search(r'[<>\x00-\x08]|\b\d{9,}\b', checked):
        raise ValueError('Chỉ dùng điều khoản nghiệp vụ, bỏ tên cá nhân, địa chỉ, số tài khoản và liên hệ riêng.')
    return ' '.join(value.split())


def _date(value):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError('Cần ngày hợp lệ theo dạng YYYY-MM-DD.')


def _terms(body, contract, code):
    if set(body) - FIELDS:
        raise ValueError('Trường ngoài phạm vi phụ lục.')
    start = _date(body.get('effective_from'))
    signed = _date(body['signed_on']) if body.get('signed_on') is not None else None
    retroactive = _text(body.get('retroactive_reference', ''), required=False)
    if signed and signed > start and not retroactive:
        raise ValueError('Cần căn cứ áp dụng hồi tố trước ngày ký.')
    end = _date(body['effective_to']) if body.get('effective_to') is not None else None
    if (start < contract['effective_from'] or (end and end < start) or
            (contract.get('effective_to') and (end or start) > contract['effective_to'])):
        raise ValueError('Thời gian áp dụng nằm ngoài kỳ hợp đồng.')
    if not start <= contract['transaction_date'] <= (end or '9999-12-31'):
        raise ValueError('Phụ lục phải có hiệu lực tại ngày giao dịch của hồ sơ.')
    basis, event, days = (body.get(k) for k in ('penalty_basis', 'deadline_event', 'deadline_days'))
    has_deadline = event is not None or days is not None
    unit = body.get('day_type')
    if not has_deadline:
        unit = unit or 'calendar'
    if basis is not None and (basis not in ('handover', 'delivery') or code != 'PAYOUT_NETTING'):
        raise ValueError('Mốc tính phạt chỉ dùng cho hồ sơ phạt sàn.')
    if unit not in ('business', 'calendar') or (
            has_deadline and (event not in EVENTS or type(days) is not int or not 0 <= days <= 3650)):
        raise ValueError('Cần mốc, số ngày và cách đếm ngày phù hợp với điều khoản.')
    evidence = body.get('evidence', [])
    if not isinstance(evidence, list) or len(evidence) > 12:
        raise ValueError('Tối đa 12 loại chứng từ.')
    contact = _text(body.get('contact', ''), required=False)
    if not (basis or event or contact or evidence):
        raise ValueError('Cần ít nhất một điều kiện, đầu mối hoặc chứng từ có trong phụ lục.')
    return dict(document=_text(body.get('document')), reference=_text(body.get('reference')),
                excerpt=_text(body.get('excerpt'), 1600), effective_from=start,
                signed_on=signed, retroactive_reference=retroactive,
                effective_to=end or contract.get('effective_to'), penalty_basis=basis,
                deadline_event=event, deadline_days=days, day_type=unit, contact=contact,
                evidence=list(dict.fromkeys(_text(s) for s in evidence)))


def records(store, mid):
    return [entry['payload'] for entry in store.list('Z9', KIND, mid)]


def _signature(mid, answer, origin, passage):
    bound = [mid, answer['release_id'], answer['case_key'], answer['contracts'][0]['contract_id'],
             origin, passage['reference'], passage['excerpt']]
    return hmac.new(_DRAFT_KEY, json.dumps(bound, sort_keys=True).encode(), sha256).hexdigest()


def _conflicts(item, others):
    different = []
    a = item['financial_terms']
    for row in others:
        if (row is item or row['contract_id'] != item['contract_id']
                or item.get('effective_from', '') > row.get('effective_to', '9999-12-31')
                or row.get('effective_from', '') > item.get('effective_to', '9999-12-31')):
            continue
        b = row['financial_terms']
        if any(a[k] != b[k] if k != 'return_fee_vnd' else any(
                a[k][r] != b[k][r] for r in a[k].keys() & b[k].keys()) for k in a.keys() & b.keys()):
            different.append(row['document'] + ' · ' + row['reference'])
    return different


def references(store, mid):
    rows = [entry['payload'] for entry in store.list('Z9', REFERENCE_KIND, mid)]
    return [dict(row, conflicts=_conflicts(row, rows)) for row in rows]


def can_review_source(answer):
    return len(answer['contracts']) == 1 and not answer['case_key'].startswith(('BOOKS-', 'BATCH-'))


def screen_extract(mid, answer, result, rows, sources=()):
    """Only return safe passages. A temporary seal binds a private excerpt to this release and case."""
    contract = answer['contracts'][0]
    active = [row for row in rows if any(row['agreement_id'] in p['agreement_ids'] for p in answer['resolution_paths'])]
    visible = []
    for candidate in result.pop('candidates'):
        try:
            _text(candidate['excerpt'], 1600)
            _text(candidate['reference'])
        except ValueError:
            result['skipped'] += 1
            continue
        fields = candidate['fields']
        warnings = candidate['warnings']
        same = candidate['contract_ids'] in ([], [contract['contract_id']])
        if not same:
            warnings.append('Mã hợp đồng trên trích đoạn khác hoặc chưa duy nhất.')
        finance = candidate.get('financial_terms')
        if fields.get('effective_from', '') > answer.get('as_of', '9999-12-31'):
            warnings.append('Chưa đến ngày hiệu lực tại kỳ chốt dữ liệu.')
        if finance and same:
            dates = {k: fields[k] for k in ('effective_from', 'effective_to', 'signed_on') if k in fields}
            ref = dict(contract_id=contract['contract_id'], financial_terms=finance, **dates)
            differences = _conflicts(ref, sources)
            if differences:
                warnings.append('Mức phí hoặc kỳ chuyển tiền khác nguồn đã lưu. Đối chiếu ' + ', '.join(differences))
            if result['source_kind'] == 'private_contract':
                sealed = dict(format=result['format'], sha256=result['sha256'], reference_only=True,
                              source_kind=result['source_kind'], **ref)
                candidate['reference_origin'] = dict(sealed, seal=_signature(mid, answer, sealed, candidate))
        if not fields.get('effective_from', '') <= contract['transaction_date'] <= fields.get('effective_to', '9999-12-31'):
            warnings.append('Ngày giao dịch nằm ngoài thời gian áp dụng.')
            same = False
        conflicts = [row['reference'] for row in active if any(
            fields.get(k) is not None and row.get(k) is not None and row[k] != fields[k]
            for k in ('penalty_basis', 'deadline_event', 'deadline_days', 'day_type', 'contact')
            if (k != 'day_type' or row.get('deadline_event')) and (k != 'contact' or row.get(k)))]
        if conflicts:
            warnings.append('Khác điều khoản đang áp dụng tại ' + ', '.join(conflicts) + '. Kiểm tra bản ưu tiên.')
        workflow = any(k in fields for k in ('deadline_event', 'penalty_basis', 'contact', 'evidence'))
        if same and can_propose(answer) and result['source_kind'] == 'private_contract' and (not finance or workflow):
            origin = dict(format=result['format'], sha256=result['sha256'], extracted=fields,
                          source_kind=result['source_kind'], financial_terms=finance)
            candidate['origin'] = dict(origin, seal=_signature(mid, answer, origin, candidate))
        visible.append(candidate)
    return dict(result, candidates=visible)


def _verify_seal(body, mid, answer, terms, *, reference=False):
    if 'origin' not in body:
        return None
    origin = body['origin']
    if (not isinstance(origin, dict) or origin.get('source_kind') != 'private_contract'
            or origin.get('reference_only', False) is not reference or body.get('source_verified') is not True):
        raise ValueError('Chỉ dùng trích đoạn hợp đồng riêng đã đối chiếu với tài liệu gốc.')
    data = dict(origin)
    seal = data.pop('seal', None)
    if (not isinstance(seal, str) or not seal.isascii()
            or not hmac.compare_digest(_signature(mid, answer, data, terms), seal)):
        raise ValueError('Trích đoạn đã thay đổi. Hãy đọc lại tài liệu gốc.')
    return data


def save_reference(store, mid, principal, answer, body):
    """Store a checked quotation separately. No approval path, calculation or policy binding."""
    require(principal, mid, 'propose')
    if not principal.explicit:
        raise PermissionError('Cần chọn người đối chiếu.')
    if answer['release_id'] != body.get('release_id'):
        raise VersionConflict('Hồ sơ đã thay đổi.')
    if not can_review_source(answer) or set(body) != {
            'origin', 'reference_only', 'source_verified', 'document', 'reference', 'excerpt', 'release_id'}:
        raise ValueError('Sai phạm vi trích đoạn.')
    passage = dict(reference=_text(body['reference']), excerpt=_text(body['excerpt'], 1600))
    data = _verify_seal(body, mid, answer, passage, reference=True)
    item = dict(**data, **passage, status='reference', case_key=answer['case_key'], merchant_id=mid,
                proposed_at=datetime.now(timezone.utc).isoformat(), proposed_by=principal.account_id,
                release_id=answer['release_id'], document=_text(body['document']), can_decide=False)
    key = 'REF-' + sha256(json.dumps([data, passage], sort_keys=True).encode()).hexdigest()
    with store.transaction(mid):
        store.require_active_release(mid, item['release_id'])
        store.put('Z9', REFERENCE_KIND, mid, key, item, 'governance', expected_version=0,
                  expected_release_id=item['release_id'])
        store.audit(mid, principal.account_id, 'contract_reference_saved', key, {'contract_id': item['contract_id']})
    return item


def _verified_origin(body, mid, answer, terms):
    data = _verify_seal(body, mid, answer, terms)
    if data is None:
        return None
    original = data.pop('extracted')
    if original.get('signed_on') and terms['signed_on'] != original['signed_on']:
        raise ValueError('Ngày ký phải khớp tài liệu gốc.')
    if re.search(r'\b(hồi tố|retroactive)\b', terms['excerpt'], re.I) and not terms['retroactive_reference']:
        raise ValueError('Cần ghi rõ căn cứ hồi tố.')
    return dict(data, amended_fields=sorted(k for k, value in original.items() if terms.get(k) != value))


def _amendment_codes(answer):
    return [p['code'] for p in answer['resolution_paths'] if p['deadline_status'] != 'not_applicable']


def can_propose(answer):
    return can_review_source(answer) and bool(_amendment_codes(answer))


def view(item, principal, *, release_id=None):
    independent = (principal.roles.get(item['merchant_id']) == 'owner' and principal.explicit
                   and principal.account_id != item['proposed_by'])
    stale_scope = item['status'] == 'pending' and release_id is not None and item.get('release_id') != release_id
    return dict(item, can_decide=independent and item['status'] in ('pending', 'approved'), stale_scope=stale_scope)


def _write(store, mid, actor, item):
    key = item['agreement_id']
    # A release change may alter the affected cases even when the amendment
    # version is unchanged. Keep rejection and retirement available for cleanup.
    pin = item['release_id'] if item['status'] in ('pending', 'approved') else None
    if pin is not None:
        store.require_active_release(mid, pin)
    store.put('Z9', KIND, mid, key, item, 'governance', expected_version=item['version'] - 1,
              expected_release_id=pin)
    store.audit(mid, actor, 'contract_' + item['status'], key,
                {k: item[k] for k in ('contract_id', 'case_key', 'version', 'code')})
    return item


def submit(store, mid, principal, answer, body, *, affected_cases=None):
    require(principal, mid, 'propose')
    if not principal.explicit:
        raise PermissionError('Cần chọn người lập phụ lục.')
    if answer['release_id'] != body.get('release_id'):
        raise VersionConflict('Hồ sơ đã thay đổi. Vui lòng tải lại hợp đồng.')
    if not can_propose(answer) or answer['contracts'][0]['contract_id'] != body.get('contract_id'):
        raise ValueError('Không xác định được một hợp đồng phù hợp cho hồ sơ.')
    contract = answer['contracts'][0]
    codes = _amendment_codes(answer)
    body = dict(body)
    code = body.pop('path_code', codes[0] if len(codes) == 1 else None)
    if code not in codes:
        raise ValueError('Chọn đúng loại vấn đề cần bổ sung điều khoản.')
    terms = _terms(body, contract, code)
    origin = _verified_origin(body, mid, answer, terms)
    impacted = affected_cases(contract, code, terms) if affected_cases else [answer['case_key']]
    with store.transaction(mid):
        for row in records(store, mid):
            current = row['status'] == 'approved' or (row['status'] == 'pending' and
                                                       row.get('release_id') == answer['release_id'])
            if (current and row['contract_id'] == contract['contract_id']
                    and row['code'] == code and all(row[k] == terms[k] for k in ('document', 'reference', 'effective_from'))):
                raise VersionConflict('Điều khoản này đã có. Hãy kiểm tra bản hiện tại trước khi lập lại.')
        scope = {k: contract[k] for k in ('contract_id', 'provider_code', 'method_code', 'rail_code', 'transaction_date')}
        item = dict(**scope, **terms, merchant_id=mid, case_key=answer['case_key'], code=code,
                    origin=origin, affected_cases=impacted, source_kind='private_contract',
                    release_id=answer['release_id'], agreement_id='AMD-' + uuid4().hex, version=1,
                    status='pending', proposed_at=datetime.now(timezone.utc).isoformat(),
                    proposed_by=principal.account_id, approved_at=None, decided_by=None, decision_note='')
        return _write(store, mid, principal.account_id, item)


def decide(store, mid, principal, key, version, decision, note='', *, release_id=None):
    if require(principal, mid, 'approve_2') != 'owner':
        raise PermissionError('Chỉ chủ cửa hàng được duyệt điều khoản.')
    if type(version) is not int or version < 1 or decision not in ('approve', 'reject', 'retire'):
        raise ValueError('Cần phiên bản và quyết định hợp lệ.')
    with store.transaction(mid):
        item = store.get('Z9', KIND, mid, key)
        if not item:
            raise KeyError(key)
        if item['proposed_by'] == principal.account_id:
            raise PermissionError('Người lập không thể tự duyệt điều khoản.')
        if version != item['version'] or item['status'] != ('approved' if decision == 'retire' else 'pending'):
            raise VersionConflict('Phụ lục đã thay đổi. Hãy tải lại để kiểm tra phiên bản mới nhất.')
        if decision == 'approve' and (not item.get('release_id') or
                                      release_id is not None and item['release_id'] != release_id):
            raise VersionConflict('Dữ liệu đã đổi. Cần lập lại phụ lục theo phạm vi hồ sơ hiện tại.')
        now = datetime.now(timezone.utc).isoformat()
        status = {'approve': 'approved', 'reject': 'rejected', 'retire': 'retired'}[decision]
        updated = dict(item, status=status, version=version + 1, decided_by=principal.account_id, decided_at=now,
                       decision_note=_text(note, 500, required=decision != 'approve'))
        if decision == 'approve':
            updated.update(approved_at=now, approved_by=principal.account_id)
        return _write(store, mid, principal.account_id, updated)


def _stamp(rows, binding):
    versions = sorted((r['agreement_id'], r['version']) for r in rows if r['status'] == 'approved'
                      and r.get('source_kind', 'private_contract') == 'private_contract'
                      and r['contract_id'] == binding['contract_id'] and r['code'] in binding['codes']
                      and r['effective_from'] <= binding['transaction_date'] <= (r['effective_to'] or '9999-12-31'))
    return sha256(json.dumps(versions).encode()).hexdigest()


def binding(answer, rows):
    if len(answer['contracts']) != 1 or answer['case_key'].startswith(('BOOKS-', 'BATCH-')):
        return dict(policy_binding=None, policy_stamp=None)
    contract = answer['contracts'][0]
    scope = dict(contract_id=contract['contract_id'], transaction_date=contract['transaction_date'],
                 codes=sorted(p['code'] for p in answer['resolution_paths']))
    return dict(policy_binding=scope, policy_stamp=_stamp(rows, scope))


def stale(store, mid, payload, *, rows=None):
    scope = payload.get('policy_binding')
    if rows is None:
        rows = records(store, mid)
    if scope:
        if _stamp(rows, scope) != payload.get('policy_stamp'):
            return True
        return policy_sources.stamp(policy_sources.records(store, mid), scope) != payload.get(
            'guidance_stamp', policy_sources.fingerprint([]))
    # Old proposals have no binding. Fail closed if new clauses could affect them.
    return 'policy_binding' not in payload and any(r['status'] == 'approved' for r in rows)


STALE = 'Điều khoản áp dụng đã thay đổi. Kiểm tra hợp đồng và lập lại đề xuất trước khi duyệt hoặc bàn giao.'


def require_current(store, mid, payload):
    evidence.require_current(store, mid, payload)
    if stale(store, mid, payload):
        raise VersionConflict(STALE)
