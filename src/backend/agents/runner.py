"""Run bounded model turns with scoped, read-only tools."""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from backend.shared_state.errors import DatabaseUnavailable
from backend.contracts import Source

from .cache import AgentCache, cache_key
from .llm import AiMode, LLM, LLMError, OpenAICompatibleLLM, agent_timeout, ai_mode
from .pii import mask_pii, pii_values
from .prompts import Prompt
from .schema import check_schema, schema_issue

MAX_ROUNDS = 6


@dataclass(frozen=True)
class ReadTool:
    name: str
    description: str
    parameters: dict
    read: Callable[[str, dict], Any]
    allowed_refs: frozenset[str] = frozenset()

    def definition(self) -> dict:
        return {'type': 'function', 'function': {'name': self.name, 'description': self.description,
                                                'parameters': self.parameters}}


@dataclass(frozen=True)
class AgentResult:
    payload: dict
    source: Source
    model: str | None
    prompt_version: str
    cache_key: str | None
    trace: dict


def _object(raw: object) -> dict:
    def reject_constant(value: str) -> None:
        raise ValueError('non-JSON number')

    value = json.loads(raw, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError('JSON object required')
    return value


def _in_scope(value: object, merchant_id: str) -> bool:
    if isinstance(value, dict):
        return all((item == merchant_id if key in ('merchant_id', 'merchantId') else
                    _in_scope(item, merchant_id)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return all(_in_scope(item, merchant_id) for item in value)
    return True


def _tool_response(tool: ReadTool | None, args: dict, merchant_id: str) -> Any:
    if tool is None or not _in_scope(args, merchant_id):
        raise PermissionError('tool not in scope')
    if 'ref' in args and (not isinstance(args['ref'], str) or args['ref'] not in tool.allowed_refs):
        raise PermissionError('reference not in scope')
    if not check_schema(args, tool.parameters):
        raise ValueError('invalid tool arguments')
    result = tool.read(merchant_id, args)
    if not _in_scope(result, merchant_id):
        raise PermissionError('tool response not in scope')
    return result


def run_agent(prompt: Prompt, *, merchant_id: str, context: dict, schema: dict,
              fallback: Callable[[str], dict], tools: Collection[ReadTool] = (), llm: LLM | None = None,
              cache: AgentCache | None = None, case_version: str = '', knowledge_snapshot_version: str = '',
              policy_version: str = '', mode: AiMode | None = None, timeout: float | None = None,
              known_pii: Collection[str] = ()) -> AgentResult:
    """Return checked JSON or the caller's verified fallback."""
    mode = ai_mode() if mode is None else mode
    timeout = agent_timeout() if timeout is None else timeout
    if mode not in ('cached', 'live', 'off') or not merchant_id or timeout <= 0:
        raise ValueError('invalid agent runtime configuration')
    trace: dict = {'tools': [], 'rounds': 0, 'stop_reason': ''}
    sensitive = set(known_pii) | pii_values(context)
    model, key = None, None

    def fail(reason: str) -> AgentResult:
        trace['stop_reason'] = reason
        return AgentResult(mask_pii(fallback(reason), known_values=sensitive, authored='scan'), 'fallback', model,
                           prompt.prompt_version, key, trace)

    if mode == 'off':
        return fail('disabled')
    if not _in_scope(context, merchant_id):
        return fail('scope_denied')
    if llm is None:
        try:
            llm = OpenAICompatibleLLM.from_env()
        except (OSError, ValueError):
            return fail('invalid_model_config')
    if llm is None:
        return fail('model_unavailable')
    model = llm.model
    key = cache_key(prompt.agent, case_version, knowledge_snapshot_version, policy_version, prompt.prompt_version, model)
    use_cache = mode == 'cached' and cache is not None and bool(case_version)
    if use_cache:
        try:
            hit = cache.get(merchant_id, key)
            if hit is not None and check_schema(hit['payload'], schema) and _in_scope(hit['payload'], merchant_id):
                return AgentResult(mask_pii(hit['payload'], known_values=sensitive, authored='scan'), 'ai', model,
                                   prompt.prompt_version, key, {**hit['trace'], 'stop_reason': 'cache_hit'})
        except (DatabaseUnavailable, KeyError, ValueError, TypeError):
            pass
    bounded = {tool.name: tool for tool in tools}
    if len(bounded) != len(tools):
        raise ValueError('duplicate tool names')
    definitions = [tool.definition() for tool in tools]
    safe_context = mask_pii(context, known_values=sensitive, authored='guard')
    messages = [{'role': 'system', 'content': prompt.system},
                {'role': 'user', 'content': json.dumps(safe_context, ensure_ascii=False)}]
    deadline = time.monotonic() + timeout
    for round_no in range(1, MAX_ROUNDS + 1):
        trace['rounds'] = round_no
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return fail('timeout')
        try:
            safe_definitions = mask_pii(definitions, known_values=sensitive, authored='scan')
            for definition, safe in zip(definitions, safe_definitions):
                safe['function']['description'] = mask_pii(definition['function']['description'],
                                                          known_values=sensitive, authored='scan')
            if round_no == MAX_ROUNDS and definitions:
                # No time remains for reading a result. Let the model finish from its verified reads.
                safe_definitions = []
                messages.append({'role': 'user', 'content': 'Final turn. Return the requested JSON now. '
                                 'Use only evidence already read. Mark missing data as unknown.'})
            reply = llm.complete(prompt.agent, mask_pii(messages, known_values=sensitive, authored='guard'), safe_definitions,
                                 timeout=remaining)
            if time.monotonic() >= deadline:
                return fail('timeout')
            calls = reply.get('tool_calls')
            if not calls:
                try:
                    payload = mask_pii(_object(reply.get('content')), known_values=sensitive, authored='scan')
                    issue = schema_issue(payload, schema)
                except (ValueError, TypeError):
                    payload, issue = None, '$: must be one JSON object'
                if issue:
                    # The rule and its path are safe to repeat; the rejected answer is dropped, not quoted back.
                    trace.setdefault('format_issues', []).append(issue)
                    if len(trace['format_issues']) > 1 or round_no == MAX_ROUNDS:
                        return fail('validation_failed' if payload is not None else 'invalid_response')
                    messages.append({'role': 'user', 'content': f'Your answer broke the output format at {issue}. '
                                     'Return the complete corrected JSON object now.'})
                    continue
                if not _in_scope(payload, merchant_id):
                    return fail('validation_failed')
                trace['stop_reason'] = 'completed'
                if use_cache:
                    try:
                        cache.put(merchant_id, key, {'payload': payload, 'trace': trace})
                    except DatabaseUnavailable:
                        pass
                return AgentResult(payload, 'ai', model, prompt.prompt_version, key, trace)
            if round_no == MAX_ROUNDS or not isinstance(calls, list) or len(calls) > MAX_ROUNDS:
                return fail('round_limit')
            safe_calls = []
            tool_messages = []
            for call in calls:
                if time.monotonic() >= deadline:
                    return fail('timeout')
                name = call['function']['name']
                args = _object(call['function']['arguments'])
                tool = bounded.get(name)
                entry = {'tool': tool.name if tool else 'unknown', 'ref': None}
                trace['tools'].append(entry)
                try:
                    response = _tool_response(tool, args, merchant_id)
                except PermissionError:
                    entry['status'] = 'denied'
                    return fail('scope_denied')
                sensitive.update(pii_values(response))
                entry.update(status='ok', ref=mask_pii(args.get('ref'), known_values=sensitive, authored='scan'))
                safe_args = mask_pii(args, known_values=sensitive, authored='scan')
                safe_calls.append({'id': call['id'], 'type': 'function', 'function': {
                    'name': name, 'arguments': json.dumps(safe_args, ensure_ascii=False)}})
                tool_messages.append({'role': 'tool', 'tool_call_id': call['id'],
                                      'content': json.dumps(mask_pii(response, known_values=sensitive, authored='guard'),
                                                            ensure_ascii=False)})
            messages += [{'role': 'assistant', 'content': None, 'tool_calls': safe_calls}, *tool_messages]
        except TimeoutError:
            return fail('timeout')
        except (LLMError, DatabaseUnavailable, OSError):
            return fail('model_or_tool_unavailable')
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return fail('invalid_response')
    return fail('round_limit')
