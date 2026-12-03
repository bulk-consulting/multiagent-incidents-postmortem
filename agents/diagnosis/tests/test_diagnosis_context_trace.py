"""Test: the experimental context capture of the Diagnosis agent changes nothing and records what the model received.

The model is a fake (agents.diagnosis.agent.chat replaced). No LLM, no database.

Run from the repository root:
    python -m agents.diagnosis.tests.test_diagnosis_context_trace
"""
import json
from pathlib import Path

from agents.diagnosis import agent, prompts
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker

# Historical control (configuration A): this reference was recorded with the legacy findings text; the production default
# is "dynamic" since 2026-12-02 (development baseline D), so the control is selected explicitly.
prompts.FINDINGS_BUDGET = "legacy"
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "findings_text_reference.json").read_text())
FINDINGS = REFERENCE["global_limit"]["findings"]  # 8 findings: the last ones are left out by the 30,000 limit
VALID = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-020"], "matches": "m", "differs": "d",
                                    "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes",
                                    "confidence": "high"}], "gaps": ["g"], "search_request": "s", "questions_for_analyst": []})
INVALID = "this is not JSON"


def run(mode):
    answers = [INVALID, VALID]
    sent = []

    def fake_chat(messages, **kw):
        sent.append([dict(m) for m in messages])
        return {"role": "assistant", "content": answers.pop(0)}

    agent.chat = fake_chat
    out = {}
    kwargs = {} if mode == "off" else {"trace_config": ct.experiment_config(mode, allow_text=True, case="X", agent="diagnosis"),
                                       "trace_out": out}
    result, messages = agent.run_agent("Current incident.", {"affected_service": "db"}, FINDINGS, 1, 3, [], **kwargs)
    return result, messages, sent, out


runs = {mode: run(mode) for mode in ct.MODES}
off_result, off_messages, off_sent, off_out = runs["off"]

print("Same model input, same result, same routing")
for mode in ("metadata", "text"):
    result, messages, sent, out = runs[mode]
    checker.check(f"[{mode}] the messages passed to the client are identical, byte for byte, in every turn",
                  json.dumps(sent) == json.dumps(off_sent))
    checker.check(f"[{mode}] same result (hypotheses, sufficiency, next step) and same history",
                  result.model_dump() == off_result.model_dump() and messages == off_messages)
checker.check("off: nothing is filled", off_out == {})

meta = runs["metadata"][3]
text = runs["text"][3]
print("\nWhat is recorded")
checker.check("findings received, with the passage keys", len(meta["findings_received"]) == len(FINDINGS)
              and all(len(f["passage_keys"]) == len(FINDINGS[k]["passages"]) for k, f in enumerate(meta["findings_received"])))
checker.check("findings included and left out by the global limit (as the reference text says)",
              meta["findings_text"]["excluded_by_global_limit"]
              and len(meta["findings_text"]["included"]) + len(meta["findings_text"]["excluded_by_global_limit"]) == len(FINDINGS)
              and "left out for length" in REFERENCE["global_limit"]["findings_text"])
cut = [p for f in meta["findings_text"]["findings"] if f["included"] for p in f["parts"] if p["kind"] == "passage"]
checker.check("each passage: original size, shown size, truncated flag and limit 900",
              cut and all(p["limit"] == 900 for p in cut) and any(p["truncated"] for p in cut))
checker.check("the prompt hash is the hash of the user message actually sent",
              meta["prompt"]["user"]["sha256"] == ct.sha256(off_messages[1]["content"]))
checker.check("2 turns: the invalid answer (error type recorded) and the valid one",
              [t["turn"] for t in meta["turns"]] == [1, 2] and meta["turns"][0]["validation"]["error_type"]
              and meta["turns"][1]["validation"] == "valid")
checker.check("the 2nd turn received the correction message (3 + 1 messages)", len(meta["turns"][1]["messages"]) == 4)
checker.check("tokens: null with the reason (the client does not return them), never zero",
              all(t["usage"] is None and "call_llm_model" in t["usage_note"] for t in meta["turns"]))
checker.check("the outcome and the model settings are recorded", meta["outcome"]["next_step"] == off_result.next_step
              and meta["model_settings"]["temperature"] == 0)
checker.check("complete", meta["status"] == "complete" and meta["failures"] == [])

print("\nMetadata has no text; text mode has it")
meta_json = json.dumps(meta)
checker.check("metadata: no prompt, answer, finding or error text", INVALID not in meta_json and "Current incident." not in meta_json
              and '"text":' not in meta_json)
checker.check("text: the answers and the prompt are there", INVALID in json.dumps(text) and "Current incident." in json.dumps(text))

print("\nA failure in the capture changes nothing")
original = prompts.findings_text_trace
prompts.findings_text_trace = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    failed = run("metadata")
finally:
    prompts.findings_text_trace = original
checker.check("same result and messages", failed[0].model_dump() == off_result.model_dump() and json.dumps(failed[2]) == json.dumps(off_sent))
checker.check("the record says incomplete, with the failed stage and the error type only",
              failed[3]["status"] == "incomplete" and failed[3]["failures"] == [{"stage": "start", "error_type": "RuntimeError"}])

checker.finish()
