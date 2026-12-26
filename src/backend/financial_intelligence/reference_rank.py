"""Read-only leads. No amount, evidence, acceptance or route is updated here."""
from datetime import timedelta
from math import isfinite
import re

from rapidfuzz.fuzz import ratio
from .reconciliation import instant

FEATURES = ('raw', 'compact', 'numeric', 'exact_amount', 'amount_close', 'near_time')


def _forms(value):
    compact = ''.join(c for c in value.casefold() if c.isalnum())
    digits = re.search(r'[0-9]+$',compact)
    return compact, (digits.group().lstrip('0') or '0') if digits else ''


def features(bank, lot):
    raw, other = bank['reference'], lot['reference']
    a, x = _forms(raw)
    b, y = _forms(other)
    gap = abs(bank['amount_vnd']-lot['net_vnd'])
    hours = (instant(bank['at'])-instant(lot['at'])).total_seconds()/3600
    return [ratio(raw,other)/100,ratio(a,b)/100 if a and b else 0,
            ratio(x,y)/100 if x and y else 0, int(not gap),1/(1+gap),1/(1+hours/24)]


def rank(model, bank, lots, limits):
    if (not bank.get('reference') or not bank.get('amount_vnd') or bank.get('kind')=='compensation'
            or bank.get('parts') or bank.get('reversal_of') or bank.get('source_id')!='bank_statement'):
        return []
    names = {'days','absolute_vnd','bps','cap_vnd','min_similarity'}
    if (set(limits)!=names or any(type(n) is not int or n<0 for n in limits.values())
            or limits['days']>366 or limits['bps']>10000 or not 1<=limits['min_similarity']<=100):
        raise ValueError('Invalid candidate limits')
    if model and (model['features']!=list(FEATURES) or len(model['weights'])!=len(FEATURES)
                  or not all(isfinite(v) for v in model['weights'])):
        raise ValueError('Invalid ranking model')
    candidates = []
    for lot in lots:
        if (lot['source_id']!='settlements' or not lot.get('reference') or not lot.get('net_vnd')
                or any(bank[k]!=lot[k] for k in ('shop_id','source_account','origin_period','currency'))
                or lot['currency']!='VND' or bank['amount_vnd']*lot['net_vnd']<=0):
            continue
        span = instant(bank['at'])-instant(lot['at'])
        if not timedelta()<=span<=timedelta(days=limits['days']):
            continue
        delta = lot['net_vnd']-bank['amount_vnd']
        tolerance = min(limits['cap_vnd'], max(limits['absolute_vnd'], abs(lot['net_vnd'])*limits['bps']//10000))
        if abs(delta)>tolerance:
            continue
        values = features(bank,lot)
        similarity = max(values[:3])
        if similarity*100 < limits['min_similarity']:
            continue
        score = sum(x*w for x,w in zip(values,model['weights'])) if model else similarity
        candidates.append(dict(business_id=lot['row_id'], row_id=bank['row_id'], score=round(score,6),
                               delta_vnd=delta, similarity=round(similarity*100,2), review_only=True))
    return sorted(candidates,key=lambda c:(-c['score'],c['business_id']))


def review(result, rows, limits, model):
    """Add leads for unspent receipts. Ranking never selects or spends a candidate."""
    from backend.common.canonical import digest

    headers = [r for r in rows if r['source_id']=='settlements']
    banks = {r['row_id']: r for r in rows if r['source_id']=='bank_statement'}
    by_id = {p['key']['business_id']:p for p in result['packets']}
    leads = {}
    for item in result['unallocated']:
        if item['reason']!='no_reference_match':
            continue
        bank = banks[item['row_id']]
        options = rank(model, bank, headers, limits)
        for index, option in enumerate(options, 1):
            sid = option['business_id']
            leads.setdefault(sid,[]).append(dict(option,reason='unconfirmed_reference',
                rank=index, candidate_count=len(options), revision=bank['revision']))
    for sid, items in leads.items():
        packet = by_id[sid]
        packet['alternatives'].extend(items)
        packet['evidence_digest'] = digest([packet['evidence_digest'],items])
        if packet['disposition']=='matched':
            packet.update(disposition='investigate',reason='possible_duplicate')
