"""CPU-only synthetic ranking experiment. Run with the optional ml dependencies."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from random import Random
from time import perf_counter
import argparse
import json

from backend.financial_intelligence.reference_rank import FEATURES, features, rank
from backend.financial_intelligence.reconciliation import resolve_reference
from backend.investigation.text_triage import classify

LIMITS = dict(days=5,absolute_vnd=1,bps=15,cap_vnd=1500,min_similarity=65)


def population(seed, n, month):
    rng = Random(seed)
    for i in range(n):
        now = datetime(2026,month,1,tzinfo=timezone.utc)+timedelta(minutes=i)
        base = dict(currency='VND',shop_id=f'{month}-{i%9}',source_account='provider',origin_period=str(month))
        num = str(rng.randrange(100000,990000))
        amount = rng.randrange(50000,1800000)
        kind = i%8
        changed = num[:2]+str((int(num[2])+1)%10)+num[3:]
        true = 'ORD-'+num
        reference = [true,'TXN-00'+num,'ORD-'+changed,'ORD-'+num[:3]+' '+num[3:],
                     'ORD-'+num[:-1],true,'TXN-00'+num,'ZZZ'+str(9000000+i)][kind]
        bank = dict(base,source_id='bank_statement',row_id=f'B{i}',amount_vnd=amount,
                    reference=reference,at=now.isoformat())
        ids = rng.sample(range(10000),7)
        truth = str(ids[0]) if kind!=7 else None
        lots = []
        for j,uid in enumerate(ids):
            ref = true if not j else 'ORD-'+str(int(num)+j)
            if j==1 and kind==5:  # colliding exact reference
                ref = true
            if j==1 and kind==6:
                ref = 'ORD-0'+num
            net = amount+(rng.choice([0,0,1,-1,9]) if not j else rng.choice([0,1,25,100,500]))
            if kind in (5,6) and j<=1:
                net = amount
            at = now-timedelta(hours=rng.randint(1,24 if not j else 120))
            lots.append(dict(base,source_id='settlements',row_id=str(uid),net_vnd=net,
                             at=at.isoformat(),reference=ref))
        rng.shuffle(lots)
        yield bank,lots,truth,kind


def train():
    from sklearn.linear_model import LogisticRegression
    x,y = [],[]
    for bank,lots,target,_ in population(3647,1400,9):
        for lot in lots:
            x.append(features(bank,lot))
            y.append(lot['row_id']==target)
    fit = LogisticRegression(max_iter=500).fit(x,y)
    # Only relative order matters, so the common intercept cancels.
    return dict(features=list(FEATURES),weights=fit.coef_[0].tolist())


def bench(model):
    result = Counter()
    times = []
    for b,lots,target,kind in population(88011,1600,11):
        start = perf_counter()
        exact = resolve_reference(b,{l['row_id']:l['reference'] for l in lots},b['at'])
        if exact['target']:
            result['exact_correct' if exact['target']==target else 'exact_wrong'] += 1
        elif kind in (5,6):
            result['collisions_kept'] += 1
        else:
            result['target' if target else 'absent'] += 1
            options = rank(model,b,lots,LIMITS)
            if target is None:
                result['false_alert'] += bool(options)
            elif options:
                result['top1'] += options[0]['business_id']==target
                result['top3'] += target in [o['business_id'] for o in options[:3]]
                result['wrong_first'] += options[0]['business_id']!=target
            else:
                result['miss'] += 1
        times.append((perf_counter()-start)*1000)
    return dict(result,p95_ms=round(sorted(times)[int(.95*len(times))],4))


def notes():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import make_pipeline
    from sklearn.linear_model import LogisticRegression
    train = {'fee':['sai phí dịch vụ','thu phí thẻ cao','điều khoản phí','phí cổng thanh toán'],
             'refund':['đòi hoàn tiền','lệnh hoàn chưa xong','hoàn tiền về thẻ','yêu cầu hoàn'],
             'payment':['chưa nhận chuyển khoản','sao kê ngân hàng','giao dịch chưa có','tiền về chưa đủ'],
             'timing':['kỳ sau','ngày đến hạn','chậm quyết toán','lịch trả tiền']}
    holdout = {'fee':['đối tác trừ phí dịch vụ hai lần','biểu phí đã đổi','tiền hoa hồng bị tăng'],
               'refund':['xin xác nhận đã hoàn tiền chưa','chưa thấy khoản hoàn','đã trả hàng nhưng chưa thấy tiền'],
               'payment':['thiếu một dòng sao kê','đã chuyển khoản lần hai','chưa ghi có số dư'],
               'timing':['xin lịch quyết toán kỳ sau','đến hạn vào ngày nào','bao giờ trả'],
               'unknown':['phí hoàn tiền sai kỳ','hẹn gọi lại','đã chuyển khoản hoàn tiền chưa']}
    samples = [(f'{s} {n}',k) for k,words in train.items() for s in words for n in range(18)]
    pipeline = make_pipeline(TfidfVectorizer(analyzer='char_wb',ngram_range=(2,4)),
                             LogisticRegression(C=5)).fit(*zip(*samples))
    counts = Counter()
    for label,words in holdout.items():
        for sentence in words:
            pred = classify(pipeline,sentence)
            counts['defer' if pred is None else 'correct' if pred==label else 'wrong'] += 1
    return counts


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    model = train()
    args.out.write_text(json.dumps(model))
    print(json.dumps(dict(fuzzy=bench(None), logistic=bench(model), notes=notes()),indent=2))
