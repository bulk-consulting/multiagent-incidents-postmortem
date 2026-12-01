"""Joins a base prompt and the bodies of chosen skills into one system prompt.

    build_system_prompt(base_head, skills, base_tail="", separator="") -> BuiltPrompt

The text is base_head, then the body of each skill in the order given, then base_tail, joined by separator (empty
parts are skipped). Nothing else is added: no headings, no blank lines, no stripping. So with the right cut of the
legacy prompt into head, skill bodies and tail, and separator="", the result is identical to it, byte for byte
(configuration B of the plan). The base_head/base_tail pair exists because, in the legacy prompts, the procedures
are in the middle: rules and the output format come after them.

BuiltPrompt also says which skills went in (name and sha256 of each SKILL.md) and the size, for the logs.
Which skills to use is decided by the agent's code, not here.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Sequence

from agents.shared.skill_loader import Skill


@dataclass(frozen=True)
class BuiltPrompt:
    text: str
    skills: tuple[tuple[str, str], ...]   # (name, sha256 of the SKILL.md) of each skill, in order
    chars: int
    sha256: str                           # of the text


def build_system_prompt(base_head: str, skills: Sequence[Skill], base_tail: str = "",
                        separator: str = "") -> BuiltPrompt:
    names = [skill.name for skill in skills]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"skill(s) given more than once: {repeated}")
    parts = [base_head, *(skill.body for skill in skills), base_tail]
    text = separator.join(part for part in parts if part)
    return BuiltPrompt(text=text, skills=tuple((skill.name, skill.sha256) for skill in skills), chars=len(text),
                       sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
