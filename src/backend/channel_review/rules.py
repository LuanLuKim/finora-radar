"""R11: keep, change, add or drop one channel from checked figures and the owner's constraints."""
from .economics import alternatives

# Bump when a rule or a template changes. Saved reviews then refresh on the next read.
RULE_VERSION = 'channel-review.v2'
DECISIONS = ('keep', 'change_provider', 'add', 'drop', 'process_change')
GOALS = ('continuity', 'reconciliation', 'lower_fees', 'faster_receipts', 'broader_acceptance', 'simplify')
# On equal net benefit and equal outlay, prefer the change that is easiest to undo.
_TIE_ORDER = ('add', 'change_provider', 'drop')


def _segment_key(segment):
    metrics = segment['metrics']
    return (-metrics['sales_revenue_vnd']['value'], -metrics['order_count']['value'],
            segment['method'], segment['partner'])


def group_segments(segments):
    """Group by order channel, with the largest observed cohort first."""
    groups = {}
    for segment in segments:
        groups.setdefault(segment['channel'], []).append(segment)
    return {channel: sorted(rows, key=_segment_key) for channel, rows in sorted(groups.items())}


def process_segment(segments):
    """A recurring cause takes priority over a mixture of unrelated exceptions."""
    return min(segments, key=lambda row: (-row.get('signal', {}).get('events', 0),
                                          -row.get('signal', {}).get('affected', 0), *_segment_key(row)))


def candidates(segments, context, release_id=None, scenarios=None):
    """Options the owner allows, customers can use and the figures support."""
    if scenarios is None:
        scenarios = alternatives(segments, context, release_id)
    allowed = {row['decision'] for row in scenarios if row['eligible']}
    if process_segment(segments).get('signal') and context.get('allow_process_changes', True) and 'keep' in allowed:
        allowed.add('process_change')
    return [k for k in DECISIONS if k in allowed and k not in context.get('rejected_decisions', ())]


def decide(options, scenarios):
    """Highest net benefit wins. Without a priced gain, keep the channel and fix its recurring cause."""
    changes = [row for row in scenarios if row['decision'] in options and row['decision'] in _TIE_ORDER]
    if changes:
        return min(changes, key=lambda row: (-row['net_benefit_vnd'], row['cost_vnd'],
                                             _TIE_ORDER.index(row['decision'])))['decision']
    return next((k for k in ('process_change', 'keep') if k in options), None)


def weak_point(segments):
    """The one thing to fix now while keeping the channel. Customer money comes first."""
    def largest(amount):
        found = [(amount(row), row) for row in segments]
        return max(((n, row) for n, row in found if n), key=lambda item: item[0], default=(0, None))

    for kind, amount in (
            ('excess', lambda row: row['metrics']['open_excess_vnd']['value']),
            ('shortfall', lambda row: row['metrics']['open_shortfall_vnd']['value']),
            ('late', lambda row: row.get('timing', {}).get('first_late_orders')),
            ('recurring', lambda row: row.get('signal', {}).get('events')),
            ('exception', lambda row: row['metrics']['exception_rate']['numerator'])):
        value, row = largest(amount)
        if row:
            return kind, row, value
    # Nothing to fix, so the missing quote matters most where the shop pays the most.
    return 'none', max(segments, key=lambda row: (row.get('ordinary_payouts') or {}).get('fee_vnd') or 0), 0
