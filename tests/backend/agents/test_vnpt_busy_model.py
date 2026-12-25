"""A busy model server is asked again after a pause. Every other failure ends as quickly as before."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.agents import llm as M


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(M, 'BUSY_WAIT', (0.02, 0.05))
    answers, asked = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            asked.append(time.monotonic())
            code, headers = answers.pop(0) if answers else (200, {})
            body = json.dumps(dict(choices=[dict(message=dict(content='{}'))])).encode()
            self.send_response(code)
            for name, value in {**headers, 'Content-Length': str(len(body))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    web = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield M.OpenAICompatibleLLM(f'http://127.0.0.1:{web.server_port}', 'k', 'm'), answers, asked
    web.shutdown()
    web.server_close()


def test_busy_server_is_asked_until_it_answers(server):
    llm, answers, asked = server
    answers += [(429, {})] * 4 + [(503, {})]
    assert llm.complete('t', [], [], timeout=5) == {'content': '{}'} and len(asked) == 6


def test_retry_after_is_respected(server):
    llm, answers, asked = server
    answers += [(429, {'Retry-After': '1'})]
    llm.complete('t', [], [], timeout=5)
    assert asked[1] - asked[0] >= 1


def test_a_server_that_stays_busy_ends_within_the_time_limit(server):
    llm, answers, _ = server
    answers += [(429, {})] * 500
    began = time.monotonic()
    with pytest.raises((M.LLMError, TimeoutError)):
        llm.complete('t', [], [], timeout=0.4)
    assert time.monotonic() - began < 1


@pytest.mark.parametrize('code, calls', [(400, 1), (500, 2)])
def test_other_failures_are_not_repeated_longer_than_before(server, code, calls):
    llm, answers, asked = server
    answers += [(code, {})] * 9
    with pytest.raises(M.LLMError):
        llm.complete('t', [], [], timeout=5)
    assert len(asked) == calls
