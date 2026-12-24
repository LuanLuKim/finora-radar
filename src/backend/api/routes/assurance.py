"""Finora Radar endpoints. Registered only when FINORA_VNPT=1."""
from __future__ import annotations

import os
from datetime import date
from hashlib import sha256

from backend.api.pipeline import run_pipeline
from backend.governance.authz import require
from backend.orchestrator import assurance, mei
from backend.policy_catalog.reference_rule import exact_candidate, validate, validate_candidate
from backend.policy_intake.notice_draft import REQUIRED, parse_notice
from backend.policy_intake.vnpt_smartreader import ReaderError, read_notice, scan_image

from . import HttpError, Route

CONFIRMED = {'partner_id', 'rail', 'prefix', 'effective_from', 'effective_to'}


def routes(api) -> list[Route]:
    if os.environ.get('FINORA_VNPT') != '1':
        return []
    store, later = api.workflow.store, {}

    def secured(handler, permission='investigate', slow=False):
        def handle(match, query, body, principal):
            if not principal:
                raise PermissionError('principal required')
            require(principal, match[0], permission)
            if permission == 'propose' and not principal.explicit:
                raise PermissionError('explicit author required')
            try:
                ctx, release = api.binding(match[0])
                state = assurance.prepare(ctx, release, api.dataset)
                return handler(state, *match[1:], query=query, body=body, principal=principal)
            except KeyError as exc:
                raise HttpError(404, 'not found') from exc
            except ValueError as exc:
                raise HttpError(400, 'invalid input') from exc
        handle.model_work = slow
        return handle

    def overview(state, *, query, body, principal):
        return assurance.overview(store, state)

    def notice(state, *, query, body, principal):
        # Check the merchant's own list before reading anything.
        assurance.recorded_notice(state, body.get('sample_id'))
        body, typed = dict(body), body.get('typed_copy', False)
        body.pop('typed_copy', None)
        if type(typed) is not bool:
            raise ValueError('typed_copy must be true or false')
        try:
            # The typed copy is a person's choice after a failed read, never an automatic switch.
            reading = read_notice(body['sample_id'], 'fixture' if typed else None)
        except ReaderError as exc:
            raise HttpError(503, exc.code, public=dict(error='notice_unavailable', reason=exc.code,
                            message=('Ảnh quá mờ để đọc tin cậy.' if exc.code == 'SCAN_TOO_POOR' else 'Chưa đọc được thông báo.')
                                                         + ' Có thể chuyển thủ công sang bản nhập sẵn.')) from exc
        parsed = parse_notice('\n'.join(page['text'] for page in reading['pages']), reading['source_ref'])
        require(principal, state['ctx'].merchant_id, 'propose')
        # The picture goes to the screen only. The saved draft keeps the text and its source.
        return dict(assurance.save_draft(store, state, principal, body, reading, parsed), scan_png=scan_image(body['sample_id']))

    def preview(state, *, query, body, principal):
        saved, confirmed = assurance.draft(store, state['ctx'].merchant_id, body.get('draft_id')), body.get('confirmed')
        if not isinstance(confirmed, dict) or set(confirmed) - CONFIRMED or any(not confirmed.get(k) for k in REQUIRED):
            raise ValueError('confirm every required field')
        approved = validate(dict(confirmed, kind='strip_prefix_once', recorded_at=saved['recorded_at'],
                                 source_ref=saved['parsed']['source_ref'], excerpt=saved['parsed']['excerpt'],
                                 version=saved['draft_id']))
        candidate = validate_candidate(body['candidate']) if body.get('candidate') is not None else exact_candidate(approved)
        return assurance.preview(store, state, principal, body, saved, approved, candidate)

    def plan(state, incident_id, *, query, body, principal):
        seen = [e for value in query.get('seen', []) for e in value.split(',') if e]
        return assurance.plan(state, incident_id, seen, use_model=query.get('model') == ['1'])

    def create(state, *, query, body, principal):
        return assurance.create_case(store, state, principal, body)

    def later_view(state):
        """Evaluate the second observation once per package. It is never published."""
        expected = state['overlay']['meta'].get('followup_digest')
        folder = api.dataset.parent / 'followup/package'
        if not expected or not (folder / assurance.MANIFEST).is_file():
            return None
        mid = state['ctx'].merchant_id
        if (mid, expected) not in later:
            if sha256((folder / assurance.MANIFEST).read_bytes()).hexdigest() != expected:
                return None
            later[mid, expected] = next(iter(run_pipeline(folder, state['ctx'].as_of, {mid}).results), None)
        return later[mid, expected]

    def case(state, case_id, *, query, body, principal):
        return assurance.case(store, state, case_id, later_view(state))

    def run(state, run_id, *, query, body, principal):
        return assurance.run(store, state['ctx'].merchant_id, run_id, state['release'])

    def evidence(state, *, query, body, principal):
        return assurance.evidence(state)

    def incident_evidence(state, incident_id, *, query, body, principal):
        return assurance.incident_evidence(state, incident_id)

    def withdraw(state, *, query, body, principal):
        return assurance.withdraw(state, query.get('row', [''])[0])

    def scenario(state, *, query, body, principal):
        given = {k: query.get(k, [''])[0].strip() for k in ('partner', 'rail', 'from', 'bps', 'days')}
        number = lambda k: int(given[k]) if given[k] else None
        return assurance.scenario(state, given['partner'], given['rail'], date.fromisoformat(given['from']),
                                  percent_bps=number('bps'), due_days=number('days'))

    def complaints(state, *, query, body, principal):
        return mei.overview(store, state)

    def complaint(state, case_id, *, query, body, principal):
        replay = query.get('replay', [''])[0]
        return mei.case_file(store, state, case_id, int(replay) if replay else None)

    def complaint_model(state, case_id, *, query, body, principal):
        return mei.ask_model(store, state, case_id)

    def complaint_run(state, case_id, *, query, body, principal):
        return mei.investigate(store, state, principal, case_id, body)

    def complaint_note(state, case_id, *, query, body, principal):
        return mei.feedback(store, state, principal, case_id, body)

    def lesson(state, lesson_id, action, *, query, body, principal):
        return mei.lesson_step(store, state, principal, lesson_id, action, body)

    base = r'/api/merchants/([^/]+)/assurance'
    return [('GET', base + '/overview', secured(overview)), ('POST', base + '/read-notice', secured(notice, 'propose', True)),
            ('POST', base + '/preview', secured(preview, 'propose', True)), ('POST', base + '/cases', secured(create, 'propose')),
            ('GET', base + '/cases/([^/]+)', secured(case)), ('GET', base + '/runs/([^/]+)', secured(run)),
            ('GET', base + '/incidents/([^/]+)/plan', secured(plan, slow=True)),
            ('GET', base + '/incidents/([^/]+)/evidence', secured(incident_evidence)), ('GET', base + '/evidence', secured(evidence)),
            ('GET', base + '/evidence/withdraw', secured(withdraw)), ('GET', base + '/scenario', secured(scenario)),
            ('GET', base + '/mei', secured(complaints)), ('GET', base + '/mei/cases/([^/]+)', secured(complaint)),
            ('GET', base + '/mei/cases/([^/]+)/model', secured(complaint_model, slow=True)),
            ('POST', base + '/mei/cases/([^/]+)/run', secured(complaint_run, 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/feedback', secured(complaint_note, 'propose')),
            ('POST', base + '/mei/lessons/([^/]+)/(shadow|activate|suspend)', secured(lesson, 'propose'))]
