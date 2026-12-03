"""Test: does skill_loader read valid skills and refuse invalid ones? No LLM, no network (~1 s).

Run from the repository root:
    python -m agents.shared.tests.test_skill_loader
"""
import tempfile
import warnings
from pathlib import Path

from agents.shared.skill_loader import SkillError, load_skill, load_skills
from agents.shared.tests.helpers import VALID_BODY, frontmatter, write_skill
from agents.triage.tests.checks import Checker

checker = Checker()


def refused(root, name, words):
    """True if load_skill raises SkillError and the message has all the words (it must say what is wrong)."""
    try:
        load_skill(root, name)
    except SkillError as error:
        return all(word in str(error) for word in words)
    return False


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)

    print("A valid skill")
    write_skill(root, "good-skill", extra='license: MIT\ncompatibility: "Python 3.12"\nmetadata:\n  agent: research\n  version: "1"\n')
    skill = load_skill(root, "good-skill")
    checker.check("name and description are read", skill.name == "good-skill" and skill.description.startswith("Does"))
    checker.check("the body is kept exactly as written (no stripping)", skill.body == VALID_BODY)
    checker.check("metadata is a map of texts", skill.metadata == {"agent": "research", "version": "1"})
    checker.check("the path is the SKILL.md", skill.path == (root / "good-skill" / "SKILL.md").resolve())
    checker.check("sha256 has 64 hex characters", len(skill.sha256) == 64 and int(skill.sha256, 16) >= 0)
    write_skill(root, "minimal")
    checker.check("only name and description are required", load_skill(root, "minimal").metadata == {})

    print("\nThe body is kept byte for byte")
    write_skill(root, "spaces", body="\n  1. Indented step.  \n\n2. Next.\n\n")
    checker.check("blank lines and spaces stay", load_skill(root, "spaces").body == "\n  1. Indented step.  \n\n2. Next.\n\n")
    write_skill(root, "no-final-newline", body="1. Last line without a newline")
    checker.check("a body without a final newline stays without it",
                  load_skill(root, "no-final-newline").body == "1. Last line without a newline")
    write_skill(root, "windows", text=(frontmatter("windows") + VALID_BODY).replace("\n", "\r\n"))
    checker.check("a file with Windows line ends (CRLF) gives the same body", load_skill(root, "windows").body == VALID_BODY)

    print("\nInvalid frontmatter")
    write_skill(root, "no-frontmatter", text=VALID_BODY)
    checker.check("no '---' at the start", refused(root, "no-frontmatter", ["must start with a '---' line"]))
    write_skill(root, "not-closed", text="---\nname: not-closed\ndescription: x\n" + VALID_BODY)
    checker.check("no closing '---'", refused(root, "not-closed", ["no closing"]))
    write_skill(root, "bad-yaml", text="---\nname: bad-yaml\ndescription: a: b: c\n---\n" + VALID_BODY)
    checker.check("invalid YAML (an unquoted ': ' in the value)", refused(root, "bad-yaml", ["invalid YAML"]))
    write_skill(root, "list-yaml", text="---\n- name\n- description\n---\n" + VALID_BODY)
    checker.check("YAML that is not a map", refused(root, "list-yaml", ["must be a YAML map"]))
    write_skill(root, "unknown-field", extra="tags: [a, b]\n")
    checker.check("an unknown field (strict validation)", refused(root, "unknown-field", ["unknown field", "tags"]))
    write_skill(root, "number-metadata", extra="metadata:\n  version: 1\n")
    checker.check("metadata with a number instead of a text", refused(root, "number-metadata", ["metadata"]))
    write_skill(root, "long-compat", extra=f'compatibility: "{"x" * 501}"\n')
    checker.check("compatibility longer than 500 characters", refused(root, "long-compat", ["compatibility"]))
    write_skill(root, "empty-body", body="\n  \n")
    checker.check("an empty body", refused(root, "empty-body", ["body", "empty"]))

    print("\nRequired fields")
    write_skill(root, "no-name", text='---\ndescription: "x"\n---\n' + VALID_BODY)
    checker.check("without name", refused(root, "no-name", ["'name' is required"]))
    write_skill(root, "no-description", text="---\nname: no-description\n---\n" + VALID_BODY)
    checker.check("without description", refused(root, "no-description", ["'description' is required"]))
    write_skill(root, "empty-description", text='---\nname: empty-description\ndescription: "  "\n---\n' + VALID_BODY)
    checker.check("an empty description", refused(root, "empty-description", ["description"]))
    write_skill(root, "long-description", text=frontmatter("long-description", "d" * 1025) + VALID_BODY)
    checker.check("a description longer than 1024 characters", refused(root, "long-description", ["description"]))
    write_skill(root, "max-description", text=frontmatter("max-description", "d" * 1024) + VALID_BODY)
    checker.check("a description of exactly 1024 characters is accepted",
                  len(load_skill(root, "max-description").description) == 1024)

    print("\nName rules and the folder name")
    write_skill(root, "folder-name", name="other-name")
    checker.check("name different from the folder", refused(root, "folder-name", ["must be equal to the folder name"]))
    for bad in ("Upper-Case", "double--hyphen", "-start", "end-", "under_score", "a" * 65):
        write_skill(root, "ok-folder-" + str(len(bad)), name=bad)
    checker.check("invalid names in the frontmatter (upper case, --, hyphen at the ends, _, 65 characters)",
                  all(refused(root, "ok-folder-" + str(len(bad)), ["not a valid skill name"])
                      for bad in ("Upper-Case", "double--hyphen", "-start", "end-", "under_score", "a" * 65)))
    write_skill(root, "a" * 64)
    checker.check("a name of exactly 64 characters is accepted", load_skill(root, "a" * 64).name == "a" * 64)

    print("\nLong skills")
    write_skill(root, "long-body", body="1. Step.\n" * 501)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        load_skill(root, "long-body")
    checker.check("more than 500 lines: loaded, with a warning", any("500 lines" in str(w.message) for w in caught))

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    print("\nDeterministic order (load_skills)")
    for folder in ("zeta", "alpha", "mid-one"):
        write_skill(root, folder)
    (root / "README.md").write_text("not a skill")
    (root / ".hidden").mkdir()
    (root / "__pycache__").mkdir()
    first = list(load_skills(root))
    checker.check("ordered by name, whatever the creation order", first == ["alpha", "mid-one", "zeta"])
    checker.check("files, hidden folders and __pycache__ are skipped", "README.md" not in first and ".hidden" not in first)
    checker.check("the same result every time", all(list(load_skills(root)) == first for _ in range(5)))
    checker.check("the same hashes every time", {n: s.sha256 for n, s in load_skills(root).items()}
                  == {n: s.sha256 for n, s in load_skills(root).items()})
    (root / "no-skill-file").mkdir()
    try:
        load_skills(root)
        ok = False
    except SkillError as error:
        ok = "not found" in str(error)
    checker.check("a folder without SKILL.md is an error, not skipped", ok)

checker.finish()
