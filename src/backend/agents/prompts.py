"""Load explicitly versioned local business prompts."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(__file__).with_name('prompts')


@dataclass(frozen=True)
class Prompt:
    agent: str
    prompt_version: str
    system: str


def load_prompt(agent: str, version: int | None = None, *, directory: Path = PROMPTS_DIR) -> Prompt:
    if re.fullmatch(r'[a-z][a-z0-9_-]*', agent) is None or (version is not None and
            (type(version) is not int or version < 1)):
        raise ValueError('invalid agent or prompt version')
    if version is None:
        versions = [int(match[1]) for path in directory.glob(f'{agent}.v*.md')
                    if (match := re.fullmatch(rf'{agent}\.v([1-9][0-9]*)\.md', path.name))]
        if not versions:
            raise FileNotFoundError(f'no prompt for {agent}')
        version = max(versions)
    return Prompt(agent, f'v{version}', (directory / f'{agent}.v{version}.md').read_text(encoding='utf-8'))
