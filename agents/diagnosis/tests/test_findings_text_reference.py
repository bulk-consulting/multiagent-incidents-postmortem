"""Test: the text the Diagnosis agent sends to the model did not change.

fixtures/findings_text_reference.json was recorded with the implementation BEFORE the context instrumentation
(2026-12-01): synthetic findings with the 600/300/900-character cuts, extra spaces, missing fields, incidents not
deepened and the 30,000-character global limit exceeded, with the original rule of the findings text (every passage cut
at 900, the "legacy" budget). That rule is the first step of the dynamic budget of production (_findings_blocks with
presented=None) and must still give the recorded text, byte for byte; the user message must be the recorded one byte for
byte, except its findings text, which is now the dynamic one. (Until step 4 of the E7 refactor a budget selector chose the
legacy text for this test.) No LLM, no database.

Run from the repository root:
    python -m agents.diagnosis.tests.test_findings_text_reference
"""
import json
from pathlib import Path

from agents.diagnosis import prompts
from agents.triage.tests.checks import Checker

checker = Checker()
REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "findings_text_reference.json").read_text())
TRIAGE = {"affected_service": "db", "triggers": ["deploy"], "symptoms": ["errors"]}

for name, case in REFERENCE.items():
    text = prompts._join(prompts._findings_blocks(case["findings"]))  # the original rule (presented=None)
    checker.check(f"{name}: the findings text of the original rule identical byte for byte",
                  text.encode("utf-8") == case["findings_text"].encode("utf-8"))
    message = prompts.user_message("Current incident text.", TRIAGE, case["findings"], 2, 3, ["earlier request"])
    expected = case["user_message"].replace(case["findings_text"], prompts.findings_text(case["findings"]))
    checker.check(f"{name}: user_message identical byte for byte (with the dynamic findings text in its place)",
                  case["user_message"].count(case["findings_text"]) == 1 and message.encode("utf-8") == expected.encode("utf-8"))
checker.check("the reference covers the global limit", "left out for length" in REFERENCE["global_limit"]["findings_text"])

checker.finish()
