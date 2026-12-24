"""Discover route modules and compile their declared patterns."""
from __future__ import annotations

import re
from collections.abc import Callable
from importlib import import_module
from pkgutil import iter_modules
from typing import TYPE_CHECKING

from backend.governance.identity import Principal

if TYPE_CHECKING:
    from ..server import FinoraApi

RouteHandler = Callable[[tuple[str, ...], dict[str, list[str]], dict, Principal | None], dict]
Route = tuple[str, str, RouteHandler]


class HttpError(Exception):
    def __init__(self, status: int, message: str, *, public: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.public = public


def load_routes(api: FinoraApi) -> list[tuple[str, re.Pattern[str], RouteHandler]]:
    table = {}
    for module in sorted(iter_modules(__path__), key=lambda module: module.name):
        if module.ispkg:
            continue
        register = getattr(import_module(f'{__name__}.{module.name}'), 'routes', None)
        if register is None:
            continue
        for verb, pattern, handler in register(api):
            if (verb, pattern) in table:
                raise ValueError(f'duplicate route: {verb} {pattern}')
            table[verb, pattern] = handler
    return [(verb, re.compile(pattern), handler) for (verb, pattern), handler in table.items()]
