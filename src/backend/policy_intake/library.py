"""F2 source library. Reuse only scoped, attributable guidance, outside the LLM prompt."""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import os
import re
import unicodedata

from backend.agents import gemini_decision
from backend.agents.llm import ai_mode
from backend.governance import agreements, decision_review, policy_gate, policy_sources as ledger
from backend.policy_catalog import documents
from backend.shared_state.errors import VersionConflict

from . import external, intake


class NoContent(ValueError):
    pass


def available():
    try:
        settings = gemini_decision._settings()
        return (ai_mode() == 'live' and decision_review.mode() == 'enforce'
                and gemini_decision.get_model() == 'gemini-decision-2'
                and any(settings.get(k, '').strip() for k in ('GEMINI_API_KEY', 'GEMINI_API_KEY_BACKUP')))
    except (ValueError, OSError, gemini_decision.DecisionError):
        return False


def contracts(ctx):
    if ctx.policy.merchant_id != ctx.merchant_id:
        raise PermissionError('merchant mismatch')
    return {c.contract_id: c for c in ctx.policy.contracts if c.merchant_id == ctx.merchant_id}


def _current_status(clause):
    if (clause.get('decision') or {}).get('source') == 'terra':
        # Preserve the historical reader result without displaying it as an independent pass.
        reader = clause['decision']
        result = {'pass': 'matched', 'review': 'mismatch'}.get(reader.get('verdict'), 'unavailable')
        clause = dict(clause, reader=dict(source='terra', model=reader.get('model'),
                                         rubric=reader.get('rubric'), result=result),
                      decision=dict(source='rules', model=None, gate_name=policy_gate.GATE_NAME,
                                    rubric=policy_gate.RUBRIC, verdict='not_run', checks=[]))
    if not policy_gate.requires_recheck(clause):
        return clause
    return dict(clause, status='reference_only', retryable=True,
                reasons=['Cần đối chiếu lại thủ tục trước khi dùng cho hồ sơ mới.'])


def _current_source(row):
    return dict(row, clauses=[_current_status(c) for c in row['clauses']])


def catalogue(store, ctx, release, principal):
    mid = ctx.merchant_id
    choices = list(contracts(ctx).values())
    rows = ledger.records(store, mid)
    return dict(merchant_id=mid, release_id=release.release_id,
                contracts=[dict(contract_id=c.contract_id, provider_code=c.provider_code, method_code=c.method_code,
                                effective_from=c.effective_from.isoformat(),
                                effective_to=c.effective_to.isoformat() if c.effective_to else None) for c in choices],
                sources=[ledger.view(_current_source(r), principal, release.release_id)
                         for r in sorted(rows, key=lambda r: r['added_at'], reverse=True)],
                external_sources=[s for s in external.SITES if s['provider_code'] in {c.provider_code for c in choices}],
                can_review=principal.roles.get(mid) == 'owner', remote_available=available())


def _code(text, fields, finance):
    text = documents._fold(text)
    if fields.get('penalty_basis') or re.search(r'\bphat\b|penalty', text):
        return 'PAYOUT_NETTING'
    if re.search(r'chargeback|boi hoan the', text):
        return 'CHARGEBACK'
    if re.search(r'\bcod\b|thu ho', text):
        return 'COD_NOT_REMITTED'
    if finance and 'payout_days' in finance:
        return 'SETTLEMENT_LATE'
    if finance:
        return 'FEE_OVERCHARGE'
    return 'GENERAL'


def _passages(doc):
    for page in doc['pages']:
        number, text = page['page'], page['text']
        if doc['format'] == 'xlsx' or doc['source_kind'] == 'public_policy':
            parts = ((f'Trang {number} · Dòng {i}', line) for i, line in enumerate(text.splitlines(), 1))
        else:
            parts = _articles(text, number)
        for reference, passage in parts:
            quote = ' '.join(unicodedata.normalize('NFC', passage).split())
            # A running contract header above numbered articles is not an extra
            # article. Retain substantive preambles (dates, rates, duties).
            if (reference == f'Trang {number}' and re.search(r'(?im)^\s*(?:điều|article)\s+\d+', text)
                    and re.search(r'\bCTR-\d+\b', quote, re.I)
                    and not re.search(r'hiệu lực|ngày|phải|trong vòng|từ khi|bắt buộc|miễn|trừ khi|'
                                      r'chứng từ|đầu mối|liên hệ|\d\s*[%₫]|\bVND\b|t\s*\+', quote, re.I)):
                continue
            if quote and re.search(r'hiệu lực|đối soát|thu hộ|khiếu nại|tra soát|phạt|phí|hạn|phản hồi|'
                                   r'đầu mối|liên hệ|chứng từ|hồ sơ|bồi thường|miễn trừ|hoàn tiền|'
                                   r'penalty|deadline|evidence|contact|chargeback|t\s*\+\s*\d', quote, re.I):
                yield page, reference, quote


def _articles(text, number):
    """Split oversized articles only at explicit, numbered paragraph boundaries."""
    for reference, passage in documents._passages(text, f'Trang {number}'):
        reference = ' '.join(reference.split())
        if len(passage) <= 1600:
            yield reference, passage
            continue
        for part in re.split(r'(?m)(?=^[ \t]*\d{1,2}\.\d{1,2}(?:\.\d{1,2})*\.?\s+)', passage):
            if part.strip():
                label = re.match(r'\s*(\d+(?:\.\d+)+)', part)
                yield reference + (' · ' + label[1] if label else ''), part


def _valid_period(terms, contract, as_of):
    start = terms.get('effective_from')
    if not start or contract is None:
        return False
    end = terms.get('effective_to')
    return (contract.effective_on(date.fromisoformat(start)) and start <= as_of
            and (not end or (contract.effective_on(date.fromisoformat(end)) and start <= end))
            and (not terms.get('signed_on') or terms['signed_on'] <= start))


def _disagrees(a, b):
    ta, tb = a['terms'], b['terms']
    if (ta.get('effective_from', '') > tb.get('effective_to', '9999-12-31')
            or tb.get('effective_from', '') > ta.get('effective_to', '9999-12-31')):
        return False
    for x, y in ((a['financial_terms'], b['financial_terms']), (ta, tb)):
        for key in (x.keys() & y.keys()) - {'effective_from', 'effective_to', 'signed_on'}:
            if x[key] != y[key]:
                return True
    return False


def _clauses(doc, contract, previous, scope_ok, as_of, remote, retained=None, automatic=False):
    clauses = []
    skipped = 0
    for page, ref, quote in _passages(doc):
        if len(clauses) >= 40 or len(quote) > 1600 or not documents.verify_quote(doc, page['page'], quote):
            skipped += 1
            continue
        try:
            agreements._text(quote, 1600)
            agreements._text(ref)
        except ValueError:
            skipped += 1
            continue
        fields, warnings = documents._terms(quote)
        finance = documents._finance(quote, warnings)
        code = _code(quote, fields, finance)
        valid = _valid_period(fields, contract, as_of)
        if fields.get('effective_from') and not valid and contract:
            warnings.append('Hiệu lực hoặc ngày ký chưa khớp kỳ hợp đồng.')
        if page['method'] == 'ocr':
            warnings.append('Đối chiếu trích dẫn với ảnh gốc trước khi sử dụng số liệu.')
        cid = 'CL-' + ledger.fingerprint([doc['sha256'], page['page'], ref, quote])[:20]
        if any(c['id'] == cid for c in clauses):
            continue
        boxes = [box for line, box in page.get('lines', ()) if len(line) >= 5 and
                 documents._normalize(line) in quote and documents._normalize(page['text']).count(line) == 1]
        region = ([min(b[0] for b in boxes), min(b[1] for b in boxes),
                   max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None)
        clauses.append(dict(id=cid, page=page['page'], reference=ref, excerpt=quote, terms=fields, region=region,
                            method=page['method'], confidence=page['confidence'], code=code,
                            financial_terms=finance, warnings=warnings, period_verified=valid))
    usable = []
    calls = 0
    private = doc['source_kind'] == 'private_contract'
    peers = [(r['id'], c) for r in previous if scope_ok and r['scope_verified'] and r['source_kind'] == 'private_contract'
             for c in r['clauses'] if c['status'] != 'rejected']
    for c in clauses:
        conflicts = [ref for ref, other in peers+[(x['id'], x) for x in clauses if x is not c]
                     if private and _disagrees(c, other)]
        c['conflicts'] = sorted(set(conflicts))
        existing = (retained or {}).get(c['id'])
        if existing and existing.get('conflicts') == c['conflicts']:
            usable.append(existing)
            continue
        check = policy_gate.review_clause(
            dict(c, sha256=doc['sha256'], source_kind=doc['source_kind'],
                 contract_id=contract.contract_id if contract else None),
            conflicts=conflicts, verified_scope=scope_ok and c['period_verified'],
            allow_remote=not automatic and remote and calls < 3)
        if check['status'] == 'rejected':
            skipped += 1
            continue
        if private and c['method'] == 'ocr':
            from .transcription import suggestion
            proposed = suggestion(c['excerpt'])
            if proposed != c['excerpt']:
                c['suggestion'] = proposed
            check.update(status='needs_review', retryable=False,
                         reasons=['So từng trường với ảnh gốc. Chỉ người khác người nhập mới được xác nhận.'])
        elif not contract:
            check.update(status='reference_only', reasons=['Chưa gắn với hợp đồng của cửa hàng.'])
        if check['decision']['verdict'] != 'not_run':
            calls += 1
        c.update(check)
        usable.append(c)
    if automatic and remote and scope_ok and private:
        _verify_procedures(usable)
    if skipped:
        doc['warnings'].append(f'Bỏ qua {skipped} đoạn quá dài, nhạy cảm, không an toàn hoặc vượt giới hạn.')
    if not usable:
        raise NoContent('no_clauses')
    return usable


def _verify_procedures(clauses):
    """The PDF reader can withhold a label. Only the independent gate can approve reuse."""
    from . import contract_reader
    pending = [c for c in clauses if c.get('retryable') and c.get('period_verified')
               and not c.get('conflicts') and policy_gate.is_procedure(c)]
    pending = pending[:contract_reader.MAX_PROCEDURES]
    if not pending:
        return
    procedures = [policy_gate._procedure(c['excerpt'].casefold(), c['terms']) for c in pending]
    results = contract_reader.verify(procedures)
    if not isinstance(results, list) or len(results) != len(pending) or any(type(x) is not bool for x in results):
        results = [None] * len(pending)
    matches = []
    for c, procedure, result in zip(pending, procedures, results):
        c['reader'] = dict(model=contract_reader.MODEL, source='terra', rubric='contract-procedure.v1',
                           result='unavailable' if result is None else 'matched' if result else 'mismatch')
        if result is None:
            c['reasons'] = ['Đã lưu bản gốc. Chưa đủ căn cứ để dùng thủ tục này.']
        elif not result:
            c.pop('retryable', None)
            c.update(status='needs_review', reasons=['Cần đối chiếu lại trích dẫn và thủ tục.'])
        else:
            matches.append((c, procedure))
    if matches and available():
        for (clause, _), checked in zip(matches, policy_gate._review_batch(matches)):
            clause.pop('retryable', None)
            clause.update(checked)


def prepare(store, ctx, release, principal, body):
    """Perform OCR/network operations without holding a DB or merchant lock."""
    mid = ctx.merchant_id
    if body.get('release_id') != release.release_id or release.merchant_id != mid:
        raise VersionConflict('scope changed')
    choices = contracts(ctx)
    contract_id, doc, match = body.get('contract_id'), None, None
    automatic = set(body) == {'release_id', 'filename', 'content'}
    if automatic:
        if not isinstance(body['filename'], str) or not body['filename'].casefold().endswith('.pdf'):
            raise ValueError('expected a PDF filename')
        content = dict(format='pdf', source_kind='private_contract', content=body['content'])
        if len(documents._decode(content)[2]) > 2_000_000:
            raise ValueError('file too large')
        doc = documents.read_contract(content)
        match = intake.match_document(doc, choices.values(), merchant_id=mid)
        contract_id = match['contract_id']
    elif not isinstance(contract_id, str) or contract_id not in choices:
        raise PermissionError('contract outside this store')
    contract = choices.get(contract_id)
    url = None
    remote = False
    if automatic:
        from . import contract_reader
        title = intake.safe_title(body['filename'], doc['sha256'], ctx.as_of.date())
        remote = (match['match_basis'] == 'contract_id'
                  and os.getenv('FINORA_POLICY_PROCEDURE_CHECKS', '1') == '1' and contract_reader.available())
    elif set(body) == {'release_id', 'contract_id', 'external_id'}:
        site, text = external.lookup(contract.provider_code, body['external_id'])
        title, url = site['title'], site['url']
        content = dict(format='text', source_kind='public_policy', content=text)
    else:
        if set(body) != {'release_id','contract_id','title','source_kind','format','content','allow_remote'}:
            raise ValueError('invalid fields')
        if type(body['allow_remote']) is not bool or body['source_kind'] not in ('private_contract','public_policy'):
            raise ValueError('invalid source')
        title = agreements._text(body['title'])
        remote = body['source_kind'] == 'private_contract' and body['allow_remote'] and available()
        content = {k: body[k] for k in ('source_kind','format','content')}
        if not isinstance(content['content'], str) or content['format'] not in ('pdf','text','xlsx'):
            raise ValueError('invalid file')
    kind = content['source_kind']
    # The archive keeps distinct PDFs, including two unrelated files both named "scan.pdf".
    source_id = 'SRC-' + ledger.fingerprint([mid, contract_id, kind, doc['sha256'] if automatic
                                             else url or title.casefold()])[:24]
    archive = ledger.records(store, mid)
    if automatic:
        # Carry a verified manual binding across imports. A release change still
        # invalidates approval and never overwrites the existing transcription.
        corrected = next((r for r in archive if r.get('transcript') and r['sha256'] == doc['sha256']), None)
        if corrected:
            contract_id = corrected['contract_id']
            contract = choices.get(contract_id)
            if not contract or contract.provider_code != corrected['provider_code']:
                raise VersionConflict('contract binding changed')
    rows = [r for r in archive if r['contract_id'] == contract_id]
    observed = ledger.state(rows, contract_id)
    previous = next((r for r in rows if r['id'] == source_id), None)
    raw = documents._decode(content)[2]
    if len(raw) > 2_000_000:
        raise ValueError('file too large')
    sha = sha256(raw).hexdigest()
    same = next((r for r in rows if r['source_kind'] == kind and r['sha256'] == sha and r['url'] == url), None)
    retained = {}
    if same:
        previous, source_id, title = same, same['id'], same['title']
    if same and same.get('transcript'):
        if same['release_id'] == release.release_id:
            return _current_source(same), observed, True
        if not contract or contract.provider_code != same['provider_code'] or same['superseded']:
            raise VersionConflict('contract binding changed')
        rebound = dict(same, version=same['version']+1, release_id=release.release_id,
                       previous_sha256=sha, added_by=principal.account_id, added_at=ledger.utcnow(),
                       authors=sorted({*same['authors'],principal.account_id}), scope_verified=False,
                       transcription_status='returned', return_note='Nguồn dữ liệu đã đổi. Đối chiếu lại toàn văn.')
        for key in ('checked_by','checked_at'):
            rebound.pop(key,None)
        rebound['clauses'] = []
        for item in same['clauses']:
            clause = dict(item)
            if clause['status'] != 'rejected':
                clause.update(status='needs_review',period_verified=False,reasons=[rebound['return_note']])
                for key in ('reviewed_by','reviewed_at'):
                    clause.pop(key,None)
            rebound['clauses'].append(clause)
        return rebound, observed, False
    if same and same['release_id'] == release.release_id:
        pending = {c['id'] for c in same['clauses'] if c.get('retryable') or policy_gate.requires_recheck(c)}
        if automatic and remote and pending and not available():
            # Re-uploading a PDF cannot improve a completed read while the independent gate is disabled.
            pending.difference_update(c['id'] for c in same['clauses']
                                      if c.get('reader', {}).get('result') == 'matched')
        retry = (remote and same['added_by'] == principal.account_id and same['scope_verified']
                 and not any(c.get('edited_by') for c in same['clauses'])
                 and pending)
        if not retry:
            return _current_source(same), observed, True
        retained = {c['id']: c for c in same['clauses'] if c['id'] not in pending}
    elif same:
        # Rebind a new release without resurrecting a previously rejected clause.
        retained = {c['id']: c for c in same['clauses'] if c['status'] == 'rejected'}
    doc = doc or documents.read_contract(content)
    if not automatic and not any(pg['text'].strip() for pg in doc['pages']):
        raise NoContent('no_readable_text')
    codes = {code.upper() for pg in doc['pages'] for code in re.findall(r'\bCTR-\d+\b', pg['text'], re.I)}
    if not automatic and kind == 'private_contract' and codes and codes != {contract_id}:
        raise ValueError('contract mismatch')
    # A readable scan elsewhere in a mixed PDF does not invalidate a native
    # procedure. The binding ID must itself be present in the text layer.
    native_ids = {code.upper() for pg in doc['pages'] if pg['method'] == 'native'
                  for code in re.findall(r'\bCTR-\d+\b', pg['text'], re.I)}
    complete = all(not p.get('incomplete') and p['text'].strip() and (p['method'] == 'native'
                   or (p.get('confidence') or 0) >= documents.MIN_CONFIDENCE) for p in doc['pages'])
    scope_ok = bool(contract and kind == 'private_contract' and codes == native_ids == {contract_id} and complete
                    and (not automatic or match['match_basis'] == 'contract_id'))
    if kind == 'private_contract' and not scope_ok:
        doc['warnings'].append('Chưa xác minh được mã hợp đồng trên lớp chữ hoặc có trang chưa đọc rõ. Không tự áp dụng.')
    try:
        clauses = _clauses(doc, contract, [r for r in rows if r['id'] != source_id],
                           scope_ok, ctx.as_of.date().isoformat(), remote, retained, automatic)
    except NoContent:
        if not automatic:
            raise
        clauses = []
        doc['warnings'].append('Đã lưu bản gốc. Chưa đọc được điều khoản phù hợp để đối chiếu.')
    if retained:
        # Retrying the optional gate must not overwrite human review or revive rejected clauses.
        decided = {cid: c for cid, c in retained.items() if c.get('reviewed_by')}
        clauses = [decided.get(c['id'], c) for c in clauses]
    if previous and previous['sha256'] != sha:
        doc['warnings'].append('Nguồn thay đổi. Kiểm tra khác biệt trước khi dùng cho hồ sơ hiện có.')
    authors = {principal.account_id}
    if same:
        authors.update(same.get('authors', [same['added_by']]))
    row = dict(id=source_id, merchant_id=mid, contract_id=contract_id,
               provider_code=contract.provider_code if contract else None,
               authors=sorted(authors),
               source_kind=kind, title=title, url=url, version=previous['version'] + 1 if previous else 1,
               format=doc['format'], sha256=doc['sha256'], added_at=ledger.utcnow(), added_by=principal.account_id,
               release_id=release.release_id, pages=len(doc['pages']), scope_verified=scope_ok,
               ocr_pages=sum(p['method'] == 'ocr' for p in doc['pages']), warnings=doc['warnings'],
               clauses=clauses, superseded=False, previous_sha256=previous['sha256'] if previous else None)
    if kind == 'private_contract' and doc['format'] == 'pdf':
        row['_pages'] = [dict(page=p['page'],text=p['text'],method=p['method'],confidence=p['confidence'],
                              layout=p.get('layout',[]), incomplete=bool(p.get('incomplete')))
                         for p in doc['pages']]
        from .document_review import enrich
        enrich(row['_pages'],raw)
    if match:
        row.update(match_basis=match['match_basis'], match_reason=match['reason'])
        for clause in clauses:
            if clause.get('retryable') and clause['decision']['verdict'] == 'not_run' and not clause.get('reader'):
                clause['reasons'] = ['Đã lưu để tham khảo. Chưa tự xác minh thủ tục.']
    return row, observed, False


def citations(rows, scope):
    if not scope:
        return []
    return [dict(source_id=r['id'], clause_id=c['id'], version=r['version'], title=r['title'],
                 reference=c['reference'], code=c['code'], status=_current_status(c)['status'], source_kind=r['source_kind'],
                 page=c['page'], sha256=r['sha256']) for r in rows for c in r['clauses']
            if c['status'] != 'rejected' and ledger.eligible(r, c, scope)]
