import pytest
from tests_vnpt import ROOT, rule

from backend.policy_catalog.reference_rule import validate_candidate
from backend.policy_intake.notice_draft import parse_notice
from backend.policy_intake.vnpt_smartreader import ReaderError, read_notice

TEXT = (ROOT / 'datasets/vnpt/notice.txt').read_text(encoding='utf-8')
SAMPLE = 'notice-qr-prefix'


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv('FINORA_VNPT_OCR_URL', 'https://reader.invalid')
    monkeypatch.setenv('FINORA_VNPT_OCR_KEY', 'secret-key')


def reason(**kw):
    with pytest.raises(ReaderError) as error:
        read_notice(SAMPLE, 'live', **kw)
    assert 'secret' not in str(error.value) and 'reader.invalid' not in str(error.value)
    return error.value.code


def test_every_field_comes_with_its_sentence():
    out = parse_notice(TEXT, 'notice')
    assert out['fields'] == dict(partner_id='P01', rail='VIETQR', prefix='QR-', effective_from='2026-10-01', effective_to=None)
    assert out['ready'] and out['needs_confirmation'] and all(s in TEXT for s in out['excerpts'].values())
    assert out['exclusions'] == ['Không áp dụng cho giao dịch thẻ']


def test_letter_case_of_the_wording_does_not_matter():
    out = parse_notice(TEXT.replace('Đối tác', 'ĐỐI TÁC').replace('kênh VietQR', 'KÊNH VIETQR'), 'n')
    assert out['fields']['partner_id'] == 'P01' and out['fields']['rail'] == 'VIETQR'


@pytest.mark.parametrize('old, new, field, why', [
    ('có thêm tiền tố "QR-" ở đầu', 'có thay đổi', 'prefix', 'MISSING'),
    ('Từ ngày 01/10/2026', 'Từ ngày 31/02/2026', 'effective_from', 'INVALID'),
    ('Đối tác: P01', 'Đối tác: P01\nĐối tác: P02', 'partner_id', 'CONFLICT'),
])
def test_doubtful_fields_wait_for_a_person(old, new, field, why):
    out = parse_notice(TEXT.replace(old, new), 'n')
    assert out['fields'][field] is None and dict(field=field, reason=why) in out['doubts'] and not out['ready']


def test_fixture_is_labelled_and_other_files_are_refused():
    assert read_notice(SAMPLE, 'fixture')['mode'] == 'fixture'
    with pytest.raises(KeyError):
        read_notice('../../.env', 'fixture')


def test_live_reports_missing_key_and_missing_contract(monkeypatch, live):
    assert reason() == 'API_CONTRACT_NOT_AVAILABLE'
    monkeypatch.delenv('FINORA_VNPT_OCR_KEY')
    assert reason() == 'NOT_CONFIGURED'


def test_live_answer_and_failures_at_the_http_edge(live):
    def fail(error):
        def send(**kw):
            raise error
        return send
    seen = {}
    out = read_notice(SAMPLE, 'live', transport=lambda **kw: seen.update(kw) or {'pages': [{'text': TEXT, 'confidence': .9, 'x': 1}]})
    assert out['mode'] == 'live' and out['pages'] == [dict(page=1, text=TEXT, confidence=.9)] and seen['data'].startswith(b'\x89PNG')
    assert reason(transport=fail(TimeoutError())) == 'TIMEOUT'
    assert reason(transport=fail(RuntimeError('secret-key at reader.invalid'))) == 'PROVIDER_FAILED'
    assert reason(transport=lambda **kw: {'pages': []}) == 'MALFORMED_ANSWER'


def test_local_reader_reads_the_scan_and_reports_a_missing_model(monkeypatch, tmp_path):
    out = read_notice(SAMPLE, 'local', transport=lambda **kw: {'pages': [{'text': TEXT, 'confidence': .95}]})
    assert (out['mode'], out['provider'], out['source_ref']) == ('local', 'Tesseract', 'datasets/vnpt/notice.png')
    monkeypatch.setenv('FINORA_OCR_TESSDATA', str(tmp_path))
    with pytest.raises(ReaderError) as error:
        read_notice(SAMPLE, 'local')
    assert error.value.code == 'OCR_NOT_INSTALLED'


def test_tesseract_finds_every_field_on_the_real_scan():
    pytest.importorskip('tesserocr')
    try:
        out = read_notice(SAMPLE, 'local')
    except ReaderError as error:
        pytest.skip(error.code)
    assert parse_notice(out['pages'][0]['text'], 'scan')['fields'] == parse_notice(TEXT, 'typed')['fields']
    assert out['pages'][0]['confidence'] > .8


def test_rule_scope_includes_both_end_dates_and_unknown_dates_stay_unknown():
    from datetime import date
    r = rule(effective_to='2026-10-31')
    assert [r.applies_to('P01', 'VIETQR', date(2026, 10, d)) for d in (1, 31)] == [True, True]
    assert r.applies_to('P01', 'VIETQR', date(2026, 9, 30)) is False and r.applies_to('P01', 'VIETQR', None) is None
    assert r.normalize('QR-QR-1', 'P01', 'VIETQR', date(2026, 10, 3)) == 'QR-1'
    assert r.normalize('qr-1', 'P01', 'VIETQR', date(2026, 10, 3)) == 'qr-1'


@pytest.mark.parametrize('fields', [dict(prefix=''), dict(prefix='QR-', strips=9), dict(prefix='QR-', regex='.*'),
                                    dict(prefix='QR-', effective_from='2026-10-02', effective_to='2026-10-01')])
def test_bad_candidates_are_refused(fields):
    with pytest.raises(ValueError):
        validate_candidate(fields)


def test_a_blank_scan_is_refused(monkeypatch, tmp_path):
    pytest.importorskip('tesserocr')
    from io import BytesIO
    from PIL import Image
    from backend.policy_intake.vnpt_smartreader import tesseract
    page = BytesIO()
    Image.new('L', (600, 300), 255).save(page, 'PNG')
    try:
        tesseract(data=page.getvalue(), timeout=5)
    except ReaderError as error:
        if error.code == 'OCR_NOT_INSTALLED':
            pytest.skip(error.code)
        assert error.code == 'SCAN_TOO_POOR'
    else:
        raise AssertionError('a blank page must not be read')
