"""Versioned owner attestations. A selection alone never means a trial started."""
from datetime import date, datetime, timezone

from backend.financial_intelligence.trial_metrics import WINDOWS, cohorts, compare
from backend.governance.authz import require
from backend.channel_review.monitor import publish_observation
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock

KIND = 'StrategyTrial'


def _view(entry):
    return dict(entry['payload'], version=entry['version'])


def _metrics(release, facts, groups, scope, start, days):
    earliest = min((date.fromisoformat(row['ordered_at'][:10]) for row in facts.values()
                    if row['ordered_at']), default=None)
    return compare(groups.get(scope, {}).values(), start, days, earliest, date.fromisoformat(release.as_of[:10]))


def weekly_hours_delta(item):
    metrics, logs = item['metrics'], item.get('time_logs', {})
    if not metrics['complete'] or any(side not in logs or metrics[side]['orders'] < metrics['min_sample']
                                     for side in ('before', 'after')):
        return None
    return (logs['after']['minutes'] - logs['before']['minutes']) * 7 / item['days'] / 60


def monitor_release(store, release, load_facts):
    """Consume only a committed source with a pinned selection and active owner-confirmed rollout."""
    mid = release.merchant_id
    events = [e for e in store.outbox(mid, 'NewMonitoringData')
              if e['attributes'].get('release_id') == release.release_id and
              e['attributes'].get('snapshot_digest') == release.input_versions['snapshot_digest']]
    if not events:
        return {}
    observations = {e['payload']['channel']: e['payload']
                    for e in store.list('Z7b', 'MonitoringComparison', mid)
                    if e['payload']['release_id'] == release.release_id}
    facts = groups = None
    for event in events:
        for channel, version in event['attributes']['trial_versions'].items():
            if channel in observations:
                continue
            entry = store.get_entry('Z7c', KIND, mid, channel, version)
            if not entry:
                continue
            trial = _view(entry)
            selection = store.get('Z7c', 'selection', mid, channel, trial['selection_version'])
            if (trial['action'] not in ('start', 'continue') or trial['channel'] != channel or not selection
                    or selection['release_id'] != trial['initial_release_id']
                    or selection['decision'] != trial['decision'] or release.as_of[:10] < trial['start']):
                continue
            if facts is None:
                facts = load_facts()
                if len(facts) != len(release.orders):
                    raise VersionConflict('incomplete monitoring source')
                groups = cohorts(release, facts)
            scope = (channel, trial['method'])
            metrics = _metrics(release, facts, groups, scope, date.fromisoformat(trial['start']), trial['days'])
            observations[channel] = publish_observation(store, release, event, trial, metrics)
    return observations


def tracking(store, release, facts):
    mid = release.merchant_id
    groups = cohorts(release, facts)
    choices = {e['key']: e for e in store.list('Z7c', 'selection', mid)
               if e['payload']['release_id'] == release.release_id}
    observed = []
    observations = monitor_release(store, release, lambda: facts)
    for entry in store.list('Z7c', KIND, mid):
        item = _view(entry)
        scope = (item['channel'], item['method'])
        if item['action'] in ('start', 'continue'):
            item['metrics'] = _metrics(release, facts, groups, scope, date.fromisoformat(item['start']), item['days'])
            item['measured_on'] = release.as_of[:10]
            update = observations.get(item['channel'])
            if update and update['trial_version'] == item['version'] and update['metrics'] == item['metrics']:
                item['monitoring'] = dict(source_refs=update['source_refs'], measured_on=update['measured_on'],
                                          release_id=update['release_id'])
        item['weekly_hours_delta'] = weekly_hours_delta(item)
        item['history'] = []
        for record in reversed(store.history('Z7c', KIND, mid, item['channel'])):
            payload = record['payload']
            change = {k: payload[k] for k in ('actor_name', 'at', 'action', 'method', 'start', 'decision')}
            if payload.get('logged'):
                change.update(action='time', logged=payload['logged'])
            item['history'].append(change)
        observed.append(item)
    options = [dict(channel=channel, method=method, orders=len(rows),
                    decision=choices[channel]['payload']['decision'] if channel in choices else None,
                    selection_version=choices[channel]['version'] if channel in choices else None)
               for (channel, method), rows in sorted(groups.items())]
    return dict(merchant_id=mid, release_id=release.release_id, as_of=release.as_of[:10],
                options=options, trials=observed)


def period(body, release, groups):
    if not all(isinstance(body.get(k), str) for k in ('channel', 'method', 'start')):
        raise ValueError('invalid scope')
    scope = body['channel'], body['method']
    start = date.fromisoformat(body['start'])
    if (scope not in groups or type(body.get('days')) is not int or body['days'] not in WINDOWS or
            start.isoformat() != body['start'] or body['start'] > release.as_of[:10]):
        raise ValueError('unsupported trial bounds')
    return scope, start


def preview(release, facts, body):
    groups = cohorts(release, facts)
    scope, start = period(body, release, groups)
    return _metrics(release, facts, groups, scope, start, body['days'])


def record(store, principal, release, facts, body):
    mid = release.merchant_id
    require(principal, mid, 'select_strategy')
    if not principal.explicit:
        raise PermissionError('explicit owner required')
    action, channel = body.get('action'), body.get('channel')
    required = {'release_id', 'version', 'action', 'channel', 'confirmed'}
    if action == 'start':
        required |= {'method', 'start', 'days', 'selection_version'}
    if (set(body) != required or not isinstance(channel, str) or body['confirmed'] is not True or
            type(body['version']) is not int or action not in ('start', 'pause', 'continue', 'stop')):
        raise ValueError('invalid command')
    with merchant_lock(mid):
        store.require_active_release(mid, release.release_id)
        current = store.get_entry('Z7c', KIND, mid, channel)
        if (body['release_id'] != release.release_id or body['version'] != (current['version'] if current else 0)):
            raise VersionConflict('stale trial')
        previous = current['payload'] if current else {}
        running = previous.get('action') in ('start', 'continue')
        guard = None
        if action == 'start':
            selection = store.get_entry('Z7c', 'selection', mid, channel)
            if (running or not selection or selection['payload']['release_id'] != release.release_id or
                    type(body['selection_version']) is not int or body['selection_version'] != selection['version']):
                raise VersionConflict('stale selection or active trial')
            guard = dict(zone='Z7c', kind='selection', key=channel, version=selection['version'])
            values = dict(channel=channel, method=body['method'], start=body['start'], days=body['days'],
                          decision=selection['payload']['decision'], selection_version=selection['version'],
                          started_by=principal.name, initial_release_id=release.release_id)
            values['metrics'] = preview(release, facts, values)
        elif running:
            values = dict(previous)
            values['metrics'] = _metrics(release, facts, cohorts(release, facts), (channel, values['method']),
                                         date.fromisoformat(values['start']), values['days'])
        else:
            raise VersionConflict('an explicit new start date is required after an interruption')
        values.pop('logged', None)
        values.update(merchant_id=mid, action=action, actor=principal.account_id, actor_name=principal.name,
                      at=datetime.now(timezone.utc).isoformat(), measured_on=release.as_of[:10],
                      release_id=release.release_id)
        store.put('Z7c', KIND, mid, channel, values, 'orchestrator', body['version'], active_guard=guard)
        return tracking(store, release, facts)


def record_time(store, principal, release, facts, body):
    """Log only explicitly measured time for a completed period, never estimate effort from money."""
    mid = release.merchant_id
    require(principal, mid, 'select_strategy')
    if not principal.explicit:
        raise PermissionError('explicit owner required')
    minutes, channel = body.get('minutes'), body.get('channel')
    if (set(body) != {'release_id', 'version', 'channel', 'confirmed', 'minutes'} or
            not isinstance(channel, str) or body['confirmed'] is not True or type(body['version']) is not int or
            not isinstance(minutes, dict) or not minutes or set(minutes) - {'before', 'after'}):
        raise ValueError('invalid time record')
    with merchant_lock(mid):
        store.require_active_release(mid, release.release_id)
        entry = store.get_entry('Z7c', KIND, mid, channel)
        if not entry or entry['version'] != body['version'] or release.release_id != body['release_id']:
            raise VersionConflict('stale trial')
        item = dict(entry['payload'])
        if item['action'] in ('start', 'continue'):
            item['measured_on'] = release.as_of[:10]
        logs = dict(item.get('time_logs', {}))
        at = datetime.now(timezone.utc).isoformat()
        for side, value in minutes.items():
            window = item['metrics'][side]
            if (type(value) is not int or not 0 <= value <= 24 * 60 * item['days'] or
                    window['end'] > item['measured_on']):
                raise ValueError('require elapsed period and valid minutes')
            logs[side] = dict(minutes=value, source='owner_declared', actor=principal.account_id,
                              actor_name=principal.name, at=at, release_id=release.release_id,
                              start=window['start'], end=window['end'])
        item.update(time_logs=logs, logged=minutes, actor=principal.account_id, actor_name=principal.name, at=at)
        store.put('Z7c', KIND, mid, channel, item, 'orchestrator', body['version'])
        return tracking(store, release, facts)
