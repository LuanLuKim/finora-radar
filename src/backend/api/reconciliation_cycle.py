"""Opt-in, server-owned settlement schedules over committed inputs. All clocks are aware."""
from datetime import datetime, timezone
import json
import logging
from math import isfinite
import os
from pathlib import Path

from backend.common.canonical import digest
from backend.data_integration.channels import Marketplace, Bank
from backend.financial_intelligence.reconciliation import SOURCES, from_snapshot, instant, text
from backend.financial_intelligence.reconciliation_store import publish
from backend.financial_intelligence.order_check import check
from backend.orchestrator import published_discrepancies as inbox
from backend.orchestrator.assurance import AUTHOR, ZONE
from backend.shared_state.errors import VersionConflict
from .background import run_every
from .channel_sync import Sync

JOB = 'settlement_delivery'
LOG = logging.getLogger(__name__)


def _inputs(ctx, plan):
    # The operator attests a dedicated source partition. No deduction from dates or amounts.
    account, lots = text(plan['account']), plan['batches']
    scope, dues = {}, {}
    for source in SOURCES:
        for record in ctx.snapshot.records(source):
            if source == 'bank_statement':
                period = plan['bank_periods'][record.key]
            else:
                sid = record.key if source == 'settlements' else record.get('settlement_id')
                period = lots[sid]['period']
                dues[sid] = lots[sid].get('due_at')
            scope[source, record.key] = account, text(period)
    rows, coverage = from_snapshot(ctx.snapshot, account, scope, dues)
    for row in rows:
        if row['source_id']=='bank_statement' and row['row_id'] in plan.get('compensations', []):
            row['kind'] = 'compensation'
    return rows, coverage


class Cycle:
    def __init__(self, api, shops, *, clock=None, checkpoint=lambda point: None):
        self.api, self.shops, self.store = api, shops, api.workflow.store
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.checkpoint = checkpoint
        self.last = {}
        for plan in shops.values():
            text(plan['account'])
            for when in plan.get('checkpoints', []):
                instant(when)
            for lot in plan['batches'].values():
                text(lot['period'])
                if lot.get('due_at'):
                    instant(lot['due_at'])
        self.links = {}
        for mid, plan in shops.items():
            links = self.links[mid] = {}
            for sid, lot in plan['batches'].items():
                if 'erp' in lot:
                    alias = lot['erp']
                    pair = text(alias['source_system']), text(alias['external_case_id'])
                    if pair in links:
                        raise ValueError('Duplicate ERP alias')
                    links[pair] = dict(shop_id=mid,source_account=plan['account'],object_type='batch',
                                       business_id=sid,origin_period=lot['period'])
        api.cycle = self

    def _save(self, mid, job, version):
        self.store.put(ZONE, JOB, mid, 'current', job, AUTHOR, version,
                       expected_release_id=job['release'])

    def _deliver(self, state, job, version):
        mid = state['ctx'].merchant_id
        with self.store.transaction(mid):
            self.store.require_active_release(mid, job['release'])
            for task in job['tasks']:
                packet = self.api.db.get_artifact(mid,'Z3','Reconciliation',task['id'])['payload']
                if digest(packet) != task['digest']:
                    raise VersionConflict('Publication changed')
                receipt = inbox.receive(self.store, state, packet, **task['scope'],
                                        contributors=job['contributors'])
                if (receipt['fingerprint'] != digest([packet, task['scope']])
                        or receipt['revision'] != packet['revision']
                        or receipt['release_id_seen'] != job['release']
                        or receipt['route'] != task['route']):
                    raise VersionConflict('Unconfirmed delivery')
            self.checkpoint('delivered')
            self._save(mid, dict(job, pending=False), version)

    def run(self, mid, *, early=False):
        with self.api._lock:
            plan = self.shops[mid]
            ctx, release = self.api.binding(mid)
            state = dict(ctx=ctx, release=release)
            now = self.clock()
            stamp = now.isoformat()
            instant(stamp)
            entry = self.store.get_entry(ZONE, JOB, mid, 'current')
            prior = entry['payload'] if entry else {}
            version = entry['version'] if entry else 0
            if prior and prior['account'] != plan['account']:
                raise VersionConflict('Cannot remap a live source partition')
            if prior.get('pending') and prior['release']==release.release_id:
                self._deliver(state, prior, version)
                version += 1
            previous = instant(prior['at']) if prior else None
            times = [instant(t) for t in plan.get('checkpoints', [])]
            times += [instant(lot['due_at']) for lot in plan['batches'].values() if lot.get('due_at')]
            changed = prior.get('release') != release.release_id or prior.get('policy') != digest(plan)
            due = any((previous is None or previous < at) and at <= now for at in times)
            if not (early or changed or due):
                return dict(release_id=release.release_id, published=0)
            rows, coverage = _inputs(ctx, plan)
            # A balanced payout cannot prove that each sale was recorded by the shop.
            refs = {r.key:r.get('channel_order_ref') for r in ctx.snapshot.records('settlement_lines')}
            checked = [dict(r,order_ref=refs[r['row_id']]) for r in rows if r['source_id']=='settlement_lines']
            order_issues = check(ctx.snapshot, checked, plan.get('order_rules', ()), stamp)
            tasks = []
            with self.store.transaction(mid):
                self.store.require_active_release(mid, release.release_id)
                packets = publish(self.api.db, mid, plan['account'], rows, coverage, stamp,
                                  release_id=release.release_id, rules=plan.get('rules', ()),
                                  review_limits=plan.get('review_limits'),rank_model=plan.get('rank_model'),
                                  order_issues=order_issues)
                for p in packets:
                    lot = plan['batches'][p['key']['business_id']]
                    scope = dict(required_sources=sorted(SOURCES), period_ref=lot.get('period_ref'),
                                 order_ids=sorted(set(lot.get('order_ids', []))), additional_fee=None)
                    inbox._validate(mid,p,scope)
                    route = inbox._route(p,scope,instant(p['as_of']))['route']
                    tasks.append(dict(id=digest(p['key']),digest=digest(p),scope=scope,route=route))
                actors = {a['payload']['actor'] for a in self.api.db.list_artifacts(mid,'Z1','source_bundle')
                          if not a['payload'].get('channel_import')}
                job = dict(account=plan['account'], at=stamp, policy=digest(plan), release=release.release_id,
                           tasks=tasks, contributors=sorted(actors), pending=True)
                self._save(mid, job, version)
            self.checkpoint('published')
            self._deliver(state,job,version+1)
            return dict(release_id=release.release_id, published=len(tasks))

    def tick(self, stop=None):
        for mid in self.shops:
            if stop and stop.is_set():
                break
            try:
                self.last[mid] = self.run(mid)
            except Exception as exc:
                self.last[mid] = dict(error=type(exc).__name__)
                LOG.warning('Reconciliation deferred (%s)', type(exc).__name__)

    def start(self):
        seconds = float(os.getenv('FINORA_RECONCILE_SECONDS','0'))
        if not isfinite(seconds) or seconds < 0:
            raise ValueError('Invalid reconciliation interval')
        return run_every('reconciliation',seconds,self.tick,first=0,join=30) if seconds else None


def start(api):
    path = os.getenv('FINORA_RECONCILE_CONFIG')
    if not path or os.getenv('FINORA_VNPT') != '1':
        return []
    config = json.loads(Path(path).read_text(encoding='utf8'))
    jobs = [Cycle(api,config['shops'])]
    for mid, settings in config.get('channels',{}).items():
        if mid not in config['shops']:
            raise ValueError('Unconfigured shop')
        args = settings['url'], mid, os.environ[settings['token_env']]
        since = instant(settings['start'])
        channels = [Marketplace(*args, os.environ[settings['secret_env']], start=since),
                    Bank(*args,start=since)]
        jobs.append(Sync(api,settings['actor'],channels))
    return [stop for job in jobs if (stop := job.start())]
