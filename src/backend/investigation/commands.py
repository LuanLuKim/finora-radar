"""Text that orders the system about is not a sign of which order was paid. A separate reading looks for it before a match is proposed."""
from __future__ import annotations

from dataclasses import replace

from backend.agents.prompts import load_prompt
from backend.agents.runner import run_agent

from .case_file import TEXT_FIELD

SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['ra_lenh'], 'properties': {'ra_lenh': {'type': 'boolean'}}}


def without_commands(report, tools, llm):
    """Drop a proposed match when the wording of its own credit gives orders, or could not be checked."""
    kept, dropped = [], []
    for group in report.trace['proposed_links']:
        texts = {ref: tools.allowed_records.get(ref, {}).get(TEXT_FIELD) for ref in sorted({x['source'] for x in group['links']})}
        bad = False
        for text in filter(None, texts.values()):
            answer = run_agent(load_prompt('command-check'), merchant_id=tools.scope.case.merchant_id, context=dict(doan_chu=text), schema=SCHEMA,
                               fallback=lambda reason: {}, llm=llm, mode='live', timeout=20.0, known_pii=tools.sensitive)
            bad = bad or answer.source != 'ai' or answer.payload['ra_lenh']
        if bad:
            dropped += [dict(x, reason='wording_gives_orders') for x in group['links']]
        else:
            kept.append(group)
    if not dropped:
        return report
    trace = {**report.trace, 'proposed_links': kept, 'commands_refused': dropped}
    return replace(report, trace=trace, ai_assessment=report.ai_assessment if kept else 'insufficient',
                   explanation=report.explanation if kept else {k: 'Nội dung chuyển khoản có câu yêu cầu hệ thống làm theo nên không được dùng để ghép tiền. Cần kế toán kiểm tra.' for k in report.explanation})
