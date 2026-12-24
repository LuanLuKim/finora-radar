import json

import pytest

from backend.agents.llm import LLMError
from backend.investigation.vnpt_hypotheses import suggest

NAMES, READ = {'A': 'Chưa gửi', 'B': 'Thiếu dòng'}, [dict(evidence_id='E1', title='Sao kê', content='credit')]


class Model:
    model = 'fake'

    def __init__(self, answer):
        self.answer = answer

    def complete(self, agent, messages, tools, *, timeout):
        if isinstance(self.answer, Exception):
            raise self.answer
        return {'content': self.answer}


def row(h='B', e='E1'):
    return dict(hypothesis_id=h, evidence_ids=[e], reason='Có báo Có')


def test_invented_ids_are_dropped():
    out = suggest('q', NAMES, READ, mode='live', llm=Model(json.dumps(dict(hypotheses=[row(), row('Z'), row(e='E9')]))))
    assert out['suggestions'] == [row()] and out['rejected'] == 2


@pytest.mark.parametrize('answer, reason', [
    ('không phải JSON', 'MALFORMED_ANSWER'), ('{"hypotheses":[],"amount":5}', 'MALFORMED_ANSWER'),
    (LLMError('x'), 'MODEL_UNAVAILABLE'), (TimeoutError(), 'MODEL_UNAVAILABLE')])
def test_a_bad_answer_is_ignored(answer, reason):
    out = suggest('q', NAMES, READ, mode='live', llm=Model(answer))
    assert out['suggestions'] == [] and out['reason'] == reason


def test_off_by_default_never_calls_the_model():
    assert suggest('q', NAMES, READ, mode='off', llm=Model(AssertionError()))['reason'] == 'MODEL_OFF'
