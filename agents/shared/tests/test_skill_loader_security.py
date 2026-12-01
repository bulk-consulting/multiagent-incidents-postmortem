"""Test: can skill_loader be made to read a file outside the skills folder? No LLM, no network (~1 s).

The text of a skill goes into the model's prompt, so a skill that pointed at another file (for example the .env with
the API key) would send that file to the provider. The loader takes a skill NAME, never a path, and refuses symbolic
links. The tests with links are skipped (with a warning) where the system does not let us create them (Windows
without the privilege); on Linux and WSL they always run.

Run from the repository root:
    python -m agents.shared.tests.test_skill_loader_security
"""
import os
import tempfile
from pathlib import Path

from agents.shared.skill_loader import SkillError, load_skill, load_skills
from agents.shared.tests.helpers import frontmatter, write_skill
from agents.triage.tests.checks import Checker

checker = Checker()
SECRET = "NVIDIA_API_KEY=nvapi-fake-secret"


def refused(call, words=()):
    try:
        call()
    except SkillError as error:
        return all(word in str(error) for word in words)
    return False


def can_symlink(tmp):
    try:
        os.symlink(tmp, Path(tmp) / "probe")
        os.remove(Path(tmp) / "probe")
        return True
    except (OSError, NotImplementedError):
        return False


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    root = base / "skills"
    outside = base / "outside"
    write_skill(root, "good")
    write_skill(outside, "evil")                              # a valid skill, but outside root
    (base / ".env").write_text(SECRET)                        # a fake secret next to the skills folder

    print("Names that are paths")
    checker.check("an absolute path", refused(lambda: load_skill(root, str(outside / "evil")), ["not a valid skill name"]))
    checker.check("traversal with ..", refused(lambda: load_skill(root, "../outside/evil"), ["not a valid skill name"]))
    checker.check("a name with a slash", refused(lambda: load_skill(root, "good/SKILL.md"), ["not a valid skill name"]))
    checker.check("the parent folder itself", refused(lambda: load_skill(root, ".."), ["not a valid skill name"]))
    checker.check("an empty name", refused(lambda: load_skill(root, ""), ["not a valid skill name"]))
    checker.check("a name that is not a text", refused(lambda: load_skill(root, None), ["not a valid skill name"]))
    checker.check("a skill that does not exist", refused(lambda: load_skill(root, "missing"), ["not found"]))
    checker.check("a skills folder that does not exist", refused(lambda: load_skill(base / "nope", "good"), ["not found"]))

    if not can_symlink(tmp):
        print("\n  SKIP  symbolic link tests: this system does not allow creating links (run them on Linux/WSL)")
    else:
        print("\nSymbolic links")
        os.symlink(outside / "evil", root / "evil")             # skill folder that is a link to outside
        checker.check("a skill folder that links outside root", refused(lambda: load_skill(root, "evil"), ["symbolic"]))
        checker.check("load_skills refuses it too", refused(lambda: load_skills(root), ["symbolic"]))
        os.remove(root / "evil")

        linked = root / "linked-file"
        linked.mkdir()
        (outside / "SKILL.md").write_text(frontmatter("linked-file") + SECRET + "\n")
        os.symlink(outside / "SKILL.md", linked / "SKILL.md")  # SKILL.md that is a link to a file outside
        checker.check("a SKILL.md that links to a file outside root", refused(lambda: load_skill(root, "linked-file"), ["symbolic"]))

        env_link = root / "env-link"
        env_link.mkdir()
        os.symlink(base / ".env", env_link / "SKILL.md")        # SKILL.md that is a link to the .env
        checker.check("a SKILL.md that links to the .env", refused(lambda: load_skill(root, "env-link"), ["symbolic"]))

        os.symlink(root / "good", root / "alias")               # a link that points INSIDE root
        checker.check("a link that points inside root is refused too (no links at all)",
                      refused(lambda: load_skill(root, "alias"), ["symbolic"]))

        def secret_read():
            for name in ("linked-file", "env-link", "alias"):
                try:
                    if SECRET in load_skill(root, name).body:
                        return True
                except SkillError:
                    pass
            return False
        checker.check("in no case the content outside root is returned", not secret_read())

checker.finish()
