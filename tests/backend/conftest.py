"""Root conftest for backend tests.

Keep ``src/`` free of generated files: no bytecode cache is written for the
backend package while tests run (pytest imports this file before any test
module imports ``backend``).
"""
import os
import sys
import pytest

sys.dont_write_bytecode = True
os.environ['FINORA_ALLOW_PRINCIPAL_HEADER'] = '1'


@pytest.fixture
def scripted_guard(monkeypatch):
    """Script the second model in the same tests that script the first."""
    from backend.governance import output_guard
    monkeypatch.setattr(output_guard, '_score', lambda data, questions: dict.fromkeys(questions, 0.01))
    monkeypatch.setattr(output_guard, 'ai_mode', lambda: 'live')
    monkeypatch.setenv('FINORA_DECISION2_MODE', 'enforce')


@pytest.fixture
def agree_window():
    """Sign an amendment that dates the claim window of one deduction, so its claim may be drafted (R13.3)."""
    from backend.governance import agreements
    from backend.governance.identity import Principal
    from backend.policy_engine.service import resolve_policy

    def agree(store, ctx, release, key, code, days=120):
        mid = release.merchant_id
        answer = resolve_policy(ctx, release, key)
        contract = answer['contracts'][0]
        row = agreements.submit(store, mid, Principal('terms', 'Kế toán', {mid: 'accountant'}), answer, dict(
            path_code=code, release_id=release.release_id, contract_id=contract['contract_id'],
            document='Phụ lục khiếu nại', reference='Điều 7', excerpt=f'Khiếu nại trong {days} ngày từ ngày lập bảng kê.',
            effective_from=contract['transaction_date'], deadline_event='settlement_date', deadline_days=days,
            day_type='calendar'))
        agreements.decide(store, mid, Principal('signer', 'Chủ cửa hàng', {mid: 'owner'}), row['agreement_id'], 1, 'approve')
    return agree


@pytest.fixture
def confirm_finding():
    """Record the accountant's R13 confirmation the way the disposition route does."""
    from backend.contracts.cases import case_refs
    from backend.investigation.human import finding_basis, record_disposition
    from backend.resolution.api import apply_disposition

    def confirm(store, ctx, release, key, principal):
        case = next(ref for ref in case_refs(release) if ref.case_key == key)
        with store.transaction(release.merchant_id):
            record_disposition(store, principal, key, 'confirmed', None, '', False, case=case,
                               basis=finding_basis(ctx, release, case))
            apply_disposition(store, release, key)
    return confirm
