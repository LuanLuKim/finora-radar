"""Contract-specific review checks. Private draft text stays in the PDF store."""
from __future__ import annotations

import logging
import re
from time import monotonic
import unicodedata

from backend.governance import policy_sources as ledger
from backend.shared_state.errors import VersionConflict
from . import originals

DRAFT = 'policy_transcript_draft'
SENSITIVE = re.compile(
    r'\d|[%₫$€]|(?:^|\W)(?:vnd|usd|đồng|nghìn|ngàn|triệu|tỷ|phí|phạt|chiết khấu|lãi|'
    r'tiền|thu hộ|bồi thường|giá trị|thanh toán|hạn|hiệu lực|hết hiệu lực|đến ngày|ngày|tuần|tháng|'
    r'giờ|chậm nhất|kể từ|bàn giao|khiếu nại|ân hạn|gia hạn|trừ khi|miễn|không|'
    r'fee|rate|penalty|amount|payment|charge|valid|effective|until|due|deadline|hours?|days?)(?!\w)', re.I)


def _norm(value):
    return ' '.join(unicodedata.normalize('NFC',value).split())


def enrich(pages, raw):
    """Attach independent observations, preserving all previously stored results."""
    pending = [p for p in pages if p['method']=='ocr' and p.get('layout') and 'second' not in p]
    if not pending:
        return
    try:
        from . import second_reader
        if not second_reader.available():
            return
    except (ImportError, ValueError, OSError):
        return
    stop=monotonic()+19
    for page in pending:
        if monotonic()>=stop:
            break
        regions=[dict(text=page['text'][a:b],box=box) for a,b,box in page['layout']]
        try:
            readings=second_reader.read(raw,page['page'],regions)
            if len(readings)==len(regions):
                page['second']=[s.strip() if isinstance(s,str) and 0<len(s.strip())<=2048 else None
                                for s in readings]
        except Exception as exc:
            # A provider failure puts the scan into mandatory manual review.
            logging.getLogger(__name__).warning('Second reader unavailable (%s)',type(exc).__name__)


def mark(page, regions):
    second={tuple(entry[2]):text for entry,text in zip(page.get('layout',()),page.get('second',()))}
    for r in regions:
        if page['method']=='ocr':
            other=second.get(tuple(r['box'] or ()))
            r['second']=other
            r['comparison']=('unavailable' if not other else
                             'match' if _norm(other)==_norm(r.get('original',r['text'])) else 'disagree')
        r['critical']=bool(SENSITIVE.search(_norm(r['text'])) or r.get('original') or not r['box']
                           or page.get('comparison_ephemeral')
                           or r.get('comparison') in ('unavailable','disagree'))


def verify(pages, checked, submitted=None):
    """Bind the per-region acknowledgement to the exact value and the version being saved."""
    if not isinstance(checked,dict):
        raise ValueError('confirm mandatory regions')
    verified=[]
    for i,page in enumerate(pages):
        if page.get('requires_transcription'):
            value = page['text'] if submitted is None else submitted[i][0]
            original = page.get('machine', page['text'])
            if not _norm(value) or _norm(value)==_norm(original):
                raise ValueError('manual transcription required for unreadable page')
        for j,r in enumerate(page['regions']):
            value=r['text'] if submitted is None else submitted[i][j]
            key=f'{i+1}.{j+1}'
            if value.strip() and (r['critical'] or value!=r['text'] or SENSITIVE.search(_norm(value))):
                if checked.get(key)!=value:
                    raise ValueError('unverified or changed field')
                verified.append(key)
    return verified


def history(store,mid,row):
    return [dict(version=r['version'],actor=r.get('checked_by') or r.get('edited_by') or r['added_by'],
                 at=r.get('checked_at') or r.get('edited_at') or r['added_at'],
                 state=r.get('transcription_status','machine'),contract_id=r['contract_id'])
            for entry in store.history('Z9',ledger.KIND,mid,row['id'])
            if (r:=entry['payload'])['sha256']==row['sha256'] and r['version']<=row['version']]


def draft_key(row):
    return row['id']+'-'+str(row['version'])


def draft(store,mid,row):
    return store.get('Z9',DRAFT,mid,draft_key(row))


def restore(store,mid,row):
    state=draft(store,mid,row)
    if not state:
        return None
    return dict(version=state['version'],actor=state['actor'],at=state['at'],
                **originals.read_text(mid,row,state['blob']))


def save_draft(store,ctx,principal,source_id,body):
    from . import library, transcription
    mid=ctx.merchant_id
    row=store.get('Z9',ledger.KIND,mid,source_id)
    if not row or row.get('format')!='pdf' or row['source_kind']!='private_contract':
        raise KeyError(source_id)
    if (row['superseded'] or any(body.get(k)!=row[k] for k in ('sha256','version','release_id'))
            or not originals.available(mid,row)):
        raise VersionConflict('stale original')
    if principal.roles.get(mid)=='owner' and principal.account_id not in row.get('authors',[row['added_by']]):
        raise PermissionError('independent reviewer')
    state=draft(store,mid,row)
    revision=state['version'] if state else 0
    if type(body.get('draft_version')) is not int or body['draft_version']!=revision:
        raise VersionConflict('concurrent draft')
    key=body.get('contract_id','')
    reason=body.get('reason','')
    values=body.get('regions')
    if (not isinstance(key,str) or key and key not in library.contracts(ctx)
            or not isinstance(reason,str) or len(reason)>300 or not isinstance(values,list)
            or len(values)!=row['pages']):
        raise ValueError('invalid draft')
    pages=transcription.read(mid,row,compare=False)['pages']
    if any(not isinstance(v,list) or len(v)!=len(p['regions']) or any(not isinstance(t,str) or '\x00' in t
           for t in v) for p,v in zip(pages,values)) or sum(len(t) for v in values for t in v)>200000:
        raise ValueError('invalid draft regions')
    payload=dict(regions=values,contract_id=key,reason=reason)
    saved=dict(version=revision+1,actor=principal.account_id,at=ledger.utcnow(),
               authors=sorted({principal.account_id,*(state or {}).get('authors',())}),
               blob=originals.save_text(mid,row,payload))
    ledger.save_transcript_draft(store,mid,principal,row,saved,revision)
    return dict(draft_version=saved['version'],actor=saved['actor'],at=saved['at'])
