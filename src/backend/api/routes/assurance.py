"""Finora Radar endpoints. Registered only when FINORA_VNPT=1."""
from __future__ import annotations

import binascii
import os
import time
from base64 import b64decode
from datetime import date
from hashlib import sha256

from backend.api.pipeline import run_pipeline
from backend.governance.authz import require
from backend.investigation import complaint_words
from backend.orchestrator import assurance, discrepancies, mei, mei_cases, mei_rules
from backend.shared_state.errors import VersionConflict
from backend.policy_catalog.reference_rule import KIND, exact_candidate, validate, validate_candidate
from backend.policy_intake.notice_draft import REQUIRED, parse_notice
from backend.policy_intake.receipt_draft import FIELDS, parse_receipt
from backend.policy_intake.vnpt_smartreader import ReaderError, mode, read_image, read_notice, scan_image

from . import HttpError, Route

CONFIRMED = {'partner_id', 'rail', 'prefix', 'effective_from', 'effective_to'}


def routes(api) -> list[Route]:
    if os.environ.get('FINORA_VNPT') != '1':
        return []
    store, later = api.workflow.store, {}

    def secured(handler, permission='investigate', slow=False, *, ledger=False):
        def handle(match, query, body, principal):
            if not principal:
                raise PermissionError('principal required')
            require(principal, match[0], permission)
            if permission == 'propose' and not principal.explicit:
                raise PermissionError('explicit author required')
            try:
                ctx, release = api.binding(match[0])
                if (handler is overview and getattr(api, 'cycle', None) and match[0] in api.cycle.shops
                        and not (api.dataset.parent/'context/meta.json').exists()):
                    return dict(merchant_id=match[0],release_id=release.release_id,work_only=True,runs=[])
                state = dict(ctx=ctx, release=release) if ledger else assurance.prepare(ctx, release, api.dataset)
                if ledger and getattr(api, 'cycle', None):
                    state['erp_links'] = api.cycle.links.get(match[0], {})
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

    def complaint_rule(state, *, query, body, principal):
        fields = dict(partner_id=body.get('partner_id'), rail=body.get('channel'), prefix=body.get('prefix'), effective_from=body.get('effective_from'))
        approved = validate(dict(fields, kind=KIND, recorded_at=mei_cases.now(), source_ref=body.get('reference'),
                                                excerpt='Đối tác xác nhận cách ghi mã giao dịch', version='1'))
        wider = {'exact': {}, 'any_partner': dict(partner_id=None), 'any_time': dict(effective_from=None)}
        if body.get('scope') not in wider:
            raise ValueError('Chọn phạm vi áp dụng.')
        return mei.rule_new(store, state, principal, body, approved, validate_candidate({**fields, **wider[body['scope']]}))

    def complaint_rule_step(state, rule_id, action, *, query, body, principal):
        return mei_rules.step(store, state, principal, rule_id, action, body)

    def complaint_group(state, *, query, body, principal):
        return mei.group_request(store, state, *(query.get(k, [''])[0] for k in ('partner', 'period', 'source')))

    def complaint_policy(state, case_id, *, query, body, principal):
        return mei.policy_search(store, state, case_id, query.get('q', [''])[0])

    def complaint_model(state, case_id, *, query, body, principal):
        return mei.ask_model(store, state, case_id)

    def complaint_run(state, case_id, *, query, body, principal):
        return mei.investigate(store, state, principal, case_id, body)

    def complaint_batch(state, *, query, body, principal):
        return mei.batch(store, state, principal, body)

    def complaint_note(state, case_id, *, query, body, principal):
        return mei.feedback(store, state, principal, case_id, body)

    def said(handler):
        """These inputs are typed or attached by a person, so the reason is worth showing."""
        def handle(state, *args, query, body, principal):
            try:
                return handler(state, *args, query=query, body=body, principal=principal)
            except ValueError as exc:
                raise HttpError(400, 'invalid input', public=dict(error='invalid_input', message=str(exc))) from exc
        return handle

    def complaint_new(state, *, query, body, principal):
        return mei_cases.create(store, state, principal, body)

    def complaint_source(state, case_id, *, query, body, principal):
        return mei_cases.attach_source(store, state, principal, case_id, body)

    def complaint_letter(state, case_id, *, query, body, principal):
        return mei_cases.attach_letter(store, state, principal, case_id, body)

    def complaint_receipt(state, case_id, *, query, body, principal):
        mei_cases.case_of(store, state['ctx'].merchant_id, case_id)
        chosen, started = [k for k in ('data', 'sample', 'typed') if body.get(k)], time.monotonic()
        if len(chosen) != 1:
            raise ValueError('Chọn một ảnh, ảnh mẫu hoặc nhập tay.')
        if chosen == ['typed']:
            data, answer = b'', dict(mode='typed', provider='người dùng', pages=[dict(text='', confidence=None)])
        else:
            scan = mei_cases.FOLDER / f'bien-nhan-{case_id}.png'
            if chosen == ['sample'] and (case_id not in mei_cases.all_cases(store, state['ctx'].merchant_id) or not scan.is_file()):
                raise KeyError('no sample')
            try:
                data = scan.read_bytes() if chosen == ['sample'] else b64decode(body['data'], validate=True)
                if mode() != 'fixture':
                    answer = read_image(data, mode())
                elif chosen == ['sample']:
                    answer = dict(mode='fixture', provider='bản nhập sẵn', pages=[dict(text=scan.with_suffix('.txt').read_text(encoding='utf-8'), confidence=None)])
                else:
                    raise ReaderError('NOT_CONFIGURED')
            except (binascii.Error, TypeError) as exc:
                raise ValueError('Ảnh không hợp lệ.') from exc
            except ReaderError as exc:
                raise HttpError(503, exc.code, public=dict(error='receipt_unavailable', reason=exc.code,
                                message=('Ảnh quá mờ để đọc tin cậy.' if exc.code == 'SCAN_TOO_POOR' else 'Chưa đọc được ảnh.') + ' Có thể nhập tay.')) from exc
        text = '\n'.join(p['text'] for p in answer['pages'])
        reading = dict(mode=answer['mode'], provider=answer['provider'], text=text, confidence=answer['pages'][0]['confidence'],
                       digest=sha256(data).hexdigest(), read_ms=round((time.monotonic() - started) * 1000))
        return mei_cases.attach_receipt(store, state, principal, case_id, body, reading, parse_receipt(text) if text else dict.fromkeys(FIELDS))

    def complaint_receipt_ok(state, case_id, receipt_id, *, query, body, principal):
        return mei_cases.confirm_receipt(store, state, principal, case_id, receipt_id, body)

    def complaint_words_new(state, case_id, *, query, body, principal):
        mei_cases.case_of(store, state['ctx'].merchant_id, case_id)
        return mei_cases.attach_words(store, state, principal, case_id, body, complaint_words.read(mei_cases.words(body)))

    def complaint_words_ok(state, case_id, statement_id, *, query, body, principal):
        return mei_cases.confirm_words(store, state, principal, case_id, statement_id, body)

    def complaint_handoff(state, case_id, *, query, body, principal):
        return mei.handoff(store, state, principal, case_id, body)

    def complaint_verify(state, case_id, *, query, body, principal):
        return mei.verify(store, state, principal, case_id, body)

    def complaint_dossier(state, case_id, *, query, body, principal):
        return mei.dossier(store, state, case_id)

    def lesson(state, lesson_id, action, *, query, body, principal):
        return mei.lesson_step(store, state, principal, lesson_id, action, body)

    def discrepancy_read(state, *args, query, body, principal):
        if args:
            return discrepancies.case_file(store, state, *args, principal=principal)
        cycle = getattr(api, 'cycle', None)
        return dict(discrepancies.overview(store, state, principal),
                    can_run=bool(cycle and state['ctx'].merchant_id in cycle.shops))

    def discrepancy_dossier(state, case_id, *, query, body, principal):
        return discrepancies.dossier(store, state, case_id, principal)

    def questions(state, case_id, *, query, body, principal):
        from backend.orchestrator import discrepancy_text
        if body.keys() != {'read'} or body['read'] is not True:
            raise ValueError('Yêu cầu đọc lời nhắn không hợp lệ.')
        return discrepancy_text.read_new(store,state,case_id,principal=principal)

    def discrepancy_write(operation, permission='propose'):
        def handle(state, *args, query, body, principal):
            try:
                if operation is discrepancies.assign:
                    state['people'] = {k: api.principal(body.get(k)) for k in ('recipient', 'reviewer')
                                       if isinstance(body.get(k), str)}
                return operation(store, state, principal, *args, body)
            except discrepancies.IndependentReviewerRequired as exc:
                raise HttpError(400, "invalid input", public=dict(error="independent_reviewer_required",
                                                                  message=str(exc))) from exc
            except VersionConflict as exc:
                raise HttpError(409, 'stale version', public=dict(error='stale_version', message=str(exc))) from exc
        return secured(said(handle), permission, ledger=True)

    base = r'/api/merchants/([^/]+)/assurance'
    dx = base + '/discrepancies'
    return [('GET', dx, secured(said(discrepancy_read), ledger=True)), ('GET', dx + '/([^/]+)', secured(said(discrepancy_read), ledger=True)),
            ('GET', dx + '/([^/]+)/dossier', secured(said(discrepancy_dossier), ledger=True)),
            ('POST', dx, discrepancy_write(discrepancies.receive)),
            ('POST', dx + '/([^/]+)/questions', secured(said(questions),'propose',True,ledger=True)),
            ('POST', dx + '/([^/]+)/assign', discrepancy_write(discrepancies.assign)),
            ('POST', dx + '/([^/]+)/fee-evidence', discrepancy_write(discrepancies.add_fee_evidence)),
            ('POST', dx + '/([^/]+)/documents', discrepancy_write(discrepancies.add_document)),
            ('POST', dx + '/([^/]+)/events', discrepancy_write(discrepancies.add_events)),
            ('POST', dx + '/([^/]+)/resolve', discrepancy_write(discrepancies.resolve, 'approve_1')),
            ('POST', dx + '/([^/]+)/decision', discrepancy_write(discrepancies.decide, 'approve_1')),
            ('GET', base + '/overview', secured(overview)), ('POST', base + '/read-notice', secured(notice, 'propose', True)),
            ('POST', base + '/preview', secured(preview, 'propose', True)), ('POST', base + '/cases', secured(create, 'propose')),
            ('GET', base + '/cases/([^/]+)', secured(case)), ('GET', base + '/runs/([^/]+)', secured(run)),
            ('GET', base + '/incidents/([^/]+)/plan', secured(plan, slow=True)),
            ('GET', base + '/incidents/([^/]+)/evidence', secured(incident_evidence)), ('GET', base + '/evidence', secured(evidence)),
            ('GET', base + '/evidence/withdraw', secured(withdraw)), ('GET', base + '/scenario', secured(scenario)),
            ('GET', base + '/mei', secured(complaints)), ('GET', base + '/mei/cases/([^/]+)', secured(complaint)),
            ('GET', base + '/mei/cases/([^/]+)/policy', secured(said(complaint_policy))),
            ('GET', base + '/mei/cases/([^/]+)/model', secured(complaint_model, slow=True)),
            ('POST', base + '/mei/cases/([^/]+)/run', secured(complaint_run, 'propose', True)),
            ('POST', base + '/mei/cases/([^/]+)/feedback', secured(complaint_note, 'propose')),
            ('POST', base + '/mei/cases', secured(said(complaint_new), 'propose')), ('POST', base + '/mei/batch', secured(said(complaint_batch), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/sources', secured(said(complaint_source), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/letters', secured(said(complaint_letter), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/receipts', secured(said(complaint_receipt), 'propose', True)),
            ('POST', base + '/mei/cases/([^/]+)/receipts/([^/]+)/confirm', secured(said(complaint_receipt_ok), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/statements', secured(said(complaint_words_new), 'propose', True)),
            ('POST', base + '/mei/cases/([^/]+)/statements/([^/]+)/confirm', secured(said(complaint_words_ok), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/handoff', secured(said(complaint_handoff), 'propose')),
            ('POST', base + '/mei/cases/([^/]+)/verify', secured(said(complaint_verify), 'propose')),
            ('GET', base + '/mei/cases/([^/]+)/dossier', secured(complaint_dossier)),
            ('POST', base + '/mei/rules', secured(said(complaint_rule), 'propose')),
            ('POST', base + '/mei/rules/([^/]+)/(activate|suspend)', secured(said(complaint_rule_step), 'propose')),
            ('GET', base + '/mei/groups/request', secured(complaint_group)),
            ('POST', base + '/mei/lessons/([^/]+)/(shadow|activate|suspend)', secured(lesson, 'propose'))]
