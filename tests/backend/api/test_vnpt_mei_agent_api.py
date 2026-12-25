"""The agent inside MEI: it traces letters, code and a second reading check every claim, and the rules still decide."""
import json

import pytest
from test_vnpt_mei_api import post, run
from tests_vnpt_site import BASE, site  # noqa: F401

from backend.agents.llm import LLMError, OpenAICompatibleLLM, TextToolLLM

QUOTE = 'TX-KN-05-1 và TX-KN-05-2 đều trả cho cùng một hóa đơn'
UNKNOWN = dict(charges='unknown', reversal='unknown', links='unknown')


class Model:
    """Reads every letter through the tools, then says what the test wants. The second reading is a separate call."""
    model = 'thu'

    def __init__(self, claim=None, second=None, down=False):
        self.claim, self.second, self.down, self.calls = claim, second or (lambda letter: UNKNOWN), down, []

    def with_text_tools(self):
        return self

    def complete(self, agent, messages, tools, *, timeout):
        self.calls.append(agent)
        if self.down:
            raise LLMError('down')
        context = json.loads(messages[1]['content'])
        if agent == 'mei-check':
            return dict(content=json.dumps(self.second(context['thu'])))
        if len(messages) == 2:
            return dict(tool_calls=[dict(id=x['letter'], function=dict(name='read_letter', arguments=json.dumps(dict(ref=x['letter'])))) for x in context['thu'][:6]])
        read = [json.loads(m['content']) for m in messages if m['role'] == 'tool']
        return dict(content=json.dumps(dict(findings=[x for x in map(self.claim, read) if x], next_question=dict(to='', question=''), summary='Đã đọc.')))


def use(monkeypatch, model):
    monkeypatch.setenv('FINORA_AI_MODE', 'live')
    monkeypatch.setattr(OpenAICompatibleLLM, 'from_env', classmethod(lambda cls, *a: model))
    return model


def claim(letter, value='same', quote=None, about='links', sure=True, txns=('TX-KN-05-1', 'TX-KN-05-2')):
    return dict(about=about, value=value, letter=letter['letter'], quote=quote or letter['letter_text'][:40], txns=list(txns), chac_chan=sure)


def seller(letter, **more):
    return claim(letter, **more) if letter['sender_role'] == 'Kế toán bên bán' else None


def says(value):
    return lambda letter: dict(UNKNOWN, links=value) if letter['sender_role'] == 'Kế toán bên bán' else UNKNOWN


def test_a_checked_letter_settles_what_the_tables_could_not_and_stays_provisional(site, monkeypatch):
    before = run(site, 'KN-05')
    assert before['result']['verdict'] is None and 'agent' not in before
    assert post(site, '/mei/cases/KN-05/letters', sample=True)[0] == 200
    model = use(monkeypatch, Model(lambda x: seller(x, quote=QUOTE), says('same')))
    out = run(site, 'KN-05')
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['provisional'] == 'letter' and out['result']['review_refund_vnd'] == 500_000
    assert out['letters_used'][0]['quote'] == QUOTE and out['agent']['model'] == 'thu'
    calls = len(model.calls)
    assert run(site, 'KN-05')['agent']['reused'] and len(model.calls) == calls                # the same letters are not read again
    assert site('GET', BASE + '/mei/cases/KN-05?replay=2')[1]['replay']['same'] is True         # rebuilt without the model
    later = run(site, 'KN-05', later=True)
    assert later['result']['verdict'] == 'DOUBLE_CHARGE' and later['result']['provisional'] != 'letter'
    assert QUOTE in json.dumps(site('GET', BASE + '/mei/cases/KN-05')[1], ensure_ascii=False)


@pytest.mark.parametrize('first, second, reason', [
    (lambda x: seller(x, quote='câu này không có trong thư'), 'same', 'NO_QUOTE'), (lambda x: seller(x, sure=False), 'same', 'UNSURE'),
    (lambda x: seller(x), 'unknown', 'SECOND_READING'), (lambda x: seller(x), 'different', 'SECOND_READING'),
    (lambda x: claim(x, 'different') if x['sender_role'] == 'Khách hàng' else None, 'same', 'NOT_ENTITLED'),
    (lambda x: seller(x, about='charges', value='one'), 'same', 'NOT_ENTITLED')])
def test_a_claim_that_fails_one_check_changes_nothing(site, monkeypatch, first, second, reason):
    post(site, '/mei/cases/KN-05/letters', sample=True)
    use(monkeypatch, Model(first, says(second)))
    out = run(site, 'KN-05')
    assert out['result']['verdict'] is None and [r['reason'] for r in out['agent']['refused']] == [reason]


def test_two_sides_that_disagree_leave_the_case_open(site, monkeypatch):
    post(site, '/mei/cases/KN-05/letters', sample=True)
    use(monkeypatch, Model(seller, lambda x: dict(UNKNOWN, links='same' if x['sender_role'] == 'Kế toán bên bán' else 'different')))
    out = run(site, 'KN-05')
    assert out['result']['verdict'] is None and out['agent']['clash'] and out['agent']['refused'][0]['reason'] == 'CLASH'


def test_a_letter_settles_two_tables_in_conflict(site, monkeypatch):
    post(site, '/mei/cases/KN-17/letters', sample=True)
    assert run(site, 'KN-17')['stop_reason'] == 'CONFLICT'
    use(monkeypatch, Model(lambda x: seller(x, txns=('TX-KN-17-1', 'TX-KN-17-2')), says('same')))
    out = run(site, 'KN-17')
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['provisional'] == 'letter'


def test_a_letter_never_overturns_an_answer_of_the_tables_it_raises_a_question(site, monkeypatch):
    post(site, '/mei/cases/KN-08/letters', sample=True)
    use(monkeypatch, Model(lambda x: seller(x, value='different', txns=('TX-KN-08-1', 'TX-KN-08-2')), says('different')))
    out = run(site, 'KN-08')
    assert out['result']['verdict'] == 'DOUBLE_CHARGE' and out['result']['provisional'] == 'disputed' and not out['letters_used']
    assert 'LETTER' in [q['kind'] for q in out['questions']]


def test_the_rules_still_answer_when_the_model_is_off_or_down(site, monkeypatch):
    post(site, '/mei/cases/KN-08/letters', sample=True)
    off = run(site, 'KN-08')
    assert off['result']['verdict'] == 'DOUBLE_CHARGE' and off['agent']['reason'] == 'MODEL_OFF'
    use(monkeypatch, Model(down=True))
    down = run(site, 'KN-08')
    assert down['result']['verdict'] == 'DOUBLE_CHARGE' and down['agent']['status'] == 'FAILED'


def test_no_letter_means_no_model_call(site, monkeypatch):
    model = use(monkeypatch, Model())
    assert run(site, 'KN-02')['result']['verdict'] == 'DOUBLE_CHARGE' and not model.calls


def test_letters_are_checked_when_they_are_added(site):
    assert post(site, '/mei/cases/KN-02/letters', sample=True)[0] == 404
    assert post(site, '/mei/cases/KN-02/letters', sender='AI_DO', text='Nội dung thư')[0] == 400
    assert post(site, '/mei/cases/KN-02/letters', sender='SELLER', text='x')[0] == 400
    assert post(site, '/mei/cases/KN-02/letters', sender='SELLER', text='Đã kiểm tra chứng từ.')[0] == 200


def test_text_that_looks_personal_never_reaches_the_model(site, monkeypatch):
    post(site, '/mei/cases/KN-05/letters', sender='SELLER', text='Chị Nguyễn Thị Lan sống tại 12 phố Huế, TX-KN-05-1 và TX-KN-05-2 cùng một hóa đơn')
    model = use(monkeypatch, Model())
    out = run(site, 'KN-05')
    assert out['agent']['reason'] == 'NOTHING_TO_READ' and not model.calls


def test_tools_travel_as_text_for_a_server_without_tool_calls():
    sent = []

    class Plain:
        model = 'gemma'

        def complete(self, agent, messages, tools, *, timeout):
            sent.append((messages, tools))
            return dict(content='```json\n{"tool_calls":[{"name":"read_letter","arguments":{"ref":"A"}}]}\n```' if len(sent) == 1 else '{"xong":true}')
    llm, tool = TextToolLLM(Plain()), dict(type='function', function=dict(name='read_letter', description='', parameters={}))
    start = [dict(role='system', content='S'), dict(role='user', content='U')]
    call = llm.complete('x', start, [tool], timeout=5)['tool_calls'][0]
    assert call['function']['name'] == 'read_letter' and json.loads(call['function']['arguments']) == dict(ref='A')
    out = llm.complete('x', [*start, dict(role='assistant', content=None, tool_calls=[call]), dict(role='tool', tool_call_id='1', content='{}')], [tool], timeout=5)
    assert json.loads(out['content']) == dict(xong=True) and all(tools == [] for _, tools in sent)
    assert [m['role'] for m in sent[1][0]] == ['system', 'user', 'assistant', 'user'] and start[0]['content'] == 'S'
