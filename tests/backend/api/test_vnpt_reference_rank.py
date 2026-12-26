from test_vnpt_reconciliation import lot, rule, calc, one, row, DUE
import pytest

ALIAS = rule('numeric_alias',dict(source='TXN-',target='ORD-'))


def test_alias_is_scoped_and_ambiguous_codes_never_spend():
    a = lot('first','ORD-0942',50001,(50000,))
    a[-1]['reference']='TXN-000942'
    assert one(a)['allocated_vnd']==0
    packet = one(a, rules=[ALIAS])
    assert (packet['allocated_vnd'], packet['open_vnd'])==(50000,1)
    for r in [dict(ALIAS,shop_id='other'),dict(ALIAS,source_account='other'),dict(ALIAS,valid_to=a[-1]['at'])]:
        assert one(a,rules=[r])['allocated_vnd']==0
    for other in ['ORD-942','TXN-000942']:
        result = calc(a+lot('second',other,50000,()),rules=[ALIAS])
        assert all(p['allocated_vnd']==0 for p in result['packets'])
    for ref in ['TXN-+942','TXN-９４２','XTXN-00942','TXN-00942X']:
        assert one([*a[:-1], dict(a[-1],reference=ref)],rules=[ALIAS])['allocated_vnd']==0
    assert one([*a[:-1],dict(a[-1],kind='compensation')],rules=[ALIAS])['allocated_vnd']==0


def test_fuzzy_money_and_date_limits_are_only_advice():
    from backend.financial_intelligence.reference_rank import rank
    h = lot(ref='ORD-0942',total=100000,paid=())[0]
    b = row(2,'B',reference='TXN-000942',amount_vnd=99990)
    limits = dict(days=2,absolute_vnd=1,bps=2,cap_vnd=10,min_similarity=70)
    assert rank(None,b,[h],limits)[0]['delta_vnd']==10
    for change in [dict(amount_vnd=99989),dict(amount_vnd=-100000),dict(kind='compensation'),
                   dict(at='2026-11-17T10:02:18+07:00'),dict(origin_period='x'),dict(shop_id='x'),
                   dict(source_account='x'),dict(reference='unrelated'),dict(reversal_of='abc')]:
        assert not rank(None,dict(b,**change),[h],limits)
    assert one(lot(ref='ORD-0942',total=100000,paid=())+[b])['allocated_vnd']==0
    with pytest.raises(ValueError):
        rank(None,b,[h],dict(limits,bps=-1))


def test_shadow_double_payment_reopens_matched_without_spending_or_approving():
    from backend.financial_intelligence.reference_rank import review
    limits = dict(days=1,absolute_vnd=1,bps=1,cap_vnd=10,min_similarity=85)
    rows = lot(ref='EXP-00182',total=53871,paid=(53871,))
    rows.append(row(2,'unseen',reference='P-0182',amount_vnd=53870))
    result = calc(rows)
    assert result['packets'][0]['disposition']=='matched'
    review(result,rows,limits,None)
    packet, = result['packets']
    assert packet['open_vnd']==0 and packet['allocated_vnd']==53871
    assert packet['disposition']=='investigate'
    assert packet['alternatives'][0]['review_only'] and result['unallocated'][0]['amount_vnd']==53870
    assert result['unallocated'][0]['row_id']=='unseen'


def test_order_reference_disagrees_with_exact_payout():
    from backend.financial_intelligence.order_check import check
    from types import SimpleNamespace
    class Record(dict):
        @property
        def key(self):
            return self['key']
    rows = lot('batch','ref',78501,(30000,48501))
    rows[1].update(charge_id='tx',provider='pay')
    tables = dict(sales_orders=[Record(key='o1',channel_order_ref='ORD-0942',channel_code='shop'),
                                Record(key='o2',channel_order_ref='ORD-0943',channel_code='shop')],
                  payments=[Record(key='a',status='success',order_id='o1',provider_order_ref='TXN-000942',provider_code='pay',
                                   provider_txn_id='tx',channel_code='shop',completed_at=rows[1]['at'])])
    snapshot=SimpleNamespace(merchant_id=rows[0]['shop_id'],records=tables.get)
    for n, line in enumerate(rows[2:4],1):
        line.update(charge_id=f'other-{n}',provider='pay')
        tables['payments'].append(Record(tables['payments'][0],key=f'p-{n}',provider_txn_id=line['charge_id']))
    rules=[dict(ALIAS,source_id='payments',provider='pay')]
    assert check(snapshot,rows,rules,DUE)=={}
    tables['payments'][0]['provider_order_ref']='TXN-000943'
    assert check(snapshot,rows,rules,DUE)['batch'][0]['reason']=='order_conflict'
    tables['payments'][0]['order_id']=None
    tables['sales_orders'].append(Record(key='o3',channel_order_ref='ORD-943',channel_code='shop'))
    assert check(snapshot,rows,rules,DUE)['batch'][0]['reason']=='order_conflict'


def test_split_credits_cannot_cross_orders_even_with_same_total():
    from random import Random
    random=Random(987124)
    for i in range(250):
        total=random.randrange(2000,200000000)
        part=random.randrange(1,total)
        a,b=f'ORD-{100000+i}',f'ORD-{200000+i}'
        rows=lot('one',a,total,(part,total-part))+lot('two',b,total,())
        random.shuffle(rows)
        result=calc(rows+rows,rules=[ALIAS])
        first,second=result['packets']
        assert first['disposition']=='matched' and second['open_vnd']==total
        for r in rows:
            if r['source_id']=='bank_statement' and r['row_id'].endswith('1'):
                r['reference']=b
        result=calc(rows,rules=[ALIAS])
        assert sorted(p['open_vnd'] for p in result['packets'])==sorted([part,total-part])
        assert all(p['disposition']=='investigate' for p in result['packets'])
