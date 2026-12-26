"""Opt-in simulated ingestion. No business close, approval or investigation schedule."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from math import isfinite
import os
from threading import BoundedSemaphore, Lock

from backend.data_integration.channels import Batch
from backend.data_integration.profiles import BTC_PROFILE
from backend.data_integration.channels.state import load
from backend.data_integration.merchant_files import VIETNAM
from backend.governance.authz import require
from backend.shared_state.errors import VersionConflict, DatabaseUnavailable
from backend.shared_state.locking import merchant_lock

from .background import run_every
from .channel_import import prepare
from .receipts import _project
from .routes import HttpError
from .source_import import publish_files


def noop(point):
    pass


class Sync:
    def __init__(self,api,actor,channels,*,clock=None):
        self.clock = clock or (lambda: datetime.now(VIETNAM))
        self.api, self.actor = api, actor
        self.channels = {(c.merchant_id,c.channel_id):c for c in channels}
        if len(self.channels)!=len(channels) or not all(c.simulated for c in channels):
            raise ValueError('Expected unique simulated channels')
        self.locks = {key:Lock() for key in self.channels}
        self.capacity = BoundedSemaphore(4)

    def state(self,mid):
        return load(self.api.db,mid)[1]

    def decide(self,mid,uid,actor,accept,note,now):
        require(self.api.principal(actor),mid,'investigate')
        if not actor or not note.strip() or type(accept) is not bool:
            raise ValueError('Named decision and reason required')
        entry = next((q for q in self.state(mid)['pending'] if q['id']==uid),None)
        if not entry:
            raise VersionConflict('Decision is stale')
        if entry['reason'] in ('future','parent'):
            raise ValueError('Await source')
        decision = dict(id=uid,actor=actor,accept=accept,note=note,at=now.isoformat())
        return self.run(self.channels[mid,entry['channel']],now,decision=decision)

    def run(self,channel,now,*,end=None,decision=None,checkpoint=noop):
        mid, name = channel.merchant_id,channel.channel_id
        if self.channels[mid,name] is not channel or now.tzinfo is None:
            raise ValueError('Invalid scope or clock')
        require(self.api.principal(self.actor),mid,'import')
        with self.locks[mid,name],self.capacity:
            group = [c for (m,_),c in self.channels.items() if m==mid]
            required = {c.channel_id:list(c.sources) for c in group}
            local = now.astimezone(VIETNAM)
            target = local.date()-timedelta(days=1+max(c.late_days for c in group))
            if end:
                target = min(target,end)
            seen = self.state(mid)
            cursor = seen.get('cursors',{}).get(name,{})
            # Keep the high-water mark inside D. Never collapse tomorrow's update into today's snapshot.
            target = max(target,self.api.binding(mid)[0].as_of_date)
            stop = min(local,datetime.combine(target,time(23,59,59),VIETNAM))
            if decision:
                batch = Batch({s:[] for s in channel.sources},cursor,None,{})
            else:
                through = date.fromisoformat(seen.get('through',{}).get(name,str(BTC_PROFILE.source_cutoff)))
                resume = datetime.combine(through+timedelta(days=1),time.min,VIETNAM)
                fetch_cursor = dict(cursor,until=min(cursor['until'],int(resume.timestamp()))) if cursor else {}
                batch = channel.fetch(fetch_cursor,stop,observed_at=local)
                if channel.start > resume:
                    batch = replace(batch,complete_through=None,next_cursor=cursor)
            checkpoint('fetched')
            for attempt in range(3):
                try:
                    version,state = load(self.api.db,mid)
                    if state.get('cursors',{}).get(name,{})!=cursor:
                        raise VersionConflict('Another worker already moved this cursor')
                    if decision and not any(q['id']==decision['id'] for q in state['pending']):
                        raise VersionConflict('Decision is stale')
                    ctx,rel = self.api.binding(mid)
                    with self.api._lock,merchant_lock(mid):
                        if not _project(self.api,mid,ctx,rel):
                            marker = self.api.db.get_artifact(mid,'Z6','ReceiptProjection',rel.release_id)
                            if marker and marker['payload']['pending']:
                                raise VersionConflict('Projection pending')
                    cutoff = max(ctx.as_of,stop)
                    plan = prepare(ctx.snapshot,state,name,batch,cutoff,required,decision=decision)
                    plan.version, plan.fetched_at = version, local.isoformat()
                    plan.state.update(required=required,last=dict(channel=name,at=plan.fetched_at,
                                      simulated=channel.simulated,raw=batch.tables,versions=batch.versions))
                    request = dict(files=plan.files,cutoff=str(cutoff.date()),release_id=rel.release_id)
                    result = publish_files(self.api,mid,self.api.principal(self.actor),request,True,
                                           channel=plan,checkpoint=checkpoint)
                    if result['errors']:
                        raise ValueError(result['errors'])
                    return dict(result, counts=dict(plan.counts), pending=len(plan.state['pending']))
                except (VersionConflict,HttpError) as exc:
                    if attempt==2 or isinstance(exc,HttpError) and exc.status!=409:
                        raise
                    self.api.sync()

    def tick(self,stop=None):
        now = self.clock()
        results = {}
        for key,channel in self.channels.items():
            if stop and stop.is_set():
                break
            try:
                results[key] = self.run(channel,now)
            except (OSError, ValueError, PermissionError, VersionConflict, DatabaseUnavailable, HttpError) as exc:
                results[key] = dict(error=type(exc).__name__)
        self.last = results
        return results

    def start(self):
        seconds = float(os.getenv('FINORA_CHANNEL_SECONDS','0'))
        if not isfinite(seconds) or seconds<0:
            raise ValueError('Invalid sync interval')
        return run_every('channel-import',seconds,self.tick) if seconds else None
