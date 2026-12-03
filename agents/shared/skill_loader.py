"""Reads and validates local skills in the Agent Skills format (https://agentskills.io/specification).

A skill is a folder with a SKILL.md file: YAML frontmatter between two "---" lines, then the instructions in
Markdown (the body). The agent's code decides which skills go into a prompt; this module only reads them.

    load_skill(root, name)  -> Skill        the skill in <root>/<name>/SKILL.md
    load_skills(root)       -> dict         every skill in <root>, ordered by name

Checks (an error is raised when the skill is loaded, never ignored):
  - name: 1-64 characters, only a-z, 0-9 and single hyphens, not at the start or the end; equal to the folder name;
  - description: 1-1024 characters;
  - only the fields of the specification: name, description, license, compatibility, metadata, allowed-tools;
    metadata is a map of strings to strings;
  - the body is not empty (a warning above 500 lines, the specification's recommendation);
  - paths: the skill folder and its SKILL.md must be inside root, and neither may be a symbolic link.

The body is kept exactly as written after the closing "---" line (no stripping), because the Research agent's
modular prompt must be identical, byte for byte, to the legacy one. The file is read with universal newlines,
so a Windows checkout (CRLF) gives the same text.

Not here on purpose (not used yet): reference files, scripts, discovery by the model.
"""
from __future__ import annotations

import hashlib
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import yaml

SKILL_FILE = "SKILL.md"
NAME_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 1024
MAX_COMPATIBILITY_CHARS = 500
RECOMMENDED_MAX_LINES = 500
ALLOWED_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


class SkillError(ValueError):
    """A skill that cannot be used: bad format, bad metadata or a path outside the allowed folder."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str                                   # the instructions, exactly as written in SKILL.md
    path: Path                                  # the SKILL.md file
    sha256: str                                 # of the whole SKILL.md text (frontmatter + body)
    metadata: dict[str, str] = field(default_factory=dict)


def load_skill(root: str | Path, name: str) -> Skill:
    """The skill <root>/<name>/SKILL.md, validated. name is a skill name, never a path."""
    _check_name(name, "the requested name")
    root_dir = Path(root).resolve()
    if not root_dir.is_dir():
        raise SkillError(f"skills folder not found: {root_dir}")
    skill_dir = root_dir / name
    skill_file = skill_dir / SKILL_FILE
    for path in (skill_dir, skill_file):
        if path.is_symlink():
            raise SkillError(f"symbolic links are not accepted: {path}")
    if not skill_dir.is_dir():
        raise SkillError(f"skill folder not found: {skill_dir}")
    if not skill_file.resolve().is_relative_to(root_dir):
        raise SkillError(f"{skill_file} is outside {root_dir}")
    if not skill_file.is_file():
        raise SkillError(f"{skill_file} not found")

    text = skill_file.read_text(encoding="utf-8")  # universal newlines: CRLF becomes LF
    frontmatter, body = _split(text, skill_file)
    skill = Skill(name=frontmatter["name"], description=frontmatter["description"], body=body, path=skill_file,
                  sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                  metadata=dict(frontmatter.get("metadata") or {}))
    if skill.name != name:
        raise SkillError(f"{skill_file}: name {skill.name!r} must be equal to the folder name {name!r}")
    return skill


def load_skills(root: str | Path) -> dict[str, Skill]:
    """Every skill in root (one folder per skill), ordered by name. Files and hidden folders are skipped;
    a symbolic link is an error."""
    root_dir = Path(root).resolve()
    if not root_dir.is_dir():
        raise SkillError(f"skills folder not found: {root_dir}")
    names = []
    for entry in root_dir.iterdir():
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_symlink():
            raise SkillError(f"symbolic links are not accepted: {entry}")
        if entry.is_dir():
            names.append(entry.name)
    return {name: load_skill(root_dir, name) for name in sorted(names)}


def _check_name(name: object, what: str) -> None:
    if not isinstance(name, str) or not 1 <= len(name) <= MAX_NAME_CHARS or not NAME_PATTERN.fullmatch(name):
        raise SkillError(f"{what} {name!r} is not a valid skill name (1-{MAX_NAME_CHARS} characters: a-z, 0-9 and "
                         "single hyphens, not at the start or the end)")


def _split(text: str, path: Path) -> tuple[dict, str]:
    """(frontmatter as a dict, body exactly as written). The file must start with a '---' line."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\n") != "---":
        raise SkillError(f"{path}: SKILL.md must start with a '---' line (YAML frontmatter)")
    for k in range(1, len(lines)):
        if lines[k].rstrip("\n") == "---":
            break
    else:
        raise SkillError(f"{path}: the frontmatter has no closing '---' line")
    try:
        frontmatter = yaml.safe_load("".join(lines[1:k]))
    except yaml.YAMLError as error:
        raise SkillError(f"{path}: invalid YAML in the frontmatter: {error}") from None
    if not isinstance(frontmatter, dict):
        raise SkillError(f"{path}: the frontmatter must be a YAML map (key: value)")
    _check_frontmatter(frontmatter, path)
    body = "".join(lines[k + 1:])
    if not body.strip():
        raise SkillError(f"{path}: the body (the instructions after the frontmatter) is empty")
    if body.count("\n") > RECOMMENDED_MAX_LINES:
        warnings.warn(f"{path}: more than {RECOMMENDED_MAX_LINES} lines (the specification recommends fewer)",
                      stacklevel=3)
    return frontmatter, body


def _check_frontmatter(frontmatter: dict, path: Path) -> None:
    unknown = sorted(str(key) for key in frontmatter if key not in ALLOWED_FIELDS)
    if unknown:
        raise SkillError(f"{path}: unknown field(s) {unknown}; allowed: {sorted(ALLOWED_FIELDS)}")
    for required in ("name", "description"):
        if required not in frontmatter:
            raise SkillError(f"{path}: the field {required!r} is required")
    _check_name(frontmatter["name"], f"{path}: name")
    description = frontmatter["description"]
    if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION_CHARS:
        raise SkillError(f"{path}: description must be a text of 1-{MAX_DESCRIPTION_CHARS} characters")
    for key in ("license", "allowed-tools"):
        if key in frontmatter and not isinstance(frontmatter[key], str):
            raise SkillError(f"{path}: {key} must be a text")
    compatibility = frontmatter.get("compatibility")
    if compatibility is not None and (not isinstance(compatibility, str) or len(compatibility) > MAX_COMPATIBILITY_CHARS):
        raise SkillError(f"{path}: compatibility must be a text of at most {MAX_COMPATIBILITY_CHARS} characters")
    metadata = frontmatter.get("metadata")
    if metadata is not None and (not isinstance(metadata, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in metadata.items())):
        raise SkillError(f"{path}: metadata must be a map of texts to texts (quote numbers: version: \"1\")")
