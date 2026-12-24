"""Local, attributable corrections. Original bytes, raw quote and derived text stay distinct."""
from copy import deepcopy
import re

from backend.governance import policy_sources as ledger
from backend.policy_catalog import documents
from backend.shared_state.errors import VersionConflict
from . import document_review, library, originals


def suggestion(text):
    # Suggestions only. Do not "repair" numbers, identifiers, dates, conditions or negations.
    for pattern, value in [(r'\bvận (?:chuyền|chuyễn|chuyên)\b', 'vận chuyển'),
                           (r'\bchuyền tiền\b', 'chuyển tiền'), (r'\bđôi soát\b', 'đối soát'),
                           (r'\bhồ sơ gôm\b', 'hồ sơ gồm'), (r'\bngảy\b', 'ngày'),
                           (r'\bngày lảm việc\b', 'ngày làm việc'),
                           (r'\bhợp đòng\b', 'hợp đồng'), (r'\bđói soát\b', 'đối soát')]:
        text = re.sub(pattern, lambda m: value.upper() if m[0].isupper() else
                      value.capitalize() if m[0][0].isupper() else value, text, flags=re.I)
    return text


def _machine(mid, row):
    saved = None
    if row.get('machine_text'):
        saved = originals.read_text(mid, row, row['machine_text'])
        if all('layout' in page for page in saved):
            return saved
    original = originals.download(mid, row)
    doc = documents.read_contract(dict(format='pdf',source_kind='private_contract',content=original['content']))
    pages = [dict(page=p['page'], text=p['text'], method=p['method'], confidence=p['confidence'],
                  layout=p.get('layout', []), incomplete=bool(p.get('incomplete'))) for p in doc['pages']]
    if saved is None:
        return pages
    # Older uploads did not have geometry. Never replace their original OCR.
    for old, new in zip(saved,pages):
        old['layout'] = new['layout'] if old['text'] == new['text'] else []
        if new['incomplete'] or (old['method']=='native' and new['method']=='ocr'):
            old['incomplete'] = True
    return saved


def _regions(text, layout):
    """Cover every non-whitespace character. Unlocated text stays editable in reading order."""
    result = []
    last = 0
    def add(start, end, box):
        nonlocal last
        result.append(dict(before=text[last:start], text=text[start:end], box=box))
        last = end
    def gap(end):
        base = last
        for m in re.finditer(r'[^\r\n]+',text[base:end]):
            if m[0].strip():
                add(base+m.start(),base+m.end(),None)
    for start,end,box in layout:
        if not last <= start < end <= len(text) or not text[start:end].strip():
            continue
        gap(start)
        add(start,end,box)
    gap(len(text))
    if not result:
        add(0,len(text),None)
    return result, text[last:]


def _rebuild(source, values, suffix):
    if not isinstance(values,list) or len(source)!=len(values):
        raise ValueError('wrong number of regions')
    layout, parts, offset = [], [], 0
    for item,value in zip(source,values):
        if (not isinstance(value,str) or (item['text'].strip() and not value.strip())
                or item['box'] and ('\n' in value or '\r' in value)):
            raise ValueError('invalid region')
        parts.extend([item['before'],value])
        start = offset + len(item['before'])
        offset = start + len(value)
        if item['box']:
            layout.append([start,offset,item['box']])
    return ''.join(parts)+suffix, layout


def _current(mid,row,pages):
    edited = originals.read_text(mid,row,row['transcript']) if row.get('transcript') else None
    layouts = originals.read_text(mid,row,row['transcript_layout']) if row.get('transcript_layout') else None
    for i,p in enumerate(pages):
        machine = p['text']
        # Early archives kept the missing-scanner warning but dropped its per-page flag.
        p['incomplete'] = bool(p.get('incomplete') or (p['method']=='native' and any(
            w.startswith(f"Trang {p['page']} cần OCR.") for w in row.get('warnings', ()))))
        p['requires_transcription'] = p['incomplete'] or (p['method']=='ocr' and not machine.strip())
        original, _ = _regions(machine,p['layout'])
        if edited is not None:
            p.update(text=edited[i],machine=machine)
            if layouts:
                p['layout']=layouts[i]
            elif edited[i]!=machine:
                p['layout']=[]
        if p['requires_transcription']:
            # A searchable footer is not a region covering the scanned body. Keep one
            # unplaced, multiline field through correction and independent approval.
            regions, p['suffix'] = [dict(before='', text=p['text'], box=None)], ''
        else:
            regions, p['suffix'] = _regions(p['text'],p['layout'])
        p['regions'] = regions
        by_box = {tuple(r['box']):r['text'] for r in original if r['box']}
        for r in regions:
            if r['box'] and (raw := by_box.get(tuple(r['box']))) and raw!=r['text']:
                r['original']=raw
            if p['method']=='ocr' and (tip := suggestion(r['text']))!=r['text']:
                r['suggestion']=tip
        if p['method']=='ocr' and (proposed := suggestion(p['text'])) != p['text']:
            p['suggestion'] = proposed
        document_review.mark(p,regions)
        p.pop('second',None)
        p.pop('layout',None)
    return pages


def read(mid, row, *, compare=True):
    pages = _machine(mid,row)
    if compare:
        pending = [p for p in pages if p['method']=='ocr' and p.get('layout') and 'second' not in p]
        if pending:
            # Read old scans on demand without changing the signed/archive version. The
            # same fields need manual confirmation even when this temporary read agrees.
            from base64 import b64decode
            document_review.enrich(pending, b64decode(originals.download(mid,row)['content'], validate=True))
            for p in pending:
                p['comparison_ephemeral'] = True
    pages = _current(mid,row,pages)
    return dict(sha256=row['sha256'],version=row['version'],pages=pages)


def _binding(mid, row, choices, key, pages, *, override=False, raw=False):
    from .intake import _CODE, _LINK, _NAMES, _PROVIDER
    if not isinstance(key,str) or key not in choices:
        raise PermissionError('unknown contract')
    contract = choices[key]
    if row['contract_id'] and row['contract_id'] != key and not override:
        raise ValueError('already filed')
    # Both the unmodified text and the full revised text must be consistent with this store.
    text = '\n'.join(p['text'] for p in pages)
    providers = {_NAMES[n] for n in _PROVIDER.findall(re.sub(r'[^a-z0-9&]+',' ',documents._fold(_LINK.sub(' ',text))))}
    if (any(s.upper()!=mid for s in re.findall(r'\bMCH-\d+\b',text,re.I))
            or any(c.upper()!=key for p in pages for c in _CODE.findall(p['text'])
                   if not (raw and override and p['method']=='ocr')) or providers-{contract.provider_code}):
        raise ValueError('source scope mismatch')
    return contract


def correct(store, ctx, principal, source_id, body):
    mid = ctx.merchant_id
    field = 'regions' if 'regions' in body else 'texts'
    if ((set(body)-{'checked','draft_version','reason'}) != {'version','sha256','release_id',field,'compared','contract_id'}
            or type(body['version']) is not int or body['compared'] is not True):
        raise ValueError('invalid correction')
    row = deepcopy(store.get('Z9', ledger.KIND, mid, source_id))
    if not row or row['id'] != source_id or row['source_kind'] != 'private_contract' or row['format'] != 'pdf':
        raise KeyError(source_id)
    if (row['superseded'] or any(body[k] != row[k] for k in ('release_id','version','sha256'))
            or not originals.available(mid, row)):
        raise VersionConflict('stale or missing original')
    if principal.roles.get(mid)=='owner' and principal.account_id not in row.get('authors',[row['added_by']]):
        raise PermissionError('return to maker instead')
    machine = _machine(mid,row)
    draft = document_review.draft(store,mid,row)
    if type(body.get('draft_version',0)) is not int or body.get('draft_version',0)!=(draft or {}).get('version',0):
        raise VersionConflict('draft changed')
    submitted = body[field]
    if not isinstance(submitted,list) or len(submitted)!=row['pages']:
        raise ValueError('invalid layout')
    current = _current(mid,row,deepcopy(machine))
    if field=='texts':
        # A legacy page acknowledgement can attest to exactly one field. Never merge
        # cells, remove a line, or silently discard coordinates to fit the old schema.
        for old,page,value in zip(machine,current,submitted):
            if (len(page['regions'])!=1 or len(_regions(old['text'],old['layout'])[0])!=1
                    or not isinstance(value,str) or '\n' in value or '\r' in value):
                raise ValueError('per-region correction required')
            page['regions'][0].update(before='', critical=True)
            page['suffix'] = ''
        submitted = [[t] for t in submitted]
    rebuilt = [_rebuild(p['regions'],values,p['suffix']) for p,values in zip(current,submitted)]
    texts, layouts = [v[0] for v in rebuilt], [v[1] for v in rebuilt]
    if (not isinstance(texts,list) or len(texts)!=row['pages'] or any(not isinstance(t,str)
            or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]',t) for t in texts)
            or sum(map(len,texts))>documents.MAX_CHARS or not any(t.strip() for t in texts)):
        raise ValueError('invalid pages')
    original_texts = [p['text'] for p in machine]
    previous = originals.read_text(mid,row,row['transcript']) if row.get('transcript') else original_texts
    if any(p.strip() and not t.strip() for p,t in zip(previous,texts)):
        raise ValueError('missing page')
    if texts == previous and row.get('transcript') and not row.get('return_note') and not draft:
        raise ValueError('no changes')
    choices = library.contracts(ctx)
    from .intake import _CODE, _MARKER
    key = body['contract_id']
    override = bool(row['contract_id'] and row['contract_id'] != key) or any(
        c.upper()!=key for p in machine for c in _CODE.findall(p['text']))
    contract = _binding(mid,row,choices,key,machine,override=override,raw=True)
    pages = [dict(p,text=t) for p,t in zip(machine,texts)]
    _binding(mid,row,choices,key,pages,override=override)
    if override:
        reason = body.get('reason','')
        if (not isinstance(reason,str) or not 10<=len(reason.strip())<=300
                or not any(p['method']=='ocr' for p in machine)
                or (row['provider_code'] and row['provider_code']!=contract.provider_code)
                or not any(key in [m.upper() for m in _CODE.findall(t)] for t in texts)):
            raise ValueError('correction requires an OCR mismatch and explanation')
        row['binding_change']=dict(previous=row['contract_id'],corrected=key,
            reason=reason.strip(),actor=principal.account_id,
            recognized=sorted({c.upper() for p in machine for c in _CODE.findall(p['text'])}))
    from .intake import match_document
    check = match_document(dict(pages=[dict(text=t,method='native') for t in texts if t.strip()]),
                           choices,merchant_id=mid)
    had_code = any(_CODE.search(t) for t in original_texts + previous)
    if had_code and not any(_CODE.search(t) for t in texts):
        raise ValueError('missing contract number')
    if (not row['contract_id'] or override or had_code or any(_MARKER.search(t) for t in texts)
            ) and check['contract_id'] != contract.contract_id:
        raise ValueError('source not identified')
    confirmed=document_review.verify(current,body.get('checked'),submitted)
    archive = ledger.records(store,mid)
    peers = [r for r in archive if r['contract_id']==contract.contract_id and r['id']!=row['id']]
    if not row['contract_id'] or override:
        if any(r['sha256']==row['sha256'] for r in peers):
            raise VersionConflict('already filed')
        original = originals.download(mid,row)
        row.update(contract_id=contract.contract_id,provider_code=contract.provider_code,
                   match_basis='manual',match_reason='Đã đối chiếu mã trong bản chép. Cần người khác rà lại.')
        originals.save(mid,row,original)
    doc = dict(format='pdf',source_kind='private_contract',sha256=row['sha256'],pages=pages,warnings=[])
    try:
        clauses = library._clauses(doc,contract,peers,True,ctx.as_of.date().isoformat(),False)
    except library.NoContent:
        clauses = []
        doc['warnings'].append('Chưa tách được điều khoản. Bản chép chỉ lưu để đối chiếu.')
    prior = {c['id']:c for c in row['clauses']}
    for c in clauses:
        if prior.get(c['id'],{}).get('status')=='rejected':
            c.update(prior[c['id']])
            continue
        c.pop('retryable',None)
        c.update(status='needs_review',period_verified=False,edited_by=principal.account_id,
                 edited_at=ledger.utcnow(),reasons=['Bản chép cần được kiểm tra độc lập trên PDF gốc.'])
        c['warnings'].append('Chỉ đối chiếu. Bản chép không thay đổi điều khoản đã áp dụng.')
    row.update(clauses=clauses, scope_verified=False, confirmed_fields=confirmed,
               machine_text=originals.save_text(mid,row,machine),
               transcript=originals.save_text(mid,row,texts),version=row['version']+1,
               authors=sorted({*row.get('authors',()),row['added_by'],principal.account_id,*(draft or {}).get('authors',())}),
               warnings=list(dict.fromkeys(row['warnings']+doc['warnings'])), transcription_status='needs_review',
               edited_by=principal.account_id, edited_at=ledger.utcnow())
    row['transcript_layout'] = originals.save_text(mid,row,layouts)
    for k in ('return_note','checked_by','checked_at','reviewed_fields'):
        row.pop(k,None)
    return ledger.save_correction(store,mid,principal,row,draft_version=(draft or {}).get('version',0))
