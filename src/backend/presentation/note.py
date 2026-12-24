"""Ghi chú ngắn trong khung đơn: LLM diễn đạt lại tri thức đã có; câu mẫu khi không dùng được."""
import hashlib
import json
from datetime import datetime, timezone

from backend.agents.cache import AgentCache
from backend.agents.llm import ai_mode
from backend.agents.prompts import load_prompt
from backend.agents.runner import run_agent
from backend.governance.output_guard import review_output
from backend.governance.validation import check_narrative, grounded_facts, text_facts
from backend.knowledge import api as knowledge
from backend.knowledge.retrieval import list_items

from .journey import CHANNEL_VI
from .plain import cause_name, knowledge_view

_SCHEMA = {'type': 'object', 'properties': {'note': {'type': 'string', 'minLength': 1, 'maxLength': 280}},
           'required': ['note'], 'additionalProperties': False}
_ORDER = {'notes': 0, 'history': 1, 'terms': 2, 'process': 3, 'playbook': 4}


def case_note(store, ctx, release, case, llm):
    mid, causes = release.merchant_id, ctx.policy.root_causes
    # Ghi chú của người được lưu theo giờ thật, sau ngày chốt dữ liệu.
    now = max(ctx.as_of, datetime.now(timezone.utc))
    subject = knowledge.case_subject(ctx, release, case['case_key'])
    degraded = []
    query = {**subject, 'topic': 'partner_process'} if subject else {}
    rows = [knowledge_view(item, causes) for item in list_items(store, mid, now, subject=query, degraded=degraded)]
    items = [item for item in rows if item['usable_as_context']]
    items.sort(key=lambda item: _ORDER.get(item['group'], 9))

    def card(item):
        fields = item['subject']
        parts = [cause_name(fields['code'], causes) if fields.get('code') else None, item['about_vi'],
                 CHANNEL_VI.get(fields.get('channel'), fields.get('channel')), fields.get('store_id')]
        if fields.get('case_key'):
            parts = [f"Chỉ hồ sơ {fields['case_key']}"]
        scope = ' · '.join(dict.fromkeys(value for value in parts if value))
        return dict(item_id=item['item_id'], version=item['version'], statement_vi=item['statement_vi'],
                    subject=fields, about_vi=scope, confirmed_by=item.get('confirmed_by'),
                    valid_to=item.get('valid_to'), source_refs=item.get('source_refs', []))

    base = dict(pending=[card(item) for item in rows if item['status'] == 'pending'],
                confirmed=[card(item) for item in items if item['tier'] == 'verified'],
                review=[card(item) for item in rows if item['status'] == 'active' and item['needs_review']],
                degraded=degraded)
    # Show the convention alongside its controls. Only sourced observations and policy enter the summary.
    facts = [item['statement_vi'] for item in items if item['tier'] != 'verified'][:4]
    if not facts:
        return dict(base, note='', source='none')
    fallback = ' '.join(facts[:2])
    context = dict(problem=case['title'], facts=facts)
    result = run_agent(load_prompt('note'), merchant_id=mid, context=context, schema=_SCHEMA,
                       fallback=lambda _: dict(note=fallback), llm=llm, cache=AgentCache(store),
                       case_version=hashlib.sha256(json.dumps(context, ensure_ascii=False, sort_keys=True).encode()).hexdigest(), mode=ai_mode(), timeout=30)
    text = result.payload['note']
    if result.source == 'ai':
        numbers, dates = grounded_facts(facts)
        extra_numbers, extra_dates = text_facts(*facts)
        if check_narrative(text, numbers | extra_numbers, dates | extra_dates,
                           in_transit=case['money_state'] == 'in_transit', settled=False):
            return dict(base, note=fallback, source='fallback')
        receipt = review_output('knowledge', facts={'narrative': context}, output={'note': text})
        base['decision_review'] = receipt
        if receipt and receipt['blocking']:
            return dict(base, note=fallback, source='fallback')
    return dict(base, note=text, source=result.source)
