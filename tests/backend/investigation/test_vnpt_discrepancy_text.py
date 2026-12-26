"""Synthetic, committed discrepancy notes. No customer complaint is needed."""
import json
from base64 import b64encode
from importlib.util import find_spec
from types import SimpleNamespace

import pytest

from backend.orchestrator import discrepancies as dx
from backend.orchestrator.assurance import AUTHOR, ZONE
from backend.shared_state.zones import InMemoryZoneStore

AT = '2026-12-25T00:00:00+07:00'
CID = 'DX-synthetic'
NOTE = 'Đối tác báo chưa hoàn tiền cho đơn này.'


def state(mid='synthetic'):
    return dict(ctx=SimpleNamespace(merchant_id=mid), release=SimpleNamespace(merchant_id=mid, release_id='R'))


def add(store, text=NOTE, *, version=1, kind='NOTE', key='ref', mid='synthetic'):
    rows = dx._changes(store, mid, CID)
    row = dict(case_id=CID, actor='author', at=AT)
    if not rows:
        initial = dict(row, received_by='author', events=[], intake=dict(expected_amount=59, received_amount=17,
                       evidence_refs=[], as_of=AT, basis='net', order_ids=[], external_case_id='ERP'))
        dx._recompute([], initial, [])
        store.put(ZONE, dx.CHANGE, mid, CID + '/000', initial, AUTHOR, 0)
        rows = [initial]
    if kind == 'dispute':
        dx._append(rows, row, dict(events=[dict(kind='dispute', refers=key, note=text)]))
    else:
        dx._document(rows, row, dict(doc_type=kind, doc_key=key, revision=version, file_name='private.txt',
                                     issued_at=AT, data=b64encode(text.encode()).decode()))
    store.put(ZONE, dx.CHANGE, mid, f'{CID}/{len(rows):03}', row, AUTHOR, 0)


class Reader:
    model = 'test-gemma'

    def __init__(self, **overrides):
        self.overrides = overrides
        self.inputs = []

    def complete(self, agent, messages, tools, *, timeout):
        assert not tools and 0 < timeout <= 15
        request = json.loads(messages[-1]['content'])
        self.inputs.append(request)
        response = dict(document=request['document'], topic='refund', quote='chưa hoàn tiền')
        response.update(self.overrides)
        return dict(content=json.dumps(response), usage=dict(total_tokens=17))


@pytest.fixture
def text(monkeypatch):
    monkeypatch.setenv('FINORA_AI_MODE', 'live')
    assert find_spec('backend.orchestrator.discrepancy_text'), 'missing reader of committed notes'
    from backend.orchestrator import discrepancy_text
    return discrepancy_text


def test_mask_and_read_latest_only_without_complaint(text):
    store, reader = InMemoryZoneStore(), Reader()
    add(store, 'Không đọc phiên bản cũ.')
    add(store, NOTE + ' NameXYZ', version=2)
    before = dx.case_file(store, state(), CID)
    out = text.read_new(store, state(), CID, llm=reader, known_values=['NameXYZ'])
    assert out['calls'] == 1 and out['tokens'] == 17
    [reading] = out['readings']
    assert reading['doc_id'] == before['documents'][-1]['doc_id']
    assert reading['revision'] == 2 and reading['quote'] == 'chưa hoàn tiền'
    assert reading['question'].endswith('?') and 'hoàn' in reading['question']
    assert 'NameXYZ' not in str(reader.inputs) and 'private.txt' not in str(reader.inputs)
    assert CID not in str(reader.inputs) and 'phiên bản cũ' not in str(reader.inputs)
    assert dx.case_file(store, state(), CID) == before
    replay = text.read_new(store, state(), CID, llm=Reader(), known_values=['NameXYZ'])
    assert replay['calls'] == 0 and replay['cached'] == 1 and replay['readings'] == out['readings']


@pytest.mark.parametrize('bad', [dict(quote='đã hoàn đủ'), dict(document='other'), dict(quote=''),
                                 dict(topic='approve'), dict(amount=42), dict(decision='approved')])
def test_reject_unverifiable_or_privileged_reply(text, bad):
    store = InMemoryZoneStore()
    add(store, kind='CUSTOMER')
    out = text.read_new(store, state(), CID, llm=Reader(**bad))
    assert out['invalid'] == 1 and out['readings'] == []
    assert text.read_new(store, state(), CID, llm=Reader())['calls'] == 0


def test_off_pii_scope_and_bounded_calls(text, monkeypatch):
    store, reader = InMemoryZoneStore(), Reader()
    add(store, NOTE + ' user@example.test')
    assert text.read_new(store, state(), CID, llm=reader)['calls'] == 0
    add(store, NOTE, version=2)
    monkeypatch.setenv('FINORA_AI_MODE', 'off')
    assert text.read_new(store, state(), CID, llm=reader)['calls'] == 0
    monkeypatch.setenv('FINORA_AI_MODE', 'live')
    with pytest.raises(KeyError):
        text.read_new(store, state('other'), CID, llm=reader)
    add(store, kind='dispute', text='Sổ cũng báo chưa hoàn tiền.')
    assert text.read_new(store, state(), CID, llm=reader, call_cap=1)['calls'] == 1
    assert text.read_new(store, state(), CID, llm=reader, call_cap=1)['calls'] == 0
    add(store, NOTE, mid='other')
    assert text.read_new(store, state('other'), CID, llm=reader, call_cap=1)['calls'] == 1
    assert len(reader.inputs) == 2


def test_reserve_before_io_and_keep_failure(text):
    store = InMemoryZoneStore()
    add(store)
    nested = []

    class Broken(Reader):
        def complete(self, *args, **kwargs):
            nested.append(text.read_new(store, state(), CID, llm=Reader()))
            raise TimeoutError('private failure')

    out = text.read_new(store, state(), CID, llm=Broken())
    assert out['errors'] == 1 and out['calls'] == 1 and not out['readings']
    assert 'private failure' not in str(out)
    assert nested[0]['calls'] == 0
    assert text.read_new(store, state(), CID, llm=Reader())['calls'] == 0
    add(store, 'Mới kiểm tra, chưa hoàn tiền.', version=2)
    assert text.read_new(store, state(), CID, llm=Reader())['calls'] == 1


def test_insufficient_and_superseded(text):
    store = InMemoryZoneStore()
    add(store)
    assert text.read_new(store, state(), CID, llm=Reader(topic='unknown', quote=''))['insufficient'] == 1
    add(store, 'Vẫn chưa hoàn tiền.', version=2)

    class Changed(Reader):
        def complete(self, *args, **kwargs):
            add(store, 'Đã có điều chỉnh.', version=3)
            return super().complete(*args, **kwargs)

    assert text.read_new(store, state(), CID, llm=Changed())['readings'] == []


@pytest.mark.parametrize('message', ['837 290 100', 'NameXYZ', '   .....  ', 'x' * 4001])
def test_skip_when_no_usable_words(text, message):
    store = InMemoryZoneStore()
    add(store, message)
    out = text.read_new(store, state(), CID, llm=Reader(), known_values=['NameXYZ'])
    assert out['calls'] == 0 and out['skipped'] == 1


def test_do_not_read_dispute_for_obsolete_document(text):
    store, reader = InMemoryZoneStore(), Reader()
    add(store)
    add(store, kind='dispute', text='Ghi chú cũ nói chưa hoàn tiền.')
    add(store, version=2, text='Đối tác xác nhận chưa hoàn tiền.')
    out = text.read_new(store, state(), CID, llm=reader)
    assert out['calls'] == 1 and 'Ghi chú cũ' not in str(reader.inputs)


def test_preserve_failure_reason_without_repeating(text):
    store = InMemoryZoneStore()
    add(store)
    text.read_new(store, state(), CID, llm=Reader(document='other'))
    out = text.read_new(store, state(), CID, llm=Reader())
    assert out['calls'] == 0 and out['cached'] == 1
    assert out['fallbacks'] == {'invalid': 1} and out['invalid'] == 0
