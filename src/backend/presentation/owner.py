"""Aggregate C02 observations and pending owner decisions without order detail."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from backend.agents.pii import mask_pii, pii_values
from backend.channel_review.owner import display_fields, issue_plans, owner_context
from backend.channel_review.vpbank import fee_reference, public_terms
from backend.contracts import ResolutionProposal
from backend.knowledge.preferences import preferences
from backend.knowledge.bank_credits import credit_report
from backend.financial_intelligence.owner_metrics import channel_summary, dashboard_amounts, recovery_amounts
from backend.governance import agreements
from backend.policy_engine.service import resolve_policy
from backend.governance.approval import list_approvals
from backend.governance.decision_review import for_display
from backend.governance.evidence import confirmation
from backend.governance.refund import refund_for_display, refundable_transactions
from backend.knowledge.api import list_alerts
from backend.orchestrator.review_work import KIND as REVIEW_KIND, review_board
from backend.orchestrator.suggestions import suggestions
from backend.resolution import api as resolution
from backend.resolution import daily_work

from .accountant import alert_view, case_row, payment_roles, proposal_history
from .journey import OrderBook
from .owner_position import cash_position, previous_period
from .owner_work import work_log
from .plain import FIELD_VI, cause_name, humanize, partner_name

LABELS = {'POS': 'Tại quầy', 'WEB': 'Website', 'SHOPEE': 'Shopee', 'TIKTOK': 'TikTok Shop'}


def _label_channels(rows):
    return [dict(row, label=LABELS.get(row['channel'], row['channel'])) for row in rows]


def channels(release, ctx=None):
    model = channel_summary(release, ctx)
    return dict(model, channels=_label_channels(model['channels']), release_id=release.release_id)

def pending(store, ctx, release, principal, *, queue=None):
    mid = release.merchant_id
    if queue is None:
        queue = resolution.queue(store, mid)
    for row in queue:
        if row['status'] != 'awaiting_approval' or row['release_id'] != release.release_id:
            continue
        key = row['case_ref']['case_key']
        data = store.get('Z5', 'proposal', mid, key, row['proposal_version'])
        if not data or data['approval_requirement']['approvers_required'] != 2:
            continue
        records = list_approvals(store, mid, principal, key, data['version'])
        if len(records) == 1 and records[0].decision == 'approve' and records[0].actor != principal.account_id:
            review = for_display(data, store=store, merchant_id=mid)
            current = dict(row, confirmation=confirmation(store, mid, data), policy_stale=agreements.STALE in (review or {}).get('reasons', []))
            if data['action_kind'] == 'refund':
                current['refund_verification'] = refund_for_display(mid, data, release, records[0].refund_verification)
            narrative = data.get('trace', {}).get('narrative', {})
            current.update(board=data.get('board'), board_status=data.get('trace', {}).get('board.v1'),
                           narrative={k: narrative[k] for k in ('rationale_vi', 'draft_message_vi') if k in narrative},
                           revised_by=data.get('revised_by'), workflow_owner=data.get('workflow_owner'))
            yield current, ResolutionProposal.from_dict({**data, 'decision_review': review}), records[0]

def bound_stores(api, directory):
    return [(entry, *api.binding(entry['id'])) for entry in directory]


def _amendment_inbox(bindings, principal, store):
    """Dry-run pending terms with the same date arithmetic as the accountant's case."""
    for entry, ctx, release in bindings:
        if principal.roles.get(entry['id']) != 'owner':
            continue
        rows = agreements.records(store, entry['id'])
        for reference in agreements.references(store, entry['id']):
            yield dict(reference, store_name=entry['name'])
        for item in rows:
            view = dict(agreements.view(item, principal, release_id=release.release_id),
                        store_name=entry['name'], preview=None)
            if item['status'] == 'pending' and not view['stale_scope']:
                simulated = dict(item, status='approved', approved_at=item['proposed_at'])
                try:
                    answer = resolve_policy(ctx, release, item['case_key'], amendments=[*rows, simulated])
                except (KeyError, ValueError):
                    answer = None
                path = next((p for p in (answer or {}).get('resolution_paths', ())
                             if item['agreement_id'] in p.get('agreement_ids', ())), None)
                if path:
                    view['preview'] = dict(as_of=answer['as_of'], **{k: path.get(k) for k in
                        ('deadline', 'deadline_status', 'deadline_state', 'agreement_status', 'next_step', 'missing')})
            yield view


def inbox(api, directory, principal):
    store = api.workflow.store
    items = []
    labels = {'sales_orders': 'Đơn hàng', 'payments': 'Giao dịch thanh toán', 'refunds': 'Hoàn tiền',
              'cod_shipments': 'Vận đơn thu hộ', 'settlements': 'Đợt quyết toán', 'settlement_lines': 'Dòng bảng kê',
              'bank_statement': 'Sao kê ngân hàng', 'ar_subledger': 'Bút toán'}

    def store_items(binding):
        entry, ctx, release = binding
        result = []
        book = None
        findings = {item.finding_key: item for item in release.findings if item.merchant_id == entry['id']}
        for row, proposal, first in pending(store, ctx, release, principal):
            book = book or OrderBook(ctx, release)
            case = case_row(ctx, release, row, findings, book)
            try:
                signer = api.principal(first.actor)
                first_valid = signer.roles.get(entry['id']) == first.role
                first_name = signer.name
            except PermissionError:
                first_valid, first_name = False, first.actor
            returned = None
            if proposal.version > 1:
                history = proposal_history(store, entry['id'], proposal.case_key, active_version=proposal.version)
                prior = next(((h, d) for h in history for d in h['decisions'] if d['decision'] == 'reject'), None)
                if prior:
                    old, decision = prior
                    private = set().union(*(pii_values(r.fields) for r in book.orders.values()))
                    returned = mask_pii(dict(decision, version=old['version'], amount_vnd=old['amount_vnd'],
                                              evidence_changed=old['release_id'] != release.release_id),
                                        known_values=private, authored='scan')
            # Only source identifiers from this case's released findings, never raw buyer records.
            refs = defaultdict(set)
            selected = [findings[key] for key in row['case_ref']['finding_keys'] if key in findings]
            for finding in selected:
                for ref in finding.evidence:
                    collection, _, identifier = ref.partition(':')
                    if collection in labels and identifier:
                        refs[collection].add(identifier)
            # Do not equate a customer's gross refund with an inferred or unknown net receipt.
            excess = [-item.exposure_vnd for item in selected
                      if item.code == 'DUPLICATE_CAPTURE' and item.verification_status == 'record_backed'
                      and not item.assumptions and (item.exposure_vnd or 0) < 0]
            result.append(dict(merchant_id=entry['id'], store_name=entry['name'], case_key=proposal.case_key,
                              proposal_id=proposal.proposal_id, proposal_version=proposal.version,
                              decision_review=proposal.decision_review, policy_stale=row['policy_stale'],
                              board=row.get('board'), board_status=row.get('board_status'), owner_name=principal.name,
                              workflow_owner=row.get('workflow_owner'), partner_name=partner_name(case['partner']),
                              as_of=ctx.as_of.date().isoformat(), previous_return=returned,
                              narrative=row['narrative'], revised_by=row['revised_by'],
                              payment_roles=payment_roles(book, proposal.case_key) if proposal.action_kind == 'refund' else [],
                              amount_under_review_vnd=case['amount_at_stake_vnd'],
                              primary_code=case['primary_code'],
                              recheck_on=proposal.recheck_on, title=case['title'], amount_vnd=proposal.recoverable_vnd,
                              amount_basis=proposal.amount_basis,
                              priority_rank=proposal.priority_rank, customer_money=case['customer_money'],
                              excess_after_fees_vnd=excess[0] if len(excess) == 1 and proposal.action_kind == 'refund' else None,
                              counterparty=partner_name(proposal.responsible_party),
                              deadline=case['deadline'], deadline_review=bool(row.get('deadline_risk') and not case['deadline']),
                              evidence_refs=[dict(label=label, refs=sorted(refs[name]))
                                             for name, label in labels.items() if name in refs],
                              reason=proposal.approval_requirement['reason'], rationale=humanize(proposal.rationale, ctx.policy.root_causes),
                              next_action=proposal.action_kind, source=proposal.source,
                              solution=humanize((proposal.draft_package or {}).get('body'), ctx.policy.root_causes),
                              confirmation=row['confirmation'],
                              first=dict(actor=first.actor, name=first_name, at=first.at, valid=first_valid,
                                         refund_verification=row.get('refund_verification')),
                              evidence=[dict(kind='requirement', ref=proposal.case_key, label='Yêu cầu chứng từ',
                                             detail=FIELD_VI.get(check, check))
                                        for check in proposal.evidence_checklist]))
        return result
    bindings = bound_stores(api, directory)
    with ThreadPoolExecutor(max_workers=5) as pool:
        for result in pool.map(store_items, bindings):
            items.extend(result)
    items.sort(key=lambda item: (item['priority_rank'], item['deadline'] or '9999-12-31', -item['amount_vnd']))
    amendments = list(_amendment_inbox(bindings, principal, store))
    amendments.sort(key=lambda item: (item['status'] != 'pending', item['proposed_at']))
    return {'items': items, 'amendments': amendments}


def _discrepancies(bindings, start, cut):
    groups = {}
    for _, ctx, release in bindings:
        cohort = {
            order.key for order in ctx.snapshot.records('sales_orders')
            if (ordered_at := order.get('order_time')) and start <= ordered_at.date() <= cut
        }
        channels_by_order = {state.order_id: state.channel_code for state in release.orders}
        partners = {
            key: obligation.counterparty for obligation in release.obligations
            if obligation.kind == 'collect_from_partner' and obligation.counterparty
            for key in obligation.finding_keys
        }
        amounts = defaultdict(int)
        for finding in release.findings:
            if (finding.scope_type == 'order' and finding.scope_id in cohort and finding.is_exception
                    and finding.verification_status == 'record_backed' and finding.exposure_vnd):
                amounts[finding.scope_id, finding.code, partners.get(finding.finding_key)] += finding.exposure_vnd
        for (order_id, cause, partner), amount in amounts.items():
            if not amount:
                continue
            channel = channels_by_order.get(order_id) or 'unknown'
            direction = 'shortfall' if amount > 0 else 'excess'
            key = channel, cause, direction, partner
            if key not in groups:
                groups[key] = dict(channel=channel, label=LABELS.get(channel, 'Chưa rõ kênh' if channel == 'unknown' else channel),
                                   cause=cause, title=cause_name(cause, ctx.policy.root_causes),
                                   partner=partner_name(partner) if partner else None,
                                   direction=direction, order_count=0, amount_vnd=0)
            groups[key]['order_count'] += 1
            groups[key]['amount_vnd'] += abs(amount)
    return sorted(groups.values(), key=lambda row: (-row['amount_vnd'], -row['order_count'], row['channel'], row['cause']))


def _rejected_refund(store, principal, release, row, start, cutoff):
    """Evidence of a human refusal only. Never infer that money would have been lost."""
    mid, key = release.merchant_id, row['case_ref']['case_key']
    version = row.get('proposal_version')
    if (not principal or row['status'] != 'rejected' or not version or row.get('handoff_id')
            or row['release_id'] != release.release_id or row['case_ref']['release_id'] != release.release_id
            or row['order_ids'] != [key]):
        return None
    active = store.get_entry('Z5', 'proposal', mid, key)
    if not active or active['version'] != version:
        return None
    plan = active['payload']
    if (plan.get('action_kind') != 'refund' or plan.get('obligation_kind') != 'refund_customer'
            or plan.get('amount_basis') != 'gross' or plan.get('release_id') != release.release_id
            or plan.get('version') != version or plan.get('case_key') != key):
        return None
    order = next((o for o in release.orders if o.merchant_id == mid and o.order_id == key), None)
    balance = order.refund_balance if order else None
    if not refundable_transactions(balance):
        return None
    amount = balance['remaining_vnd']
    allocations = [{k: part[k] for k in ('payment_id', 'original_vnd', 'remaining_vnd')}
                   for part in balance['refund_allocations']]
    if (not amount or plan.get('refund_allocations') != allocations or
            not amount == plan.get('recoverable_vnd') == plan.get('refund_remaining_vnd') == order.customer_refund_gross_vnd):
        return None
    records = list_approvals(store, mid, principal, key, version)
    last = records[-1] if records else None
    if (not last or not last.actor or last.role not in ('accountant', 'owner') or last.decision != 'reject'
            or last.proposal_id != plan['proposal_id'] or last.proposal_version != version):
        return None
    try:
        at = datetime.fromisoformat(last.at)
    except (TypeError, ValueError):
        return None
    if not at.tzinfo or at > cutoff or at.astimezone(cutoff.tzinfo).date() < start:
        return None
    details = dict(proposal_id=last.proposal_id, proposal_version=version, decision='reject',
                   step=last.step, role=last.role)
    if any(log['action'] == 'approval_recorded' and log['actor'] == last.actor and
           all(log['detail'].get(field) == value for field, value in details.items())
           and log['detail'].get('release_id', plan['release_id']) == plan['release_id']
           for log in store.audit_trail(mid, key)):
        return amount
    return None


def dashboard(api, directory, selected, period, principal, accountants=()):
    bindings = bound_stores(api, selected)
    cut = max((ctx.as_of_date for _, ctx, _ in bindings), default=api.as_of.date())
    start = cut - timedelta(days=int(period[:-1]) - 1)
    lagging = [dict(merchant_id=entry['id'], name=entry['name'], through=ctx.as_of_date.isoformat())
               for entry, ctx, _ in bindings if ctx.as_of_date < cut]
    model = dashboard_amounts(bindings, start, cut)
    issues, outcomes, queues, watched = [], [], {}, []
    closed = {}
    rejected = {}
    reviews = {}
    store = api.workflow.store
    for entry, ctx, release in bindings:
        mid = entry['id']
        threshold = preferences(store, mid, principal).get('alert_vnd') if principal is not None else None
        if threshold:
            # Apply each shop's threshold before grouping across the directory.
            for cluster in _discrepancies([(entry, ctx, release)], start, cut):
                if cluster['amount_vnd'] >= threshold:
                    watched.append(dict(cluster, merchant_id=mid, store_name=entry['name'], threshold_vnd=threshold))
        assignments = {entry['key']: entry['payload'] for entry in store.list('Z6', daily_work.KIND, mid)}
        queues[mid], closed[mid] = [], []
        for row in resolution.queue(store, mid, include_closed=True):
            key = row['case_ref']['case_key']
            if row['status'] == 'resolved':
                closed[mid].append(row)
                # Only a currently closed case can contribute its latest verified result.
                # Replayed outbox events and later reopenings must not inflate receipts.
                outcome = row.get('outcome')
                if outcome and outcome.get('case_key') == key:
                    proposal = (store.get('Z5', 'proposal', mid, key, row['proposal_version'])
                                if row.get('proposal_version') else row.get('refund_origin'))
                    kind = (proposal or {}).get('obligation_kind')
                    outcomes.append(dict(merchant_id=mid, attributes=dict(outcome, obligation_kind=kind)))
                continue
            if assigned := assignments.get(key):
                row = dict(row, assignee=assigned['recipient_name'])
            if amount := _rejected_refund(store, principal, release, row, start, ctx.as_of):
                rejected[mid, key] = amount
            queues[mid].append(row)
        for _, proposal, _ in pending(store, ctx, release, principal, queue=queues[mid]):
            reviews[mid, proposal.case_key] = (proposal.proposal_id, proposal.version)
        for alert in list_alerts(store, mid, ctx.as_of):
            if alert.escalated_to_owner_by:
                issues.append(dict(merchant_id=mid, title=alert_view(alert, ctx.policy.root_causes)['title'],
                                   assignee=api.principal(alert.escalated_to_owner_by).name, amount_vnd=None))
    work = work_log(api, bindings, queues, closed, outcomes, reviews, accountants)
    return dict(model, work=work, period=period, as_of=cut.isoformat(), start=start.isoformat(), end=cut.isoformat(),
                directory=directory, issues=issues, approvals_count=len(reviews), lagging_stores=lagging,
                watched=sorted(watched, key=lambda row: -row['amount_vnd']),
                bank_credits=credit_report(store, bindings, start, cut),
                position=cash_position(bindings, queues, outcomes, reviews), previous=previous_period(bindings, start, cut),
                discrepancies=_discrepancies(bindings, start, cut),
                rejected_refunds=dict(cases=len(rejected), amount_vnd=sum(rejected.values()) if rejected else None),
                recovered=recovery_amounts(outcomes, start, cut), channels=_label_channels(model['channels']))

def history(store, mid):
    labels = {
        'HumanDispositionRecorded': 'Đã xác minh hồ sơ',
        'proposal_validated': 'Đã kiểm tra phương án xử lý',
        'approval_recorded': 'Đã ghi nhận quyết định duyệt',
        'progress_reported': 'Đã cập nhật tiến độ xử lý',
        'consent_granted': 'Đã cấp quyền sử dụng dữ liệu',
        'consent_revoked': 'Đã thu hồi quyền sử dụng dữ liệu',
        'bank_credit_classified': 'Đã cập nhật nguồn tiền vào tài khoản',
        'review_assigned': 'Đã phân công rà soát khuyến nghị cải tiến',
        'EscalateAlert': 'Kế toán đã báo vấn đề lên chủ doanh nghiệp',
    }
    events = [
        dict(title=labels[row['action']], actor=row['actor'], at=row['at'])
        for row in reversed(store.audit_trail(mid)) if row['action'] in labels
    ]
    return {'items': events[:20]}


FIELDS = {'allow_process_changes': 'Có thể thử thay đổi quy trình đối soát?',
          'allow_provider_change': 'Có thể cân nhắc đổi nhà cung cấp?',
          'allow_new_channel': 'Có thể thử thêm phương thức thu tiền?',
          'allow_drop': 'Có thể bỏ phương thức thu hiện tại?',
          'replacement_confirmed': 'Đã có phương thức thay thế phù hợp?'}


def _strategy_evidence(row):
    """The focus cohort's observations and its conditional estimates."""
    if row['status'] == 'blocked':
        return dict(stale=False, focus_segment=None, metrics={}, scenarios=[])
    observed = ('match_rate', 'open_shortfall_vnd', 'open_excess_vnd', 'partial_receipt_orders',
                'effective_fee_bps', 'settlement_calendar_days', 'sales_revenue_vnd', 'order_count', 'exception_rate')
    metrics = {key: value for key, value in row['metrics'].items() if key in observed}
    outcomes = ('annual_fee_savings_vnd', 'working_capital_released_vnd', 'annual_capital_cost_benefit_vnd')
    fields = (*outcomes, 'fee_delta_bps', 'days_faster', 'capital_rate', 'baseline_fee_bps', 'calendar_days_observed')
    scenarios = []
    for scenario in row['scenarios']:
        values = {key: value for key, value in scenario['metrics'].items() if key in fields}
        # A missing estimate is not a zero. A zero or negative estimate still informs a decision.
        if any(values.get(key, {}).get('value') is not None for key in outcomes):
            scenarios.append(dict(name=scenario['name'], status=scenario['status'],
                                  conditions=scenario['conditions'], metrics=values))
    ageing = [{key: s.get(key) for key in ('shortfall_ageing_vnd', 'excess_ageing_vnd')} for s in row['segments']]
    return dict(stale=False, focus_segment=row['focus_segment'], metrics=metrics, scenarios=scenarios, ageing=ageing)


def _bank_projection(alt):
    return dict(product=alt['product'], method=alt['method'], partner=alt['partner'], channel=alt['channel'],
                public_terms=public_terms(alt), fee_reference=fee_reference(alt),
                break_even=alt.get('break_even'),
                order_count=alt.get('order_count'), status=alt['status'], comparison=alt['comparison'],
                incumbent_fee_bps=alt['incumbent_fee_bps'], incumbent_settlement_days=alt['incumbent_settlement_days'],
                when_better=' '.join(alt['when_better']),
                sources=[f"{src['path']} ({src['observed_on']})" for src in alt['sources']])


def recommendations(store, release, rows, *, include_assignments=False):
    goals = {
        'continuity': 'Giữ ổn định cách khách trả tiền',
        'reconciliation': 'Giảm công đối soát',
        'lower_fees': 'Giảm phí thanh toán',
        'faster_receipts': 'Nhận tiền nhanh hơn',
        'broader_acceptance': 'Thêm cách trả tiền cho khách',
        'simplify': 'Đơn giản hóa cách thu tiền',
        None: 'Không đặt ưu tiên riêng',
    }
    mid = release.merchant_id
    selections = {row['key']: row['payload'] for row in store.list('Z7c', 'selection', mid)}
    context = owner_context(store, mid)
    board = review_board(rows, release, context, store.list('Z7c', REVIEW_KIND, mid) if include_assignments else ())
    items = []
    for row in rows:
        channel = row['channel']
        settings = context.get(channel, {})
        comparisons = [_bank_projection(alt) for alt in row['vpbank_comparisons']]
        focused = row['vpbank_alternative']
        trial = row['process_trial']
        selection = selections.get(channel, {})
        questions = [dict(field=field, label=label, answer=settings.get(field),
                          choices=[dict(value=True, label='Có'), dict(value=False, label='Không')])
                     for field, label in FIELDS.items()]
        questions.append(dict(field='goal', label='Mục tiêu quan trọng nhất', answer=settings.get('goal'),
                              choices=[dict(value=value, label=label) for value, label in goals.items()]))
        items.append(dict(channel=channel, **display_fields(row),
                          allow_process_suggestions=bool(settings.get('allow_process_changes', True) and not
                              {'process_change', 'keep'}.intersection(settings.get('rejected_decisions', ()))),
                          channel_summary=row['channel_summary'], issue_plans=issue_plans(row),
                          alternatives=row['alternatives'],
                          review_priorities=board.get(channel, {}).get('review_priorities', []),
                          plan_task=board.get(channel, {}).get('plan_task'),
                          process_trial={k: v for k, v in trial.items() if k != 'order_refs'} if trial else None,
                          vpbank_comparisons=comparisons, vpbank=_bank_projection(focused) if focused else None,
                          questions=questions, options=row['valid_actions'],
                          selected=selection.get('decision') if selection.get('decision') in row['valid_actions'] else None,
                          **_strategy_evidence(row)))
    return dict(release_id=release.release_id, items=items, as_of=release.as_of[:10],
                suggestions=suggestions(store, release, rows, sent_only=True) if include_assignments else [])
