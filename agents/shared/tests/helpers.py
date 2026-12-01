"""Helpers for the tests of agents/shared: skills written in a temporary folder."""
import json
from pathlib import Path

VALID_BODY = "1. Do the first step.\n2. Do the second step.\n"


def frontmatter(name, description="Does something. Use when testing.", extra=""):
    return f"---\nname: {name}\ndescription: {json.dumps(description)}\n{extra}---\n"


def write_skill(root, folder, text=None, name=None, body=VALID_BODY, extra=""):
    """Writes <root>/<folder>/SKILL.md. text replaces the whole file; otherwise frontmatter(name or folder) + body."""
    skill_dir = Path(root) / folder
    skill_dir.mkdir(parents=True, exist_ok=True)
    content = text if text is not None else frontmatter(name or folder, extra=extra) + body
    (skill_dir / "SKILL.md").write_bytes(content.encode("utf-8"))
    return skill_dir
