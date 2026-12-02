"""Test: the text the Diagnosis agent sends to the model did not change.

fixtures/findings_text_reference.json was recorded with the implementation BEFORE the context instrumentation
(2026-12-01): synthetic findings with the 600/300/900-character cuts, extra spaces, missing fields, incidents not
deepened and the 30,000-character global limit exceeded. findings_text and user_message must return the same text,
byte for byte. No LLM, no database.

Run from the repository root:
    python -m agents.diagnosis.tests.test_findings_text_reference
"""
import json
from pathlib import Path

from agents.diagnosis import prompts
from agents.triage.tests.checks import Checker

# Historical control (configuration A): this reference was recorded with the legacy findings text; the production default
# is "dynamic" since 2026-12-02 (development baseline D), so the control is selected explicitly.
prompts.FINDINGS_BUDGET = "legacy"

checker = Checker()
REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "findings_text_reference.json").read_text())
TRIAGE = {"affected_service": "db", "triggers": ["deploy"], "symptoms": ["errors"]}

for name, case in REFERENCE.items():
    text = prompts.findings_text(case["findings"])
    checker.check(f"{name}: findings_text identical byte for byte",
                  text.encode("utf-8") == case["findings_text"].encode("utf-8"))
    message = prompts.user_message("Current incident text.", TRIAGE, case["findings"], 2, 3, ["earlier request"])
    checker.check(f"{name}: user_message identical byte for byte",
                  message.encode("utf-8") == case["user_message"].encode("utf-8"))
checker.check("the reference covers the global limit", "left out for length" in REFERENCE["global_limit"]["findings_text"])

checker.finish()
