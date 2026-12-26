"""Synthetic, versioned marketplace and bank observations. No access to matching or its answers."""
import base64
import csv
import io
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

VN = timezone(timedelta(hours=7))
START = datetime(2026,12,3,tzinfo=VN)
SEEDS = (26131, 26147, 26159, 26171, 26183)
TABLES = ('sales_orders','payments','refunds','settlements','settlement_lines','cod_shipments','bank_statement')
KEYS = dict(zip(TABLES, ('order_id','payment_id','refund_id','settlement_id','line_id','shipment_id','statement_line_id')))
DAY = timedelta(days=1)


@dataclass
class World:
    seed: int
    start: datetime
    end: datetime
    shops: tuple
    events: dict
    truth: dict
    terms: dict


def due(at, term):
    day = at.replace(hour=0, minute=0, second=0, microsecond=0)
    if at.hour >= term['cutoff_hour']:
        day += DAY
    for _ in range(term['sla_business_days']+1):
        while day.weekday() >= 5:
            day += DAY
        day += DAY
    return day - timedelta(seconds=1)


def make_world(seed, profile=(10,2), clock=START):
    shops = tuple(f'SHOP-{n+1}' for n in range(len(profile)))
    end = clock + 19*DAY - timedelta(seconds=1)
    world = World(seed, clock, end, shops, {}, {}, {})
    for mid, volume in zip(shops, profile):
        term = dict(percent_bps=135, cutoff_hour=16, sla_business_days=2)
        world.terms[mid] = term
        events = world.events[mid] = {s:[] for s in TABLES}
        truth = world.truth[mid] = []

        def record(table, at, **row):
            events[table].append((int(at.timestamp()), dict(merchant_id=mid, **row)))

        def key(tag, *parts):
            natural = str((seed, mid, tag, parts))
            return tag + sha256(natural.encode()).hexdigest()[:15]

        for day in range(19):
            if day == 7:
                continue
            for slot in range(volume):
                rng = random.Random(f'{seed}/{mid}/{day}/{slot}')
                at = clock + day*DAY + timedelta(hours=9+slot//2, minutes=0 if slot < 2 else rng.randrange(59))
                variant = (day*volume + slot) % 31
                if variant == 3 and day < 18:
                    at = at.replace(hour=23,minute=59)
                oid, pid, txn, ref, sid, code = [key(tag,day,slot) for tag in 'OPTXSK']
                basket = [rng.randrange(40000,800000) for _ in range(rng.choices((1,2,3),(1193,844,363))[0])]
                amount = sum(basket) - rng.choice([0,5000])
                status = {1:'cancelled', 2:'returned'}.get(variant,'delivered')
                record('sales_orders', at, order_id=oid, channel_code='SHOPEE', channel_order_ref=ref,
                       order_time=at.isoformat(), fulfillment_status=status, currency='VND', gmv_vnd=sum(basket),
                       discount_merchant_vnd=sum(basket)-amount, seller_basis_vnd=amount, customer_payable_vnd=amount)
                if status=='cancelled':
                    continue
                cod = variant==4
                parts = [amount]
                if variant==5:
                    parts = [amount//3,amount-amount//3]
                if variant==6:
                    parts.append(amount)
                lines = []
                for n, part in enumerate(parts):
                    pay = pid if not n else key('P',day,slot,n)
                    tx = txn if not n else key('T',day,slot,n)
                    fee = (part*term['percent_bps']+5000)//10000
                    record('payments', at, payment_id=pay, order_id=oid, channel_code='SHOPEE', provider_code='SHOPEE',
                           method_code='COD' if cod else 'ESCROW', provider_txn_id=tx, provider_order_ref=ref,
                           initiated_at=at.isoformat(), completed_at=at.isoformat(), status='success', amount_vnd=part,
                           fee_vnd=fee, net_vnd=part-fee)
                    lines.extend([('sale',part,tx),('payment_fee',-fee,tx)])
                if cod:
                    record('cod_shipments',at,order_id=oid,shipment_id=key('H',oid),carrier='SHOPEE',
                           picked_at=at.isoformat(),cod_amount_vnd=amount,remittance_status='pending')
                if variant in (2,7,8,9):
                    refunded = amount if variant==2 else amount//2
                    when = at + timedelta(minutes=3)
                    state = {7:'pending',9:'failed'}.get(variant,'completed')
                    record('refunds', when, refund_id=key('R',oid), payment_id=pid, order_id=oid,
                           provider_refund_id=key('E',pid), requested_at=when.isoformat(),status=state,
                           completed_at=when.isoformat() if state=='completed' else '', amount_vnd=refunded)
                    if state=='completed':
                        lines.append(('refund',-refunded,txn))
                if variant==10:
                    lines.append(('adjustment',-sum(x for _,x,_ in lines),None))
                if variant==11:
                    lines.append(('adjustment',-rng.randint(1500,3900),None))
                settled = at + timedelta(minutes=5)
                credit = sum(max(x,0) for _,x,_ in lines)
                debit = sum(max(-x,0) for _,x,_ in lines)
                net = credit-debit
                record('settlements',settled,settlement_id=sid,provider_code='SHOPEE',
                       settlement_date=settled.date().isoformat(),paid_out_at=settled.isoformat(),status='paid',
                       gross_credit_vnd=credit,gross_debit_vnd=debit,net_vnd=net,bank_reference=code if net else '')
                for i,(kind,value,tx) in enumerate(lines):
                    record('settlement_lines',settled,line_id=key('L',sid,i),settlement_id=sid,
                           provider_code='SHOPEE',channel_order_ref=ref if tx else '',provider_txn_id=tx or '',
                           line_type=kind,amount_vnd=value)
                # Explicit simulated link from payout instruction to the bank. No real partner API assumed.
                paid = [] if not net or variant in (12,13) else [net]
                if variant in (14,15,16):
                    paid = [net//3, net-net//3-(1 if variant==16 else 0)]
                movements = []
                for i, value in enumerate(paid):
                    booked = settled + timedelta(minutes=2+i)
                    link = code+'0' if i and variant==15 else code
                    bid = key('B',sid,i)
                    record('bank_statement',booked,statement_line_id=bid,bank_ref=key('F',bid),
                           booking_date=booked.date().isoformat(),transaction_at=booked.isoformat(),
                           amount_vnd=value,end_to_end_id=link,description='Payout')
                    if link==code:
                        movements.append((bid,value,booked))
                truth.append(dict(id=sid,due=due(at,term),net=net,order=oid,visible=settled,
                                  movements=movements,gap=net-sum(x for _,x,_ in movements)))
    return world


def channel_views(world, until):
    return {mid:{s:[(v,r.copy()) for v,r in rows if v<=until.timestamp()] for s,rows in tables.items()}
            for mid,tables in world.events.items()}


def export_files(world, as_of):
    result = {}
    for mid,tables in world.events.items():
        result[mid] = {}
        for name, rows in tables.items():
            visible = {}
            for version, row in sorted(rows,key=lambda pair:pair[0]):
                if version<=as_of.timestamp():
                    visible[row[KEYS[name]]] = row.copy()
            result[mid][name] = list(visible.values())
    return result


def csv_file(name, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fields)
    writer.writeheader()
    writer.writerows(rows)
    return dict(source=name, mapping={k:i for i,k in enumerate(fields)},
                data=base64.b64encode(stream.getvalue().encode('utf-8-sig')).decode())


def package(world, folder):
    from .exporter import write_package
    from .population import _reference
    tables = defaultdict(list)
    _reference(tables,'SHOPEE')
    for method in ('ESCROW','COD'):
        tables['sla_policies'].append(dict(provider_code='SHOPEE',method_code=method,sla_business_days=2,
                                           cutoff_hour_local=16,grace_business_days=0))
    for mid, term in world.terms.items():
        tables['merchants'].append(dict(merchant_id=mid,legal_name=mid,trade_name=mid,business_type='household',
                                        channels='SHOPEE',bank_name='SIM'))
        tables['bank_accounts'].append(dict(merchant_id=mid,account_no='SIM'+mid,bank_name='SIM',currency='VND'))
        for method in ('ESCROW','COD'):
            tables['merchant_provider_contracts'].append(dict(term,merchant_id=mid,contract_id=mid+'-'+method,
                provider_code='SHOPEE',method_code=method,rail_code=method,
                effective_from=(world.start-DAY).date().isoformat(),fixed_fee_vnd=0,
                commission_bps=0,payment_fee_bps=0,withholding_bps=0))
    write_package(folder,tables)
