"""Script model responses by agent without a network client."""
from __future__ import annotations

import json
from collections import deque
from copy import deepcopy

from .llm import LLMError


class ScriptedLLM:
    def __init__(self, scripts: dict[str, list[dict | str | Exception]], model: str = 'scripted') -> None:
        self.model = model
        self.calls: list[dict] = []
        self._scripts = {agent: deque(replies) for agent, replies in scripts.items()}

    def complete(self, agent: str, messages: list[dict], tools: list[dict], *, timeout: float) -> dict:
        self.calls.append(dict(agent=agent, messages=deepcopy(messages), tools=deepcopy(tools)))
        replies = self._scripts.get(agent)
        if not replies:
            raise LLMError('script exhausted')
        reply = replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict) and ('tool_calls' in reply or 'content' in reply):
            return reply
        return {'content': reply if isinstance(reply, str) else json.dumps(reply)}
