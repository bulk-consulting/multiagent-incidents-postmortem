"""Test: does prompt_builder join the parts exactly, adding nothing? No LLM, no network (~1 s).

Run from the repository root:
    python -m agents.shared.tests.test_prompt_builder
"""
import hashlib
import tempfile
from pathlib import Path

from agents.shared.prompt_builder import build_system_prompt
from agents.shared.skill_loader import load_skill
from agents.shared.tests.helpers import write_skill
from agents.triage.tests.checks import Checker

checker = Checker()

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    write_skill(root, "first", body="1. First.\n")
    write_skill(root, "second", body="2. Second.\n")
    first, second = load_skill(root, "first"), load_skill(root, "second")

    print("Joining")
    built = build_system_prompt("HEAD:\n", [first, second], "\nTAIL")
    checker.check("head + bodies in order + tail, nothing in between", built.text == "HEAD:\n1. First.\n2. Second.\n\nTAIL")
    checker.check("the order given is kept", build_system_prompt("", [second, first]).text == "2. Second.\n1. First.\n")
    checker.check("with a separator, between the parts", build_system_prompt("H", [first], "T", separator="|").text
                  == "H|1. First.\n|T")
    checker.check("empty parts are skipped (no extra separator)", build_system_prompt("", [first], "", separator="|").text
                  == "1. First.\n")
    checker.check("no skills: just head and tail", build_system_prompt("H\n", [], "T").text == "H\nT")

    print("\nWhat it reports")
    checker.check("the skills that went in, with their hashes, in order",
                  built.skills == (("first", first.sha256), ("second", second.sha256)))
    checker.check("chars is the length of the text", built.chars == len(built.text))
    checker.check("sha256 is the hash of the text", built.sha256 == hashlib.sha256(built.text.encode("utf-8")).hexdigest())
    checker.check("the same input gives the same output", build_system_prompt("HEAD:\n", [first, second], "\nTAIL") == built)

    print("\nErrors")
    try:
        build_system_prompt("H", [first, first])
        ok = False
    except ValueError as error:
        ok = "more than once" in str(error)
    checker.check("the same skill twice is refused", ok)

checker.finish()
