"""The VNPT client sends three credentials to the configured address and never falls back to another provider."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.agents.llm import LLMError, OpenAICompatibleLLM, VnptLLM

NAMES = ('URL', 'MODEL', 'AUTHORIZATION', 'TOKEN_ID', 'TOKEN_KEY')


@pytest.fixture
def server():
    seen, answer = {}, dict(status=200)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.update(path=self.path, headers=dict(self.headers), body=json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(answer['status'])
            self.end_headers()
            self.wfile.write(json.dumps({'choices': [{'message': {'role': 'assistant', 'content': '{"hypotheses": []}'}}]}).encode())

        def log_message(self, *args):
            pass
    web = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{web.server_address[1]}/service/chat/small', seen, answer
    web.shutdown()
    web.server_close()


def configure(monkeypatch, url, **changes):
    monkeypatch.setenv('AGENT_PROVIDER', 'vnpt')
    for name in NAMES:
        monkeypatch.setenv('VNPT_LLM_' + name, {**dict(URL=url, MODEL='m', AUTHORIZATION='Bearer abc', TOKEN_ID='id', TOKEN_KEY='key'), **changes}[name])


def test_request_uses_the_exact_address_and_all_credentials(monkeypatch, tmp_path, server):
    url, seen, _ = server
    configure(monkeypatch, url)
    llm = OpenAICompatibleLLM.from_env(tmp_path / 'none')
    assert isinstance(llm, VnptLLM) and llm.complete('a', [{'role': 'user', 'content': 'x'}], [])['content'] == '{"hypotheses": []}'
    headers = {k.lower(): v for k, v in seen['headers'].items()}
    assert seen['path'] == '/service/chat/small' and headers['authorization'] == 'Bearer abc'
    assert (headers['token-id'], headers['token-key']) == ('id', 'key') and 'response_format' not in seen['body']


def test_a_missing_setting_means_no_model_not_another_provider(monkeypatch, tmp_path):
    for name in ('AGENT_API_URL', 'AGENT_API_KEY', 'AGENT_MODEL'):
        monkeypatch.setenv(name, 'http://other.invalid')
    configure(monkeypatch, 'http://vnpt.invalid', TOKEN_KEY='')
    assert OpenAICompatibleLLM.from_env(tmp_path / 'none') is None


def test_a_refusal_never_shows_the_credentials(monkeypatch, tmp_path, server):
    url, _, answer = server
    answer['status'] = 401
    configure(monkeypatch, url)
    with pytest.raises(LLMError) as error:
        OpenAICompatibleLLM.from_env(tmp_path / 'none').complete('a', [], [])
    assert not any(secret in str(error.value) for secret in ('abc', 'key', url))
