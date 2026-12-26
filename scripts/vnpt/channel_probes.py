"""Small independent probes of the current S01 matcher. No downstream case creation."""
from datetime import date, timedelta
import json
import random
from time import process_time

from backend.common.canonical import to_plain
from backend.data_integration.models import NormalizedDataSnapshot, Record, SourceRef
from backend.financial_intelligence.matching import EngineConfig, build_index
from .channel_world import SEEDS


def scenarios(seed):
    rng = random.Random(seed)
    num = str(rng.randrange(1000, 9999))
    code = num.zfill(6)
    target = 'K' + code
    amount = rng.randint(50000, 200000) * 6
    a, b = amount//3, amount-amount//3
    day = date(2026, 12, 4) + timedelta(days=7*rng.randrange(3))
    inputs, truth = {}, {}

    def add(name, expected, level='direct', context=None, **tables):
        inputs[name] = dict(tables=tables, evidence=context or {}, day=day)
        truth[name] = dict(level=level, **expected)

    def order(ref):
        return dict(channel_order_ref=ref, customer_payable_vnd=amount)

    def pay(ref, tx='T', provider='M', **more):
        return dict(provider_order_ref=ref, provider_txn_id=tx, method_code='ESCROW', status='success',
                    amount_vnd=amount, provider_code=provider, **more)

    codes = [
        ('#'+num,num,None,'display-prefix'), ('HN-'+code,code,'DN-'+code,None),
        (num+'-25',num+'-26',None,None), ('WEB-'+code,'8'+num,None,None),
        ('A-'+num,num,None,'historical-prefix'), (code,num,None,'width-six'),
        ('A-'+num[:2]+'-'+num[2:],'A'+num[0]+'-'+num[1:],None,None),
        ('dh'+num,'DH'+num,None,'case-insensitive'), (' '+num+'\u00a0',num,None,'trim'),
        ('０'+num,'0'+num,None,None), ('O'+num,'0'+num,None,None),
        ('HN'+code,code,'DN'+code,None), (code*3,code*2+code[:3]+'000',None,None),
        ('12-03','2026-03-12',None,None), ('X,\n'+code,'X,\n'+code,None,'quoted-cell'),
        ('DH'+code,'DH'+code+'7',None,None), ('DH'+code,'DH'+code+' + SO'+code,'SO'+code,None),
        ('QR'+code,None,'SO'+code,None), (num,'S'+num,'S'+num,None),
    ]
    for i, (left,right,other,rule) in enumerate(codes,1):
        orders = {'A':order(left)}
        if other:
            orders['B'] = order(other)
        payment = pay(right, **({'order_id':'A'} if i==19 else {}))
        add(f'variant-{i:02}',dict(destination='A' if rule else None),
            'approximate' if rule or i in (13,14,17) else 'direct', dict(rule=rule),
            sales_orders=orders,payments={'P':payment})
    for name, ref, extra in [('prefix_before_collision','HN-'+code,dict(prefix='HN-')),
                             ('mapping_arrives','WEB-'+code,dict(mapping={'8'+num:'WEB-'+code}))]:
        add(name,dict(destination='A'),'approximate',extra,sales_orders={'A':order(ref)},
            payments={'P':pay(code if 'prefix' in extra else '8'+num)})
    common = dict(sales_orders={'A':order(code)})
    for i, second, n in [(20,pay(code,'T2'),2),(21,pay(code),1),(22,pay(code,provider='N'),2)]:
        add(f'variant-{i}',dict(captured=amount*n),payments={'P':pay(code),'Q':second},**common)
    add('variant-23',dict(shipments=2, collect=a),'approximate',
        cod_shipments={'H':dict(order_id='A',cod_amount_vnd=a),
                       'J':dict(order_id='A',cod_amount_vnd=b,status='returned')},**common)
    def refund(key, value):
        return dict(payment_id='P',order_id='A',provider_refund_id=key,amount_vnd=value,status='completed')
    add('variant-24',dict(refunded=a+a//2),payments={'P':pay(code)},
        refunds=dict(R=refund('1',a),S=refund('2',a//2),U=refund('1',a),V=refund('1',a)),**common)

    def lot(name, links, connected, *, twin=False, details=None, net=amount, context=None, level='direct'):
        header = dict(bank_reference=target,net_vnd=net,status='paid')
        bank = {k:dict(amount_vnd=v, end_to_end_id=ref, booking_date=day+timedelta(days=offset))
                for k,v,ref,offset in links}
        lines = {str(i):dict(settlement_id='S',amount_vnd=v,channel_order_ref=code+str(i))
                 for i,v in enumerate(details or [net])}
        add(name,dict(bank=connected,open_vnd=net-sum(connected.values())),level,context,
            settlements={'S':header,**({'T':header} if twin else {})},bank_statement=bank,
            settlement_lines=lines,sales_orders={str(i):order(code+str(i)) for i in range(len(lines))})

    x,y = ('X',a,target,0),('Y',b,target,1)
    lot('variant-25',[x],{},twin=True)
    lot('variant-26',[('X',amount,target+'0',0)],{},level='approximate')
    for i,revision in [(27,2),(28,1)]:
        add(f'variant-{i}',dict(action='review'),'unavailable',
            dict(previous=order(code),revision_before=1,revision_after=revision),
            sales_orders={'A':order('#'+code)},payments={'P':pay(code)})
    lot('variant-29',[x,y,('Z',-a,target,5)],dict(X=a,Y=b,Z=-a))
    lot('split',[x,y],dict(X=a,Y=b))
    lot('split_reverse',[y,x],dict(X=a,Y=b))
    lot('no_reference',[x,('Y',b,None,1)],dict(X=a))
    lot('reversed',[x,y,('Z',-b,target,6)],dict(X=a,Y=b,Z=-b),details=[a,b])
    for lag in (0,4):
        lot('partial_'+str(lag),[x],dict(X=a),level='approximate',
            context=dict(as_of=day+timedelta(days=lag),due=day+timedelta(days=3)))
    lot('two_subsets',[(str(i),v,None,0) for i,v in enumerate([a,b,amount//2,amount//2])],{})
    lot('many_many',[x,y],dict(X=a,Y=b),details=[amount//2,amount//2],context=dict(allocation=None))
    fee = amount//500
    for known in (False,True):
        lot('fee_'+str(known),[('X',amount-fee,target,0)],dict(X=amount-fee),
            details=[amount,-fee] if known else [amount],net=amount-fee if known else amount,
            context=dict(fee_receipt=fee if known else None))
    for reason in ['missing_page','wallet_not_withdrawn']:
        lot(reason,[],{},context=dict(hold=reason),level='unavailable')
        truth[reason]['open_vnd'] = None
    return inputs, truth


def run(inputs):
    observed = {}
    for name, fixture in inputs.items():
        def records(table, rows):
            return tuple(Record(table,key,'shop',fields,SourceRef('sim',table,key,'shop','','','1'))
                         for key,fields in rows.items())
        data = {k:records(k,v) for k,v in fixture['tables'].items()}
        snapshot = NormalizedDataSnapshot('shop','sim','1',fixture['day'],'Asia/Ho_Chi_Minh',data,{},{},(),())
        ix = build_index(snapshot,frozenset(),EngineConfig())
        banks = {row.key:row.get('amount_vnd') for rows in ix.bank_by_settlement.values() for row in rows}
        booked = sum(p.get('amount_vnd') for oid in ix.orders for p in ix.captures(oid))
        refunded = sum(r.get('amount_vnd') for rows in ix.refunds_by_order.values() for r in rows)
        observed[name] = dict(bank=banks,allocations=ix.allocations,conflicts=ix.pay_conflict,
                              ambiguities=ix.ambiguities,links=ix.links,destination=ix.pay_order.get('P'),
                              captured=booked,refunded=refunded,shipments=sum(map(len,ix.shipments_by_order.values())),
                              totals={k:ix.settlement_amounts(k) for k in ix.settlements},cases_sent=None,
                              open_vnd=None,action=None)
    return observed


if __name__ == '__main__':
    results = {}
    for seed in SEEDS:
        inputs, truth = scenarios(seed)
        start = process_time()
        observed = run(inputs)
        results[seed] = dict(cpu_seconds=process_time()-start,inputs=inputs,truth=truth,observed=observed)
    print(json.dumps(to_plain(results),ensure_ascii=False,indent=2))
