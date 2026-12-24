"""Store-level contract intake. Expensive work must not run under the global index lock."""
from __future__ import annotations

from contextlib import nullcontext
from base64 import b64decode
import re
from threading import BoundedSemaphore

from backend.governance import policy_sources as ledger
from backend.governance.authz import require
from backend.policy_intake import cloudflare_ocr, document_review, library, external, originals, transcription, vision
from backend.policy_catalog.pdf_reader import preview
from backend.shared_state.errors import VersionConflict
from backend.shared_state.locking import merchant_lock
from . import HttpError
from ..account import DEMO_PROFILES

_SLOTS = BoundedSemaphore(2)


def routes(api):
    store = api.workflow.store

    def owners(mid):
        result = []
        for account in DEMO_PROFILES:
            try:
                if api.principal(account).roles.get(mid)=='owner':
                    result.append(account)
            except (PermissionError,KeyError):
                continue
        return result

    def current(principal, mid, permission):
        latest = api.principal(principal.account_id)
        if not latest.explicit or latest.account_id != principal.account_id:
            raise PermissionError('explicit session required')
        require(latest, mid, permission)
        return latest

    def describe(row):
        row['original_available'] = originals.available(row['merchant_id'], row)
        return row

    def original(mid, source_id, principal):
        current(principal, mid, 'investigate')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', source_id):
            raise HttpError(404, 'not_found')
        with merchant_lock(mid):
            row = store.get('Z9', ledger.KIND, mid, source_id)
            if not row or row['id'] != source_id:
                raise HttpError(404, 'not_found')
            try:
                return originals.download(mid, row)
            except FileNotFoundError as exc:
                raise HttpError(404, 'not_found') from exc
            except originals.IntegrityError as exc:
                raise HttpError(409, 'original_mismatch', public={'error': 'original_mismatch'}) from exc
            except OSError as exc:
                raise HttpError(503, 'original_unavailable') from exc

    def endpoint(action):
        def run(match, query, body, principal):
            mid = match[0]
            if not principal or not principal.explicit:
                raise PermissionError('explicit session required')
            require(principal, mid, 'investigate')
            if query:
                raise HttpError(400, 'unexpected query')
            ctx, release = api.binding(mid)
            if ctx.merchant_id != mid or release.merchant_id != mid or not release.may_activate:
                raise VersionConflict('inactive release')
            if action == 'list':
                result = library.catalogue(store, ctx, release, current(principal, mid, 'investigate'))
                result['vision_available'] = vision.available()
                result['cloudflare_ocr'] = cloudflare_ocr.available()
                approvers=owners(mid)
                result['can_submit_own_upload']=any(a!=principal.account_id for a in approvers)
                result['without_reviewer']=[]
                for source in result['sources']:
                    describe(source)
                    if not any(a not in source.get('authors',[source['added_by']]) for a in approvers):
                        result['without_reviewer'].append(source['id'])
                return result
            if action in ('transcript','version'):
                row = store.get('Z9', ledger.KIND, mid, match[1])
                if not row or row['id'] != match[1] or not originals.available(mid, row):
                    raise HttpError(404, 'not_found')
                try:
                    if action=='version':
                        if not re.fullmatch('[1-9][0-9]{0,8}',match[2]):
                            raise HttpError(400,'invalid_version')
                        old=store.get('Z9',ledger.KIND,mid,match[1],int(match[2]))
                        if not old or old['sha256']!=row['sha256'] or old['id']!=row['id']:
                            raise HttpError(404,'not_found')
                        result=transcription.read(mid,old)
                    else:
                        result=transcription.read(mid,row)
                        result['history']=document_review.history(store,mid,row)
                        if not ledger.view(row,principal,release.release_id)['independent_reviewer']:
                            result['draft']=document_review.restore(store,mid,row)
                except (OSError, originals.IntegrityError, ValueError) as exc:
                    raise HttpError(409, 'transcription_unavailable') from exc
                current(principal, mid, 'investigate')
                return result
            if action == 'original':
                return original(mid, match[1], principal)
            if action in ('page','compare'):
                pdf = original(mid, match[1], principal)
                if action=='compare' and 'region' in body:
                    current(principal,mid,'propose')
                    if not cloudflare_ocr.available():
                        raise HttpError(503, 'ocr_unavailable')
                    if (set(body) != {'region','version','release_id','sha256'}
                            or type(body['version']) is not int or not isinstance(body['region'],str)
                            or not re.fullmatch(r'[1-9]\d?\.[1-9]\d{0,2}', body['region'])):
                        raise HttpError(400,'invalid region')
                    def checked_row():
                        current(principal, mid, 'propose')
                        source = store.get('Z9', ledger.KIND, mid, match[1])
                        if (not source or source['superseded'] or pdf['sha256']!=body['sha256']
                                or release.release_id!=body['release_id']
                                or any(source[k]!=body[k] for k in ('release_id','version','sha256'))):
                            raise VersionConflict('changed original')
                        store.require_active_release(mid, release.release_id)
                        return source
                    source = checked_row()
                    number,index = map(int,body['region'].split('.'))
                    pages = transcription.read(mid,source,compare=False)['pages']
                    if number>len(pages) or pages[number-1]['method']!='ocr':
                        raise HttpError(400,'expected scan')
                    regions = pages[number-1]['regions']
                    if index>len(regions) or not regions[index-1]['box']:
                        raise HttpError(400,'invalid region')
                    image = preview(b64decode(pdf['content']),number)
                    checked_row()
                    result = cloudflare_ocr.compare_region(image,regions[index-1])
                    checked_row()
                    return dict(region=body['region'],sha256=pdf['sha256'],second_read=result)
                try:
                    if action == 'compare':
                        current(principal, mid, 'propose')
                        row = store.get('Z9', ledger.KIND, mid, match[1])
                        if (not row or row['sha256'] != pdf['sha256'] or row['version'] != body.get('version')
                                or row['release_id'] != release.release_id or row['release_id'] != body.get('release_id')):
                            raise VersionConflict('stale original')
                        clause = next((c for c in row['clauses'] if c['id'] == body.get('clause_id')), None)
                        if not clause:
                            raise HttpError(404, 'not_found')
                        number = clause['page']
                    else:
                        number = int(match[2])
                    image = preview(b64decode(pdf['content']), number)
                except ValueError as exc:
                    raise HttpError(400, 'invalid page') from exc
                second_read = vision.compare(image, clause) if action == 'compare' else None
                current(principal, mid, 'investigate')
                return dict(page=number, image=image, sha256=pdf['sha256'], second_read=second_read)
            if body.get('release_id') != release.release_id:
                raise VersionConflict('release changed')
            try:
                if action == 'review':
                    proof=None
                    if body.get('decision') in ('approve','approve_document'):
                        row = store.get('Z9', ledger.KIND, mid, match[1])
                        if row and row['format'] == 'pdf' and not originals.available(mid, row):
                            raise VersionConflict('missing original')
                        if row and row.get('transcript'):
                            try:
                                originals.read_text(mid,row,row['transcript'])
                            except (OSError, originals.IntegrityError) as exc:
                                raise VersionConflict('missing transcript') from exc
                            if body.get('decision')=='approve_document':
                                latest=current(principal,mid,'approve_2')
                                if not ledger.view(row,latest,release.release_id)['independent_reviewer']:
                                    raise PermissionError('owner required')
                                if body.get('version')!=row['version'] or row.get('transcription_status') in ('returned','reviewed'):
                                    raise VersionConflict('stale review')
                                if document_review.draft(store,mid,row):
                                    raise VersionConflict('pending draft')
                                try:
                                    proof=document_review.verify(transcription.read(mid,row)['pages'],body.get('checked'))
                                except (OSError, originals.IntegrityError) as exc:
                                    raise VersionConflict('missing text') from exc
                    updated = ledger.review(store, mid, api.principal(principal.account_id), match[1], body,proof=proof)
                    return dict(source=describe(ledger.view(updated, principal, release.release_id)))
                require(principal, mid, 'propose')
                if action in ('correct','draft'):
                    with merchant_lock(mid):
                        latest = current(principal, mid, 'propose')
                        try:
                            if action=='draft':
                                return document_review.save_draft(store,ctx,latest,match[1],body)
                            updated = transcription.correct(store, ctx, latest, match[1], body)
                        except PermissionError:
                            raise
                        except (OSError, originals.IntegrityError) as exc:
                            raise VersionConflict('unavailable original') from exc
                        return dict(source=describe(ledger.view(updated, latest, release.release_id)))
                if not _SLOTS.acquire(blocking=False):
                    raise HttpError(503, 'reader_busy')
                try:
                    row, observed, duplicate = library.prepare(store, ctx, release, principal, body)
                finally:
                    _SLOTS.release()
                # The author could have been reassigned while the scanner was busy.
                with getattr(api, '_lock', nullcontext()), merchant_lock(mid):
                    latest = current(principal, mid, 'propose')
                    if api.binding(mid)[1].release_id != release.release_id:
                        raise VersionConflict('release changed')
                    if row['source_kind'] == 'private_contract' and row['format'] == 'pdf':
                        store.require_active_release(mid, release.release_id)
                        if ledger.state(ledger.records(store, mid), row['contract_id']) != observed:
                            raise VersionConflict('source changed')
                        # A repeat upload may restore an original absent from a legacy record.
                        if not duplicate or not originals.available(mid, row):
                            try:
                                originals.save(mid, row, body)
                                if pages := row.pop('_pages', None):
                                    row['machine_text'] = originals.save_text(mid, row, pages)
                            except (OSError, originals.IntegrityError) as exc:
                                raise HttpError(503, 'original_unavailable') from exc
                    if not duplicate:
                        ledger.publish(store, mid, latest, row, observed)
                    return dict(source=describe(ledger.view(row, latest, release.release_id)), duplicate=duplicate)
            except library.NoContent as exc:
                raise HttpError(400, 'unreadable', public={'error': str(exc)}) from exc
            except external.SourceUnavailable as exc:
                raise HttpError(502, 'source_unavailable') from exc
            except KeyError as exc:
                raise HttpError(404, 'not_found') from exc
            except ValueError as exc:
                raise HttpError(400, 'invalid input') from exc
        run.model_work = action in ('read','page','compare','transcript')
        return run

    base = r'/api/merchants/([^/]+)/policy/sources'
    return [('GET', base, endpoint('list')), ('POST', base, endpoint('read')),
            ('GET', base + r'/([^/]+)/original', endpoint('original')),
            ('GET', base + r'/([^/]+)/transcript', endpoint('transcript')),
            ('GET', base + r'/([^/]+)/versions/([^/]+)', endpoint('version')),
            ('POST', base + r'/([^/]+)/draft', endpoint('draft')),
            ('GET', base + r'/([^/]+)/pages/([^/]+)', endpoint('page')),
            ('POST', base + r'/([^/]+)/compare', endpoint('compare')),
            ('POST', base + r'/([^/]+)/corrections', endpoint('correct')),
            ('POST', base + r'/([^/]+)/review', endpoint('review'))]
