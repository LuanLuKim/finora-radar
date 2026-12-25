"""Minimal OpenAI-compatible Chat Completions client."""
from __future__ import annotations

import json
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from pathlib import Path
from typing import Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AiMode = Literal['live', 'cached', 'off']
ENV_PATH = Path(__file__).resolve().parents[3] / '.env'
_CONFIG = {'AGENT_API_URL', 'AGENT_API_KEY', 'AGENT_MODEL', 'FINORA_AI_MODE', 'FINORA_AI_TIMEOUT',
           'FINORA_DECISION2_MODE', 'AGENT_TOOLS', 'AGENT_PROVIDER', 'VNPT_LLM_URL', 'VNPT_LLM_MODEL', 'VNPT_LLM_AUTHORIZATION',
           'VNPT_LLM_TOKEN_ID', 'VNPT_LLM_TOKEN_KEY'}
DEFAULT_AGENT_TIMEOUT = 75.0
MAX_CALL_TIMEOUT = 45.0
BUSY = (429, 503)
BUSY_WAIT = (0.5, 6.0)  # First and longest pause, in seconds, before asking a busy server again.
_TRANSPORT = ThreadPoolExecutor(max_workers=3, thread_name_prefix='finora-model')
_observer = ContextVar('model_observer', default=None)


@contextmanager
def observe_calls(callback):
    token = _observer.set(callback)
    try:
        yield
    finally:
        _observer.reset(token)


def provider_request(fn, *args, deadline):
    # Keep the slot until the actual I/O ends, even if the caller has timed
    # out on DNS, a stalled connect or a response trickling in byte by byte.
    observer = _observer.get()
    if observer:
        observer('waiting')
    future = _TRANSPORT.submit(copy_context().run, fn, *args, deadline)
    try:
        result = future.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError:
        future.cancel()
        if observer:
            observer('timeout')
        raise
    except Exception:
        if observer:
            observer('unavailable')
        raise
    if observer:
        observer('received')
    return result


def _retry_after(error: HTTPError) -> float:
    value = (error.headers or {}).get('Retry-After') or ''
    return float(value) if value.isdecimal() else 0.0


class LLMError(Exception):
    """Sanitized model transport or response error."""


class LLM(Protocol):
    model: str

    def complete(self, agent: str, messages: list[dict], tools: list[dict], *, timeout: float) -> dict: ...


def _settings(env_file: Path) -> dict[str, str]:
    values = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding='utf-8-sig').splitlines():
            key, sep, value = line.strip().removeprefix('export ').partition('=')
            if sep and key.strip() in _CONFIG:
                values[key.strip()] = value.strip().strip('"\'')
    values.update({key: os.environ[key] for key in _CONFIG if key in os.environ})
    return values


def agent_timeout(env_file: Path = ENV_PATH) -> float:
    """Time budget for one agent run (FINORA_AI_TIMEOUT seconds, default 75)."""
    raw = _settings(env_file).get('FINORA_AI_TIMEOUT', '').strip()
    try:
        value = float(raw) if raw else DEFAULT_AGENT_TIMEOUT
    except ValueError:
        raise ValueError('FINORA_AI_TIMEOUT must be a number of seconds') from None
    if value <= 0:
        raise ValueError('FINORA_AI_TIMEOUT must be positive')
    return value


def ai_mode(env_file: Path = ENV_PATH) -> AiMode:
    mode = _settings(env_file).get('FINORA_AI_MODE', 'cached').strip().casefold()
    if mode not in ('live', 'cached', 'off'):
        raise ValueError('FINORA_AI_MODE must be live, cached or off')
    return mode


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class OpenAICompatibleLLM:
    """Read a configured endpoint without exposing credentials in errors."""

    def __init__(self, api_url: str, api_key: str, model: str) -> None:
        parsed = urlsplit(api_url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment):
            raise ValueError('invalid AGENT_API_URL')
        base = api_url.rstrip('/')
        self._url = base + ('/chat/completions' if base.endswith('/v1') else '/v1/chat/completions')
        self._key = api_key
        self.model = model

    @classmethod
    def from_env(cls, env_file: Path = ENV_PATH) -> OpenAICompatibleLLM | TextToolLLM | None:
        values = _settings(env_file)
        if values.get('AGENT_PROVIDER', '').strip().casefold() == 'vnpt':
            return VnptLLM.from_settings(values)
        if not all(values.get(key) for key in ('AGENT_API_URL', 'AGENT_API_KEY', 'AGENT_MODEL')):
            return None
        llm = cls(values['AGENT_API_URL'], values['AGENT_API_KEY'], values['AGENT_MODEL'])
        # AGENT_TOOLS=text: the server answers 400 to native tools, for example vLLM started without a tool parser.
        return llm.with_text_tools() if values.get('AGENT_TOOLS', '').strip().casefold() == 'text' else llm

    def with_text_tools(self) -> TextToolLLM:
        return TextToolLLM(self)

    def complete(self, agent: str, messages: list[dict], tools: list[dict], *, timeout: float = MAX_CALL_TIMEOUT) -> dict:
        body = self._body(messages)
        if tools:
            body['tools'] = tools
        deadline = time.monotonic() + min(timeout, MAX_CALL_TIMEOUT)
        return provider_request(self._send, body, deadline=deadline)

    def _body(self, messages: list[dict]) -> dict:
        return dict(model=self.model, messages=messages, temperature=0.2, response_format={'type': 'json_object'})

    def _headers(self) -> dict[str, str]:
        return {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self._key}

    def _send(self, body, deadline):
        data = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()
        tries, pause = 0, BUSY_WAIT[0]
        while tries < 2:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            request = Request(self._url, data=data, method='POST', headers=self._headers())
            try:
                with build_opener(_NoRedirect()).open(request, timeout=remaining) as response:
                    message = json.loads(response.read())['choices'][0]['message']
                if not isinstance(message, dict):
                    raise TypeError
                return message
            except HTTPError as exc:
                exc.close()
                if exc.code in BUSY:
                    # A busy server refuses at once. Asking again without a pause would only spend the attempts.
                    wait = max(_retry_after(exc), pause * random.uniform(0.5, 1))
                    if wait >= deadline - time.monotonic():
                        break
                    time.sleep(wait)
                    pause = min(pause * 2, BUSY_WAIT[1])
                    continue
                tries += 1
                if exc.code not in (408, 429) and exc.code < 500:
                    raise LLMError('model request rejected') from None
            except TimeoutError:
                raise
            except (URLError, ConnectionError):
                tries += 1
            except (ValueError, TypeError, KeyError, IndexError):
                raise LLMError('malformed model response') from None
        raise LLMError('model unavailable or timed out')


class TextToolLLM:
    """The same model, for a server that was started without native tool calls: the tools travel as text and come back as JSON.

    The agent loop sees ordinary tool calls, so its limits, scope checks and masking stay as they are."""

    HOW = ('\n\nTo use a tool, answer ONLY with {"tool_calls":[{"name":"<tool>","arguments":{...}}]}. When you have enough, answer with the final '
           'JSON object and no "tool_calls". Tools:\n')

    # Few rounds are left after a tool travels as text, so the agent starts from the prepared case file. One extra reading looks for orders to the AI.
    reads_case_file = checks_commands = True

    def __init__(self, llm: LLM) -> None:
        self.llm, self.model = llm, llm.model

    def with_text_tools(self) -> TextToolLLM:
        return self

    def complete(self, agent: str, messages: list[dict], tools: list[dict], *, timeout: float = MAX_CALL_TIMEOUT) -> dict:
        turns: list[dict] = []
        for m in messages:
            calls = m.get('tool_calls')
            role = 'user' if m['role'] == 'tool' else m['role']
            content = ('Tool result: ' + m['content'] if m['role'] == 'tool' else m['content'] if not calls else json.dumps(dict(tool_calls=[
                dict(name=c['function']['name'], arguments=json.loads(c['function']['arguments'])) for c in calls]), ensure_ascii=False))
            if turns and turns[-1]['role'] == role:                    # some chat templates insist on alternating turns
                turns[-1]['content'] += '\n\n' + content
            else:
                turns.append(dict(role=role, content=content))
        if tools:
            turns[0]['content'] += self.HOW + json.dumps([t['function'] for t in tools], ensure_ascii=False)
        reply = self.llm.complete(agent, turns, [], timeout=timeout)
        text = reply.get('content') or ''
        if not tools and text.strip()[:1] in ('{', '['):
            return dict(content=text)
        try:
            answer = json.loads(text[text.index('{'):text.rindex('}') + 1])
        except ValueError:
            return dict(content=text)
        calls = answer.pop('tool_calls', None) if isinstance(answer, dict) else None
        if tools and calls:
            return dict(content=None, tool_calls=[dict(id=f'text-{len(messages)}-{i}', type='function', function=dict(
                name=c['name'], arguments=json.dumps(c.get('arguments') or {}, ensure_ascii=False))) for i, c in enumerate(calls)])
        return dict(content=json.dumps(answer, ensure_ascii=False))


class VnptLLM(OpenAICompatibleLLM):
    """VNPT AI language model: a full endpoint address and three credentials instead of one key.

    The shape follows clients that earlier hackathon teams published. It has not been tried against the 2026 service,
    so the address always comes from the environment and nothing is assumed when a setting is missing.
    """

    def __init__(self, api_url: str, authorization: str, token_id: str, token_key: str, model: str) -> None:
        super().__init__(api_url, authorization.removeprefix('Bearer ').strip(), model)
        self._url = api_url
        self._token_id, self._token_key = token_id, token_key

    @classmethod
    def from_settings(cls, values: dict[str, str]) -> VnptLLM | None:
        found = [values.get('VNPT_LLM_' + key, '').strip() for key in ('URL', 'AUTHORIZATION', 'TOKEN_ID', 'TOKEN_KEY', 'MODEL')]
        return cls(*found) if all(found) else None

    def _body(self, messages: list[dict]) -> dict:
        return dict(model=self.model, messages=messages, temperature=0)     # JSON mode is not documented, so it is not requested

    def _headers(self) -> dict[str, str]:
        return {**super()._headers(), 'Token-id': self._token_id, 'Token-key': self._token_key}
