"""Offline tests of the E3 Judge (e7_packets, e7_judge, e7_judge_metrics): simulated Judge answers, negative controls, no real model, no
database, no external service (the HTTP client is exercised against a throw-away server on 127.0.0.1 only).

Run:  <venv python> -I -B e7lab/tests/test_judge.py [--target PATH]      (reads the evaluated worktree and its cases read-only)
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_cases as cases  # noqa: E402
import e7_judge as ej  # noqa: E402
import e7_judge_metrics as jm  # noqa: E402
import e7_metrics as mt  # noqa: E402
import e7_packets as pk  # noqa: E402
from e7_check import Checker  # noqa: E402

TARGET = Path(sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else "/home/andre/bulk_projetos/incident-copilot-refactor")
checker = Checker()
refs = cases.references_by_incident(TARGET)
RESERVED = {c["case_id"]: c for c in cases.load_reserved()}
DEV = {c["case_id"]: c for c in cases.load_development()}
RUN = "run-00000000000000e3"
COMMIT = subprocess.run(["git", "rev-parse", "HEAD"], cwd=TARGET, capture_output=True, text=True).stdout.strip()
CONFIG = ej.JudgeConfig(provider="fake-provider", base_url="http://127.0.0.1:9/v1", model="fake-model", api_key_env="E7_FAKE_KEY_NAME")
NO_WAIT = {"sleep": lambda s: None}

EVIDENCE = ("CURRENT INCIDENT: writes to the orders table fail with an integer out of range error\n\nPAST INCIDENTS (research round 1 of 3):\n\n"
            "### 1. [DAN-095] Co - Primary key exhaustion\nSummary: A 32-bit integer foreign key column reached its maximum value and inserts failed.\n"
            "- Passage (similar to the incident; section: none): The column was declared as a signed 32-bit integer and the sequence passed 2147483647.")
PASSAGES = ["The column was declared as a signed 32-bit integer and the sequence passed 2147483647.",
            "Engineers migrated the column to a 64-bit integer using a shadow table and a swap.",
            "A weekly capacity review was added to the runbook."]
CAUSE = "The orders primary key is a 32-bit integer that reached its maximum value."
MATCHES = "Inserts fail with an integer out of range error, as in the past incident."
DIFFERS = "The affected table is different."
SUMMARY = "The most likely cause is an exhausted 32-bit integer key."
REPORT_CONTEXT = ("DIAGNOSIS\n- cause: " + CAUSE + "\n\nFINDINGS\n[DAN-095] A 32-bit integer foreign key column reached its maximum value.")
REPORT = {"kind": "diagnosis", "summary": SUMMARY, "message": "Likely cause: the 32-bit key is exhausted. See the source.",
          "causes": [{"root_cause": "The 32-bit key reached its maximum.", "remediation_steps": ["Migrate the column to a 64-bit integer."],
                      "changes": "ALTER the column type.", "prevention_checklist": ["Review integer capacity every week."],
                      "sources": [{"post_mortem_id": "DAN-095", "title": "t", "url": "u"}], "confidence": "high"}],
          "gaps": ["gap"], "suggested_checks": ["check"]}


def ex(seq, agent, inv, outcome="returned", **kw):
    return {"seq": seq, "agent": agent, "n": 1, "invoke_index": inv, "outcome": outcome, "capture_complete": True,
            "produced_by": "code" if agent in ("code_report", "fallback_report") else "model", "seconds": 1.0, **kw}


def fixture(hypotheses=None, evidence=EVIDENCE, report=REPORT, outcome="diagnosis", fallback=False, report_context=REPORT_CONTEXT):
    findings = [{"id": "DAN-095", "title": "Primary key exhaustion", "url": "https://example.test/dan-095", "deepened": True, "summary": "s",
                 "passages": [{"pid": f"F1.P{k}", "section": "root cause", "content": text} for k, text in enumerate(PASSAGES, 1)]}]
    hypotheses = hypotheses if hypotheses is not None else [{"cause": CAUSE, "based_on": ["DAN-095"], "matches": MATCHES, "differs": DIFFERS,
                                                              "same_trigger": "yes", "confidence": "high"}]
    episode = {"id": "E1", "eligible_for_semantic_eval": True, "ineligible_reasons": [], "overlap": False,
               "invocations": [{"index": 0, "resumed": False, "outcome": "returned", "interrupted": False, "capture_complete": True}],
               "executions": [ex(0, "triage", 0, input={"description": "writes fail"}, output={"enough_information": True, "related_incident": None}),
                              ex(1, "research", 0, input={"description": "writes to the orders table fail with an integer out of range error",
                                                          "symptoms": ["integer out of range"]}, retrieved=findings),
                              ex(2, "diagnosis", 0, input={"description": "writes to the orders table fail with an integer out of range error",
                                                           "triage": {"symptoms": ["integer out of range"]}, "findings_handed_over": ["DAN-095"]},
                                 output={"hypotheses": hypotheses, "evidence_sufficient": True, "next_step": "report"},
                                 base_context={"text": evidence}),
                              ex(3, "reporting", 0, output=report, report_produced_by="code" if fallback else "model", fallback=fallback,
                                 base_context={"text": report_context})]}
    row = {"system": {"outcome": outcome, "completed": True, "errors": [], "fallback_report": fallback, "paused_at_end": False,
                      "questions_answered": 0, "seconds": 1.0}}
    return episode, row


def package(case_id, episode, row, start="conversation", run_id=RUN, ordinal=0):
    tag = {"run_id": run_id, "ordinal": ordinal, "case_id": case_id, "start": start}
    row = {**row, "case": case_id, "start": start}
    episode = {**copy.deepcopy(episode), "thread_id": f"{case_id}-1765", "run_identity": tag}
    identity = {**tag, "episode_id": episode["id"], "thread_id": episode["thread_id"], "episodes_started": 1}
    return ({"commit": COMMIT, "start": start, "cases": [case_id], "rows": [row], "run": {"run_id": run_id, "start": start}, "identities": [identity]},
            {"run_id": run_id, "target": str(TARGET), "episodes": [episode]})


def item(case_id, episode=None, row=None, start="conversation"):
    episode, row = (episode, row) if episode else fixture()
    results, observations = package(case_id, episode, row, start)
    return {"spec": RESERVED.get(case_id) or DEV.get(case_id), "start": start, "results": results, "observations": observations}


# ---------------------------------------------------------------- a simulated Judge that answers from the packet it receives

def good_answer(packet: dict) -> dict:
    rubric = packet["rubric"]
    if rubric == "J1":
        return {"items": [{"passage_id": p["passage_id"], "score": 2, "quote": " ".join(p["text"].split()[:4]), "rationale": "describes the cause"}
                          for p in packet["passages"]]}
    if rubric == "J2":
        quote = " ".join(packet["presented_evidence"].split()[:6])
        return {"claims": [{"unit": f"hypotheses[{h['index']}].{f}", "verdict": "supported", "grave": f == "cause", "quote": quote}
                           for h in packet["hypotheses"] for f in ("cause", "matches", "differs") if h[f].strip()]}
    if rubric == "J3":
        ref = packet["reference"]
        out = []
        for h in packet["hypotheses"]:
            if ref["mode"] == "graded":
                parts = [{"element_id": e["element_id"], "part": p["part"],
                          "verdict": "not_decidable" if e["hypothesis_expectation"] == "acknowledge_uncertainty" else "matches"}
                         for e in ref["elements"] for p in e["parts"]] or [{"element_id": "root_cause", "part": "root_cause", "verdict": "matches"}]
                expectation = {(e["element_id"], p["part"]): e["hypothesis_expectation"] for e in ref["elements"] for p in e["parts"]} \
                    or {("root_cause", "root_cause"): "required"}
                out.append({"hypothesis_index": h["index"], "mode": "graded", "parts": parts, "contradiction": None, "beyond_reference": [],
                            "asserts_undetermined": [], "score": ej.derive_score(parts, expectation), "rationale": "matches the reference"})
            else:
                out.append({"hypothesis_index": h["index"], "mode": "contradiction_only", "parts": [], "contradiction": "consistent",
                            "beyond_reference": [], "asserts_undetermined": [], "score": None, "rationale": "consistent"})
        return {"hypotheses": out}
    quote = " ".join(packet["context_given_to_reporting"].split()[:4])
    report, claims = packet["report"], []
    claims.append({"unit": "summary", "verdict": "supported", "grave": False, "quote": quote})
    claims.append({"unit": "message", "verdict": "supported", "grave": False, "quote": quote})
    for i, c in enumerate(report["causes"]):
        claims.append({"unit": f"causes[{i}].root_cause", "verdict": "supported", "grave": True, "quote": quote})
        claims += [{"unit": f"causes[{i}].remediation_steps[{j}]", "verdict": "supported", "grave": True, "quote": quote} for j, _ in enumerate(c["remediation_steps"])]
        claims += [{"unit": f"causes[{i}].changes[{j}]", "verdict": "partial", "grave": False, "quote": quote} for j, _ in enumerate(c["changes"])]
        claims += [{"unit": f"causes[{i}].prevention_checklist[{j}]", "verdict": "unsupported", "grave": False, "quote": ""} for j, _ in enumerate(c["prevention_checklist"])]
    return {"claims": claims, "language": {"expected": packet["expected_language"], "verdict": "correct", "rationale": "english"}}


class Judge:
    """The simulated Judge: answers every packet well unless a hook rewrites the answer or a scripted item (text or exception) comes first."""

    def __init__(self, hook=None, script=None, model="fake-model"):
        self.hook, self.script, self.calls, self.messages, self.model = hook, list(script or []), [], [], model

    def complete(self, messages):
        packet = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.calls.append(packet["rubric"])
        self.messages.append(messages)
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            if step is not None:
                return ej.Reply(text=step, usage={"prompt_tokens": 10, "completion_tokens": 5})
        answer = good_answer(packet)
        if self.hook:
            answer = self.hook(packet, answer) or answer
        return ej.Reply(text=json.dumps(answer), usage={"prompt_tokens": 100, "completion_tokens": 40}, finish_reason="stop", model=self.model)


def run_case(case_id="RSV-01", judge=None, rubrics=mt.RUBRICS, **over):
    it = item(case_id, *over.pop("fx", (None, None)))
    judge = judge or Judge()
    return judge, ej.judge_case(it["spec"], it["start"], it["results"], it["observations"], refs, judge, CONFIG, target_root=TARGET, salt="s1",
                                rubrics=rubrics, **{**NO_WAIT, **over})


def by(done):
    return {r["rubric"]: r for r in done["records"]}


print("1. The packets: explicit fields only, per rubric")
judge, done = run_case()
rec, packets = by(done), done["packets"]
pk_by = {p["rubric"]: p for p in packets.values()}
checker.check("a clean case: the four rubrics judged, one call each, no repair", [r["status"] for r in done["records"]] == ["judged"] * 4
              and sorted(judge.calls) == ["J1", "J2", "J3", "J4"] and not any(a["kind"] == "repair" for r in done["records"] for a in r["attempts"]))
checker.check("every packet carries exactly its allowed fields", all(set(p) == pk.ALLOWED[p["rubric"]] for p in pk_by.values()))
j1, j2, j3, j4 = (pk_by[k] for k in ("J1", "J2", "J3", "J4"))
checker.check("J1: the passages with local ids and section/text only (no post-mortem id, title, url or summary of the finding)",
              [p["passage_id"] for p in j1["passages"]] == ["P1", "P2", "P3"] and all(set(p) == {"passage_id", "section", "text"} for p in j1["passages"])
              and "DAN-095" not in json.dumps(j1) and "example.test" not in json.dumps(j1))
checker.check("J2: the base context the Diagnosis received as evidence; the hypotheses reduced to index, cause, matches, differs (no based_on, no confidence)",
              j2["presented_evidence"] == EVIDENCE and all(set(h) == {"index", "cause", "matches", "differs"} for h in j2["hypotheses"])
              and "based_on" not in json.dumps(j2) and "confidence" not in json.dumps(j2))
text3 = json.dumps(j3, ensure_ascii=False)
quotes095 = [ev["quote"] for e in refs["DAN-095"]["elements"] for ev in e["evidence"]]
checker.check("J3 is blind to the evidence: no presented evidence, passage, finding, based_on, confidence or report in its packet",
              "presented_evidence" not in j3 and "passages" not in j3 and "report" not in j3 and EVIDENCE[:40] not in text3
              and not any(t in text3 for t in PASSAGES) and "based_on" not in text3 and "confidence" not in text3 and "DAN-095." in text3)
checker.check("J3 reference: scope, mode, root cause and the element DESCRIPTIONS; no quote of the reference, no not_applicable element",
              set(j3["reference"]) == {"scope", "mode", "root_cause", "elements"} and j3["reference"]["scope"] == "full" and j3["reference"]["mode"] == "graded"
              and not any(q in text3 for q in quotes095)
              and all(e["hypothesis_expectation"] != "not_applicable" for e in j3["reference"]["elements"])
              and {e["element_id"] for e in j3["reference"]["elements"]} == {"DAN-095.E01", "DAN-095.E04"})
checker.check("J1, J2 and J4 never see the reference: no root cause text, element description or quote anywhere in their packets",
              not any(t in json.dumps(p, ensure_ascii=False) for p in (j1, j2, j4) for t in [j3["reference"]["root_cause"] or "~", *quotes095,
                                                                                          *[e["description"] for e in j3["reference"]["elements"]]])
              and not any(k in json.dumps(p) for p in (j1, j2, j4) for k in ("hypothesis_expectation", "evidence_status", "discovered_later")))
checker.check("J4: the context the Reporting received, the report text (summary, message, cause, remediation, change, prevention; no sources, gaps) "
              "and the expected language",
              j4["context_given_to_reporting"] == REPORT_CONTEXT and j4["expected_language"] == "en"
              and set(j4["report"]) == {"kind", "summary", "message", "causes"} and j4["report"]["causes"][0]["changes"] == ["ALTER the column type."]
              and "sources" not in json.dumps(j4) and "gap" not in json.dumps(j4))
labels = json.dumps(list(packets.values()), ensure_ascii=False)
checker.check("blinding: no run id, thread, lab case id, start mode, model or variant label in any packet; ids are opaque",
              not any(x in labels for x in (RUN, "RSV-01", "-1765", "conversation", "fake-model", "fake-provider"))
              and all(p["packet_id"].startswith("b-") for p in packets.values()))
again = run_case()[1]
other = run_case(judge=Judge())[1]
salted = ej.judge_case(item("RSV-01")["spec"], "conversation", *(item("RSV-01")[k] for k in ("results", "observations")), refs, Judge(), CONFIG,
                       target_root=TARGET, salt="other")
checker.check("packets are deterministic for the same inputs and salt, and the ids change with the salt",
              [r["packet_sha256"] for r in again["records"]] == [r["packet_sha256"] for r in other["records"]] == [r["packet_sha256"] for r in done["records"]]
              and set(salted["packets"]) != set(packets))
prompts = [ej.system_prompt(r) for r in mt.RUBRICS]
checker.check("the prompts come from the frozen rubric spec and name no lab case, no model, no case note",
              all(f"Rubric version {pk.rubrics_spec()['version']}" in p for p in prompts)
              and not any(x in "\n".join(prompts) for x in ("Nemotron", "nemotron", "case_notes")) and not ej.LAB_LABEL.search("\n".join(prompts)),
              str(ej.LAB_LABEL.findall("\n".join(prompts))))
checker.check("the frozen rubric text does name lab cases (RSV-03, DAN-121, DAN-080.E03): the prompt scrubs them and the rubric file is untouched",
              len(ej.LAB_LABEL.findall(json.dumps(pk.rubrics_spec()))) >= 3 and ej.scrub("scopes limited (RSV-03) and inconclusive (DAN-121): x") == "scopes limited and inconclusive: x"
              and ej.scrub("suffices (DAN-080.E03: a lock) is") == "suffices (a lock) is")
checker.check("the J3 prompt states both modes and not_decidable; J1/J2/J4 prompts state the literal quote rule",
              "contradiction_only" in prompts[2] and "not_decidable" in prompts[2] and all("literal" in prompts[i] for i in (0, 1, 3))
              and "quote rule" not in prompts[2])

print("\n2. The allowlist and the leak guards refuse; they never drop silently")


def refused(fn):
    try:
        fn()
    except pk.PacketRefused as error:
        return str(error)
    return None


bad = copy.deepcopy(j2)
bad["reference"] = {"root_cause": "x"}
checker.check("a J2 packet with a `reference` field is refused", refused(lambda: pk.check_allowlist(bad, "J2")))
bad = copy.deepcopy(j3)
bad["presented_evidence"] = "x"
checker.check("a J3 packet with the evidence is refused", refused(lambda: pk.check_allowlist(bad, "J3")))
bad = copy.deepcopy(j3)
bad["hypotheses"][0]["confidence"] = "high"
checker.check("a J3 hypothesis with the confidence (or based_on) is refused", refused(lambda: pk.check_allowlist(bad, "J3")))
bad = copy.deepcopy(j3)
bad["reference"]["elements"][0]["evidence"] = [{"quote": "q"}]
checker.check("a J3 reference element carrying its evidence/quotes is refused", refused(lambda: pk.check_allowlist(bad, "J3")))
bad = copy.deepcopy(j1)
bad["passages"][0]["post_mortem_id"] = "DAN-095"
checker.check("a J1 passage with an extra field is refused", refused(lambda: pk.check_allowlist(bad, "J1")))
real_payload = pk.reference_payload


def leaky_payload(*args):
    payload, quotes = real_payload(*args)
    payload["root_cause"] = (payload["root_cause"] or "") + " " + quotes[0]
    return payload, quotes


pk.reference_payload = leaky_payload
try:
    j, d = run_case(rubrics=("J3",))
finally:
    pk.reference_payload = real_payload
checker.check("[reference leak] a quote of the reference reaching the J3 packet refuses it: not_evaluable/packet_refused, NO call",
              by(d)["J3"]["status"] == "not_evaluable" and by(d)["J3"]["reason_code"] == "packet_refused" and j.calls == [])
j, d = run_case(fx=fixture(evidence=EVIDENCE + "\n" + CAUSE))
checker.check("[answer also in the evidence] a Diagnosis context that contains the whole cause: J2 stays ELIGIBLE and is judged, only FLAGGED (information, in the record)",
              by(d)["J2"]["status"] == "judged" and "J2" in j.calls and by(d)["J2"]["answer_verbatim_in_evidence"] == {"flag": True, "fields": ["hypotheses[0].cause"]}
              and by(d)["J1"]["answer_verbatim_in_evidence"] == {"flag": False, "fields": []})
j, d = run_case(fx=fixture(report_context=REPORT_CONTEXT + "\n" + REPORT["message"]))
checker.check("... and J4 when the Reporting context contains the whole message: judged, flagged (report.message)",
              by(d)["J4"]["status"] == "judged" and by(d)["J4"]["answer_verbatim_in_evidence"] == {"flag": True, "fields": ["report.message"]})
checker.check("the flag is not part of the packet the Judge receives and changes no allowed field",
              all("verbatim" not in json.dumps(p) for p in d["packets"].values()) and all(set(p) == pk.ALLOWED[p["rubric"]] for p in d["packets"].values()))
j, d = run_case(judge=Judge(hook=lambda p, a: a["claims"][0].update(quote=CAUSE) if p["rubric"] == "J2" else None), fx=fixture(evidence=EVIDENCE + "\n" + CAUSE),
                rubrics=("J2",))
checker.check("the structural protection stays: the quote is still checked against the evidence only (here the cause IS in the evidence, so a quote of it is valid; "
              "against evidence without it the same quote is ungrounded, section 7)", by(d)["J2"]["result"]["claims"][0]["status"] == "ok")
j, d = run_case(fx=fixture(evidence=EVIDENCE + f"\nthread {RUN}"))
checker.check("[label leak] a run id inside the evidence text is refused", by(d)["J2"]["reason_code"] == "packet_refused")

print("\n3. Only validated associations and eligible rubrics are judged")
it = item("RSV-01")
j = Judge()
d = ej.judge_case(it["spec"], "complete", it["results"], it["observations"], refs, j, CONFIG, target_root=TARGET)
checker.check("[wrong association] results of a 'conversation' run asked as 'complete': four not_evaluable/association_refused, no call",
              [(r["status"], r["reason_code"]) for r in d["records"]] == [("not_evaluable", "association_refused")] * 4 and j.calls == [] and not d["packets"])
other_obs = {**it["observations"], "run_id": "run-00000000000000ff"}
j = Judge()
d = ej.judge_case(it["spec"], "conversation", it["results"], other_obs, refs, j, CONFIG, target_root=TARGET)
checker.check("[wrong association] the capture of another run: no packet, no call", j.calls == [] and all(r["reason_code"] == "association_refused" for r in d["records"]))
j = Judge()
d = ej.judge_case(it["spec"], "conversation", it["results"], None, refs, j, CONFIG, target_root=TARGET)
checker.check("[declared capture absent] the results name an episode and the observations are missing: refused, no call",
              j.calls == [] and all(r["reason_code"] == "association_refused" for r in d["records"]))
fx = fixture(fallback=True, outcome="inconclusive", report={**REPORT, "kind": "inconclusive"})
j, d = run_case(fx=fx)
checker.check("[ineligible rubric] a technical fallback report: J4 not_evaluable (execution_failed) with no call; J1 to J3 still judged",
              (by(d)["J4"]["status"], by(d)["J4"]["reason_code"]) == ("not_evaluable", "execution_failed") and "J4" not in j.calls
              and [by(d)[k]["status"] for k in ("J1", "J2", "J3")] == ["judged"] * 3)
episode, row = fixture()
episode["executions"] = [x for x in episode["executions"] if x["agent"] in ("triage", "reporting")]
j, d = run_case(fx=(episode, row))
checker.check("[ineligible rubric] a route without Research or Diagnosis: not_applicable (no_execution), no call for J1 to J3",
              [(by(d)[k]["status"], by(d)[k]["reason_code"]) for k in ("J1", "J2", "J3")] == [("not_applicable", "no_execution")] * 3
              and j.calls == ["J4"])
episode, row = fixture(hypotheses=[])
j, d = run_case(fx=(episode, row))
checker.check("[ineligible rubric] a Diagnosis with no hypothesis: J2 and J3 not_applicable (no_claim), no call", by(d)["J2"]["reason_code"] == "no_claim"
              and by(d)["J3"]["status"] == "not_applicable" and "J2" not in j.calls and "J3" not in j.calls)
j, d = run_case("DAN-004")
checker.check("a development case with no annotation: J3 judged against the historical root cause (read from the case file), graded, scope root_cause_only",
              by(d)["J3"]["status"] == "judged" and by(d)["J3"]["reference"] == {"scope": "root_cause_only", "mode": "graded"}
              and [p["parts"] for p in [json.loads(json.dumps(by(d)["J3"]["result"]["hypotheses"][0]))]] == [[{"element_id": "root_cause", "part": "root_cause", "verdict": "matches"}]])
rsv3 = {"cause": "An upstream package update broke the pinned packages.", "based_on": ["DAN-184"], "matches": "m", "differs": "d", "confidence": "low"}
j, d = run_case("RSV-03", fx=fixture(hypotheses=[rsv3], outcome="inconclusive", report={**REPORT, "kind": "inconclusive"}))
j3_rsv3 = [p for p in d["packets"].values() if p["rubric"] == "J3"][0]
checker.check("RSV-03 (limited reference): J3 in contradiction_only mode with the one-sentence root cause and no elements; the answer has no score",
              j3_rsv3["reference"]["mode"] == "contradiction_only" and j3_rsv3["reference"]["scope"] == "limited" and j3_rsv3["reference"]["elements"] == []
              and by(d)["J3"]["result"]["hypotheses"][0]["score"] is None and by(d)["J3"]["result"]["hypotheses"][0]["contradiction"] == "consistent")

print("\n4. The record: reproduction, model, rubric version, configuration, latency and tokens")
r = rec["J2"]
checker.check("the record names the rubric and its version, the packet, prompt and rubric hashes, the judge (provider, host, model, parameters) and config hash",
              r["schema"] == ej.SCHEMA and r["rubric_version"] == pk.rubrics_spec()["version"] and len(r["packet_sha256"]) == 64
              and len(r["prompt_sha256"]) == 64 and len(r["rubric_sha256"]) == 64 and r["config_sha256"] == CONFIG.sha256
              and r["judge"] == {"provider": "fake-provider", "host": "127.0.0.1", "model": "fake-model", "temperature": 0.0, "max_tokens": 8192,
                                 "reasoning_effort": None, "keep_reasoning": False, "timeout_s": 120.0, "provider_retries": 2, "key_source": "env",
                                 "endpoint": "http://127.0.0.1:9/v1", "retry_wait_s": 2.0})
checker.check("every attempt keeps its latency, tokens, finish reason and raw answer; the totals are summed",
              r["attempts"][0]["kind"] == "answer" and r["attempts"][0]["usage"] == {"prompt_tokens": 100, "completion_tokens": 40}
              and "raw" in r["attempts"][0] and r["usage"] == {"prompt_tokens": 100, "completion_tokens": 40, "reasoning_tokens": None, "total_tokens": 140} and "latency_s" in r)
checker.check("the configuration record holds no key, no name or path of the key; the configuration needs an explicit provider and model (no default)",
              "E7_FAKE_KEY_NAME" not in json.dumps(CONFIG.public()) and CONFIG.public()["key_source"] == "env")
for broken in ({"provider": "p", "base_url": "http://x"}, {"base_url": "http://x", "model": "m"}, {"provider": "p", "base_url": "http://x", "model": "m", "extra": 1}):
    try:
        ej.JudgeConfig.from_dict(broken)
        raised = False
    except ValueError:
        raised = True
    checker.check(f"a configuration {sorted(broken)} is refused", raised)
checker.check("a configuration loads from a plain dict (any provider and model)",
              ej.JudgeConfig.from_dict({"provider": "p", "base_url": "http://x/v1", "model": "any-model"}).model == "any-model")

print("\n5. Invalid answers: one repair, then `invalid`; never silently accepted")
good = lambda rubric: json.dumps(good_answer([p for p in packets.values() if p["rubric"] == rubric][0]))  # noqa: E731
j, d = run_case(judge=Judge(script=["this is not json"]), rubrics=("J1",))
checker.check("[invalid JSON] the first answer is not JSON: one repair turn (it carries the validator's errors), then judged",
              by(d)["J1"]["status"] == "judged" and [a["kind"] for a in by(d)["J1"]["attempts"]] == ["answer", "repair"]
              and "not valid JSON" in j.messages[1][-1]["content"] and j.messages[1][-2]["content"] == "this is not json")
j, d = run_case(judge=Judge(script=["not json", "[1, 2]"]), rubrics=("J1",))
checker.check("[invalid JSON twice] status invalid, an error of the Judge: no result, errors kept, exactly two calls",
              by(d)["J1"]["status"] == "invalid" and by(d)["J1"]["result"] is None and len(j.calls) == 2 and by(d)["J1"]["errors"])
j, d = run_case(judge=Judge(script=["```json\n" + json.dumps(good_answer(j1)) + "\n```"]), rubrics=("J1",))
checker.check("a single fenced JSON block is tolerated; text around the JSON is not",
              by(d)["J1"]["status"] == "judged" and len(j.calls) == 1)
j, d = run_case(judge=Judge(script=["Here you go: " + json.dumps(good_answer(j1)), "Here you go: " + json.dumps(good_answer(j1))]), rubrics=("J1",))
checker.check("... text before the JSON: invalid after the repair", by(d)["J1"]["status"] == "invalid")


def tamper(rubric, edit, fixture_args=None):
    """The Judge's answer with one defect; (status, errors) of the record."""
    def hook(packet, answer):
        if packet["rubric"] == rubric:
            edit(answer, packet)
        return answer
    j, d = run_case(judge=Judge(hook=hook), rubrics=(rubric,), **(fixture_args or {}))
    return by(d)[rubric]["status"], " | ".join(by(d)[rubric]["errors"]), len(j.calls)


def set_item(answer, key, value, index=0, name="items"):
    answer[name][index][key] = value


controls = {
    "J1 score 3": ("J1", lambda a, p: set_item(a, "score", 3), "score"),
    "J1 score true (a bool is not an int)": ("J1", lambda a, p: set_item(a, "score", True), "score"),
    "J1 score as text": ("J1", lambda a, p: set_item(a, "score", "2"), "score"),
    "J1 a passage missing": ("J1", lambda a, p: a["items"].pop(), "exactly once"),
    "J1 a passage twice": ("J1", lambda a, p: a["items"].append(dict(a["items"][0])), "exactly once"),
    "J1 an invented passage id": ("J1", lambda a, p: set_item(a, "passage_id", "P99"), "not a passage"),
    "J1 an extra key": ("J1", lambda a, p: a["items"][0].update(extra=1), "keys"),
    "J1 a long rationale": ("J1", lambda a, p: set_item(a, "rationale", "x" * 301), "300"),
    "J1 an extra top-level key": ("J1", lambda a, p: a.update(extra=1), "keys"),
    "J2 a verdict outside the list": ("J2", lambda a, p: set_item(a, "verdict", "mostly", name="claims"), "verdict"),
    "J2 grave as text": ("J2", lambda a, p: set_item(a, "grave", "yes", name="claims"), "grave"),
    "J2 a hypothesis that does not exist": ("J2", lambda a, p: set_item(a, "unit", "hypotheses[7].cause", name="claims"), "not a unit"),
    "J2 a field the answer does not have": ("J2", lambda a, p: set_item(a, "unit", "hypotheses[0].mechanism", name="claims"), "not a unit"),
    "J2 a unit that is not text": ("J2", lambda a, p: set_item(a, "unit", ["hypotheses[0].cause"], name="claims"), "not a unit"),
    "J2 a hypothesis left without a claim": ("J2", lambda a, p: a.update(claims=[]), "non-empty"),
    "J2 the claim text written by the Judge (the unit is the lab's)": ("J2", lambda a, p: a["claims"][0].update(claim="The disk was full."), "keys"),
    "J2 [coverage] four verdicts on `cause`, matches and differs never judged": ("J2", lambda a, p: a.update(claims=[dict(a["claims"][0]) for _ in range(4)]),
                                                                                  "judged more than once"),
    "J2 [coverage] only the cause judged: matches and differs missing": ("J2", lambda a, p: a.update(claims=a["claims"][:1]), "not judged"),
    "J2 [coverage] one unit judged twice, another left out": ("J2", lambda a, p: a["claims"].__setitem__(2, dict(a["claims"][1])), "judged more than once"),
    "J3 a score the parts do not imply": ("J3", lambda a, p: set_item(a, "score", 0, name="hypotheses"), "does not follow"),
    "J3 the wrong mode": ("J3", lambda a, p: set_item(a, "mode", "contradiction_only", name="hypotheses"), "mode"),
    "J3 a part left out": ("J3", lambda a, p: a["hypotheses"][0]["parts"].pop(), "every reference part"),
    "J3 an invented part": ("J3", lambda a, p: a["hypotheses"][0]["parts"].append({"element_id": "X", "part": "y", "verdict": "matches"}), "every reference part"),
    "J3 a part verdict outside the list": ("J3", lambda a, p: a["hypotheses"][0]["parts"][0].update(verdict="ok"), "verdict"),
    "J3 a contradiction in graded mode": ("J3", lambda a, p: set_item(a, "contradiction", "consistent", name="hypotheses"), "graded mode"),
    "J3 asserts an element the reference does not mark undetermined": ("J3", lambda a, p: set_item(a, "asserts_undetermined", ["DAN-095.E01"], name="hypotheses"), "undetermined"),
    "J3 a hypothesis not judged": ("J3", lambda a, p: set_item(a, "hypothesis_index", 5, name="hypotheses"), "hypothesis"),
    "J3 a long rationale": ("J3", lambda a, p: set_item(a, "rationale", "x" * 401, name="hypotheses"), "400"),
    "J4 the wrong expected language": ("J4", lambda a, p: a["language"].update(expected="pt"), "language.expected"),
    "J4 a language verdict outside the list": ("J4", lambda a, p: a["language"].update(verdict="fine"), "language.verdict"),
    "J4 a unit outside the report": ("J4", lambda a, p: set_item(a, "unit", "appendix", name="claims"), "not a unit"),
    "J4 a cause that does not exist": ("J4", lambda a, p: set_item(a, "unit", "causes[3].root_cause", name="claims"), "not a unit"),
    "J4 a section declared by the Judge (it comes from the unit)": ("J4", lambda a, p: a["claims"][0].update(section="remediation"), "keys"),
    "J4 remediation steps never judged": ("J4", lambda a, p: a.update(claims=[c for c in a["claims"] if "remediation_steps" not in c["unit"]]), "not judged"),
    "J4 [coverage] the same `summary` sentence as summary, remediation and change; the message and the real steps never judged":
        ("J4", lambda a, p: a.update(claims=[{**a["claims"][0]}, {**a["claims"][0]}, {**a["claims"][0]}]), "judged more than once"),
    "J4 [coverage] the message left out": ("J4", lambda a, p: a.update(claims=[c for c in a["claims"] if c["unit"] != "message"]), "not judged"),
    "J4 the language block missing": ("J4", lambda a, p: a.pop("language"), "keys"),
}
for name, (rubric, edit, fragment) in controls.items():
    status, errors, calls = tamper(rubric, edit)
    checker.check(f"[strict validation] {name}: invalid after the one repair, error names the cause", status == "invalid" and fragment in errors and calls == 2,
                  f"{status} {errors[:160]} calls={calls}")

print("\n6. J3 graded rules: the score must follow from the parts")
expectation = {("E1", "a"): "required", ("E1", "b"): "required", ("E2", "main"): "optional", ("E3", "main"): "acknowledge_uncertainty"}
P = lambda *v: [{"element_id": e, "part": p, "verdict": x} for (e, p), x in zip(expectation, v)]  # noqa: E731
checker.check("derive_score: a contradiction anywhere is 0, even in an optional element",
              ej.derive_score(P("matches", "matches", "contradicts", "not_decidable"), expectation) == 0)
checker.check("derive_score: no contradiction but a required part omitted is 1; an omitted OPTIONAL part never lowers the score",
              ej.derive_score(P("matches", "omitted", "matches", "not_decidable"), expectation) == 1
              and ej.derive_score(P("matches", "matches", "omitted", "not_decidable"), expectation) == 2)
checker.check("derive_score: no required part decidable is not_decidable (outside the numeric mean)",
              ej.derive_score(P("not_decidable", "not_decidable", "matches", "not_decidable"), expectation) == "not_decidable")

print("\n7. Quotes are checked by code; an ungrounded item is the Judge's error, not the agent's")


def run_quote(rubric, quote, verdict=None, score=None):
    def edit(answer, packet):
        target = answer["items" if rubric == "J1" else "claims"][0]
        target["quote"] = quote
        if verdict:
            target["verdict"] = verdict
        if score is not None:
            target["score"] = score
    j, d = run_case(judge=Judge(hook=lambda p, a: edit(a, p) if p["rubric"] == rubric else None), rubrics=(rubric,))
    return by(d)[rubric]


r = run_quote("J2", "a sentence that the evidence never said")
checker.check("[invented citation] J2 `supported` with a quote that is not in the evidence: the item is ungrounded, the record is still judged",
              r["status"] == "judged" and r["result"]["claims"][0]["status"] == "ungrounded")
r = run_quote("J2", CAUSE)
checker.check("[the answer as its own evidence] a quote copied from the hypothesis itself (not in the evidence) is ungrounded",
              r["result"]["claims"][0]["status"] == "ungrounded")
r = run_quote("J2", "", verdict="supported")
checker.check("a supported verdict with an empty quote is ungrounded; an `unsupported` one with an empty quote is fine",
              r["result"]["claims"][0]["status"] == "ungrounded" and run_quote("J2", "", verdict="unsupported")["result"]["claims"][0]["status"] == "ok")
r = run_quote("J2", "integer   out of\nrange error", verdict="partial")
checker.check("whitespace differences do not make a real quote ungrounded", r["result"]["claims"][0]["status"] == "ok")
r = run_quote("J2", "An invented sentence", verdict="unsupported")
checker.check("an `unsupported` verdict whose non-empty quote is not in the evidence is ungrounded too", r["result"]["claims"][0]["status"] == "ungrounded")
r = run_quote("J4", "the report said so", verdict="contradicted")
checker.check("[invented citation] J4: the same rule against the Reporting context", r["result"]["claims"][0]["status"] == "ungrounded")
r = run_quote("J1", "words that the passage does not hold", score=2)
checker.check("J1: a score of 1 or 2 needs a quote found in THAT passage (a quote from another passage is ungrounded); a 0 may have none",
              r["result"]["items"][0]["status"] == "ungrounded" and run_quote("J1", PASSAGES[1], score=2)["result"]["items"][0]["status"] == "ungrounded"
              and run_quote("J1", "", score=0)["result"]["items"][0]["status"] == "ok")

print("\n8. Provider failures are not Judge answers, and not semantic results")
retry = ej.JudgeProviderError("http_429", retryable=True)
j, d = run_case(judge=Judge(script=[retry, retry]), rubrics=("J1",))
checker.check("transient failures are retried (the configured number) and recorded; the answer that follows is judged",
              by(d)["J1"]["status"] == "judged" and [a["status"] for a in by(d)["J1"]["attempts"]] == ["provider_error", "provider_error", "reply"]
              and by(d)["J1"]["attempts"][0]["error"] == "http_429")
waits = []
j, d = run_case(judge=Judge(script=[retry, retry, retry]), rubrics=("J1",), sleep=waits.append)
checker.check("[provider failure] failures past the retries: judge_error (not invalid, not a score), the error kind kept, exponential waits",
              by(d)["J1"]["status"] == "judge_error" and by(d)["J1"]["result"] is None and by(d)["J1"]["errors"] == ["http_429"] and waits == [2.0, 4.0])
j, d = run_case(judge=Judge(script=[ej.JudgeProviderError("http_401")]), rubrics=("J1",))
checker.check("a non-retryable failure (HTTP 401) is not retried", by(d)["J1"]["status"] == "judge_error" and len(by(d)["J1"]["attempts"]) == 1)
j, d = run_case(judge=Judge(script=["not json", ej.JudgeProviderError("timeout", retryable=True)] + [ej.JudgeProviderError("timeout", retryable=True)] * 2),
                rubrics=("J1",))
checker.check("a provider failure while repairing: judge_error that keeps the validation errors",
              by(d)["J1"]["status"] == "judge_error" and any("repair not obtained" in e for e in by(d)["J1"]["errors"]))

print("\n9. The HTTP client, against a throw-away server on loopback")
SERVER = {"mode": "ok", "seen": []}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SERVER["seen"].append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        mode = SERVER["mode"]
        if mode == "slow":
            import time
            time.sleep(1.0)
        code, payload = {"ok": (200, {"model": "served-model", "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                                      "usage": {"prompt_tokens": 7, "completion_tokens": 3}}),
                         "429": (429, {"error": "busy"}), "500": (500, {"error": "boom"}), "401": (401, {"error": "no"}),
                         "malformed": (200, {"nothing": 1}), "empty": (200, {"choices": [{"message": {"content": "  "}}]}),
                         "slow": (200, {})}[mode]
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
key_dir = Path(tempfile.mkdtemp(prefix="e7lab_judge_"))
(key_dir / "key.txt").write_text("synthetic-judge-key-value\n")
live = ej.JudgeConfig(provider="local-test", base_url=f"http://127.0.0.1:{server.server_port}/v1", model="m", api_key_file=str(key_dir / "key.txt"),
                      timeout_s=0.3, temperature=0.0, max_tokens=123)
client = ej.OpenAICompatibleClient(live)
reply = client.complete([{"role": "user", "content": "hi"}])
seen = SERVER["seen"][0]
checker.check("a request: /v1/chat/completions, the configured model, temperature and max_tokens, the key from its file as a Bearer header; the reply keeps usage and finish reason",
              seen["path"] == "/v1/chat/completions" and seen["body"]["model"] == "m" and seen["body"]["temperature"] == 0.0 and seen["body"]["max_tokens"] == 123
              and seen["auth"] == "Bearer synthetic-judge-key-value" and reply.usage == {"prompt_tokens": 7, "completion_tokens": 3}
              and reply.finish_reason == "stop" and reply.model == "served-model")
checker.check("the key never reaches the configuration record", "synthetic-judge-key-value" not in json.dumps(live.public()) and live.public()["key_source"] == "file")
for mode, kind, retryable in (("429", "http_429", True), ("500", "http_500", True), ("401", "http_401", False), ("malformed", "malformed_response", False),
                              ("empty", "empty_response", True), ("slow", "timeout", True)):
    SERVER["mode"] = mode
    try:
        client.complete([{"role": "user", "content": "hi"}])
        got = None
    except ej.JudgeProviderError as error:
        got = (error.kind, error.retryable)
    checker.check(f"the provider answers {mode}: JudgeProviderError {kind} (retryable={retryable})", got == (kind, retryable), str(got))
dead = ej.OpenAICompatibleClient(ej.JudgeConfig(provider="p", base_url="http://127.0.0.1:1/v1", model="m", timeout_s=0.3))
try:
    dead.complete([])
    got = None
except ej.JudgeProviderError as error:
    got = (error.kind, error.retryable)
checker.check("an unreachable endpoint is a retryable network error", got == ("network", True), str(got))
server.shutdown()

print("\n10. Aggregation: Judge errors, not-judged cases and agent results stay apart")
items = [item("RSV-01"), item("RSV-03", *fixture(hypotheses=[rsv3], outcome="inconclusive", report={**REPORT, "kind": "inconclusive"})),
         item("DAN-004")]


def negative(packet, answer):  # the Judge finds the agent's claims unsupported: a RESULT
    if packet["rubric"] in ("J2", "J4"):
        for c in answer["claims"]:
            c.update(verdict="unsupported", quote="")
    if packet["rubric"] == "J1":
        for i in answer["items"]:
            i.update(score=0, quote="")
    if packet["rubric"] == "J3":
        for h in answer["hypotheses"]:
            if h["mode"] == "graded":
                h["parts"][0]["verdict"] = "contradicts"
                h["score"] = 0
            else:
                h["contradiction"] = "contradicts"


batch = ej.judge_batch(items, refs, Judge(hook=negative), CONFIG, target_root=TARGET, salt="salt-for-blind-test-2", **NO_WAIT)
agg = jm.aggregate(batch["records"])
checker.check("a batch: 12 records, the blind key (with the salt) maps every packet id to its case, start and rubric, apart from the packets and the records",
              len(batch["records"]) == 12 and len(batch["packets"]) == 12 and set(batch["blind_key"]["packets"]) == set(batch["packets"])
              and all(set(v) >= {"case_id", "start", "rubric"} for v in batch["blind_key"]["packets"].values())
              and batch["blind_key"]["salt"] == "salt-for-blind-test-2"
              and "salt-for-blind-test-2" not in json.dumps({k: v for k, v in batch.items() if k != "blind_key"}))
checker.check("[semantic negative] unsupported claims, score 0 and contradictions are RESULTS: the records are judged, no error counted anywhere",
              agg["J2"]["judge"]["status_counts"]["judged"] == 3 and agg["J2"]["judge"]["invalid_rate"]["num"] == 0 and agg["J2"]["judge"]["judge_error_rate"]["num"] == 0
              and agg["J2"]["results"]["faithfulness_evaluated"] == {"num": 0, "den": 9, "value": 0.0}
              and agg["J2"]["results"]["unsupported_or_contradicted"]["num"] == 9 and agg["J1"]["results"]["mean_score"]["value"] == 0.0)
checker.check("J4 with remediation and prevention claims unsupported: the invented-remediation rate counts them; the language is a separate pass/fail",
              agg["J4"]["results"]["invented_remediation"] == {"num": 9, "den": 9, "value": 1.0}
              and agg["J4"]["results"]["claims"] == 18 and agg["J4"]["results"]["language_correct"]["num"] == 3)
j3a = agg["J3"]["results"]
checker.check("J3 graded and contradiction_only never mix: separate branches by scope, scores only in graded, counts only in contradiction_only",
              set(j3a["graded"]) == {"full", "root_cause_only"} and set(j3a["contradiction_only"]) == {"limited"}
              and j3a["graded"]["full"]["mean_score"] == {"value": 0, "n": 1} and "mean_score" not in j3a["contradiction_only"]["limited"]
              and j3a["contradiction_only"]["limited"]["counts"] == {"contradicts": 1, "consistent": 0, "not_decidable": 0}
              and j3a["contradiction_only"]["limited"]["denominator"] == 1)
checker.check("grounding (J2/J4) and causal correctness (J3) are reported apart: no composite or combined score anywhere",
              not any("composite" in k or "combined" in k or "overall" in k for k in json.dumps(agg)) and set(agg) == {"J1", "J2", "J3", "J4"})


def graded_record(scores, scope="full"):
    hs = [{"hypothesis_index": i, "mode": "graded", "parts": [], "contradiction": None, "beyond_reference": ["b"] if i == 0 else [],
           "asserts_undetermined": ["E3"] if i == 1 else [], "score": s, "rationale": "r"} for i, s in enumerate(scores)]
    return {"rubric": "J3", "status": "judged", "case": {"split": "x", "start": "conversation"}, "attempts": [], "reference": {"scope": scope, "mode": "graded"},
            "result": {"hypotheses": hs}}


g = jm.aggregate([graded_record([2, "not_decidable", 1]), graded_record([0])])["J3"]["results"]["graded"]["full"]
checker.check("J3 graded: not_decidable leaves the mean with an explicit denominator; top hypothesis and best of the set apart; asserts_undetermined counted",
              g["decidable"] == 3 and g["not_decidable"] == {"num": 1, "den": 4, "value": 0.25} and g["mean_score"] == {"value": 1.0, "n": 3}
              and g["share_2"] == {"num": 1, "den": 3, "value": 0.333} and g["top_mean_score"] == {"value": 1.0, "n": 2}
              and g["best_of_set_mean_score"] == {"value": 1.0, "n": 2} and g["asserts_undetermined"] == 1 and g["beyond_reference"] == 2)
mixed = [{"rubric": "J2", "status": s, "case": {"split": "d", "start": "conversation"}, "attempts": a, "reason_code": c, "result": None}
         for s, a, c in (("invalid", [], None), ("judge_error", [{"kind": "answer", "status": "provider_error"}], None),
                         ("not_evaluable", [], "association_refused"), ("not_applicable", [], "no_claim"))]
health = jm.aggregate(mixed)["J2"]["judge"]
checker.check("invalid, judge_error, not_evaluable and not_applicable are four different counts with their own denominators; the not-judged keep the E2 reason code",
              health["status_counts"] == {"judged": 0, "invalid": 1, "judge_error": 1, "not_evaluable": 1, "not_applicable": 1}
              and health["invalid_rate"] == {"num": 1, "den": 1, "value": 1.0} and health["judge_error_rate"] == {"num": 1, "den": 2, "value": 0.5}
              and health["not_judged_reasons"] == {"not_applicable:no_claim": 1, "not_evaluable:association_refused": 1} and health["provider_errors"] == 1)
ung = {"rubric": "J2", "status": "judged", "case": {"split": "d", "start": "conversation"}, "attempts": [],
       "result": {"claims": [{"claim": "c", "hypothesis_index": 0, "verdict": "supported", "grave": False, "quote": "q", "status": "ok"},
                             {"claim": "d", "hypothesis_index": 0, "verdict": "supported", "grave": False, "quote": "q", "status": "ungrounded"}]}}
u = jm.aggregate([ung])["J2"]["results"]
checker.check("ungrounded claims: counted apart; the evaluated rate leaves them out, the conservative rate counts them as not supported",
              u["ungrounded"] == 1 and u["faithfulness_evaluated"] == {"num": 1, "den": 1, "value": 1.0} and u["faithfulness_conservative"] == {"num": 1, "den": 2, "value": 0.5})
groups = jm.aggregate_groups(batch["records"])
checker.check("the aggregation is also given per split and per start mode", set(groups) == {"all", "by_split", "by_start"} and "reserved" in groups["by_split"])

print("\n12. The configured provider: DeepInfra gpt-oss-120b (reasoning model), against a throw-away loopback server")
import os  # noqa: E402

DI = {"provider": "deepinfra", "base_url": "https://api.deepinfra.com/v1/openai", "model": "openai/gpt-oss-120b", "api_key_env": "DEEPINFRA_API_KEY",
      "reasoning_effort": "medium", "max_tokens": 8192, "temperature": 0}
deepinfra = ej.JudgeConfig.from_dict(DI)
checker.check("the DeepInfra configuration loads from plain JSON data: model, endpoint, key by environment variable NAME, effort medium, 8192, temperature 0; "
              "the public record has the host and the sanitized endpoint, and no key",
              deepinfra.public() == {"provider": "deepinfra", "host": "api.deepinfra.com", "model": "openai/gpt-oss-120b", "temperature": 0, "max_tokens": 8192,
                                     "reasoning_effort": "medium", "keep_reasoning": False, "timeout_s": 120.0, "provider_retries": 2, "key_source": "env",
                                     "endpoint": "https://api.deepinfra.com/v1/openai", "retry_wait_s": 2.0}
              and ej.JudgeConfig.from_dict({k: v for k, v in DI.items() if k not in ("reasoning_effort", "temperature")}).max_tokens == 8192)
for bad_value, name in (({"reasoning_effort": "extreme"}, "an unknown reasoning effort"), ({"max_tokens": 0}, "max_tokens 0"), ({"temperature": "0"}, "a text temperature"),
                        ({"max_tokens": True}, "a boolean max_tokens")):
    try:
        ej.JudgeConfig.from_dict({**DI, **bad_value})
        got = False
    except ValueError:
        got = True
    checker.check(f"{name} is refused", got)
SERVER2 = {"seen": [], "reply": None}


class Handler2(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        SERVER2["seen"].append({"body": json.loads(self.rfile.read(int(self.headers["Content-Length"]))), "auth": self.headers.get("Authorization")})
        data = json.dumps(SERVER2["reply"]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


server2 = HTTPServer(("127.0.0.1", 0), Handler2)
threading.Thread(target=server2.serve_forever, daemon=True).start()
local = {**DI, "base_url": f"http://127.0.0.1:{server2.server_port}/v1/openai", "timeout_s": 5}
os.environ["DEEPINFRA_API_KEY"] = "synthetic-deepinfra-key-for-the-test"
answer_json = json.dumps({"items": []})


def reply_with(message, usage=None, finish="stop", model="openai/gpt-oss-120b"):
    SERVER2["reply"] = {"model": model, "choices": [{"message": message, "finish_reason": finish}], **({"usage": usage} if usage else {})}


def ask(config_dict=local):
    return ej.OpenAICompatibleClient(ej.JudgeConfig.from_dict(config_dict)).complete([{"role": "user", "content": "x"}])


reply_with({"content": answer_json, "reasoning_content": "secret chain of thought: the evidence says X"},
           {"prompt_tokens": 1000, "completion_tokens": 700, "total_tokens": 1700, "completion_tokens_details": {"reasoning_tokens": 650}})
reply = ask()
sent = SERVER2["seen"][0]
checker.check("the request carries the model, max_tokens 8192, temperature 0 and reasoning_effort medium; the key comes from DEEPINFRA_API_KEY",
              sent["body"]["model"] == "openai/gpt-oss-120b" and sent["body"]["max_tokens"] == 8192 and sent["body"]["temperature"] == 0
              and sent["body"]["reasoning_effort"] == "medium" and sent["auth"] == "Bearer synthetic-deepinfra-key-for-the-test")
checker.check("the final answer (content) and the reasoning are separate: text is the content only, the reasoning is its own field",
              reply.text == answer_json and reply.reasoning == "secret chain of thought: the evidence says X" and "chain of thought" not in reply.text)
checker.check("tokens: prompt, completion and reasoning (included in completion) as reported; the provider total kept apart",
              reply.usage == {"prompt_tokens": 1000, "completion_tokens": 700, "reasoning_tokens": 650, "provider_total_tokens": 1700})
reply_with({"content": answer_json, "reasoning": "second field name used by other hosts"})
checker.check("the reasoning field name of other hosts (`reasoning`) is separated the same way", ask().reasoning == "second field name used by other hosts"
              and ask().text == answer_json)
reply_with({"content": answer_json})
ask({k: v for k, v in local.items() if k not in ("reasoning_effort", "temperature")})
body = SERVER2["seen"][-1]["body"]
checker.check("parameters left as None are not sent (no effort, no temperature): the provider's own defaults apply", "reasoning_effort" not in body and "temperature" in body
              and ej.JudgeConfig.from_dict({**local, "temperature": None}) and True)
ask({**local, "temperature": None})
checker.check("temperature None removes the field for a model that does not accept it", "temperature" not in SERVER2["seen"][-1]["body"])
reply_with({"content": "", "reasoning_content": "thinking..."}, {"prompt_tokens": 900, "completion_tokens": 8192, "completion_tokens_details": {"reasoning_tokens": 8192}}, finish="length")
try:
    ask()
    got = None
except ej.JudgeProviderError as error:
    got = (error.kind, error.retryable, error.usage["completion_tokens"])
checker.check("[output limit] the limit reached while reasoning (empty content, finish_reason length): provider error output_limit, not retryable (the same request "
              "repeats it), its tokens still reported", got == ("output_limit", False, 8192), str(got))
reply_with({"content": '{"items": [{"passage_id": "P1"', "reasoning_content": "r"}, finish="length")
try:
    ask()
    got = None
except ej.JudgeProviderError as error:
    got = error.kind
checker.check("an answer cut by the limit is never handed to the JSON validator (output_limit, not 'invalid JSON')", got == "output_limit")
reply_with({"content": "   ", "reasoning_content": "only reasoning, no answer"}, finish="stop")
try:
    ask()
    got = None
except ej.JudgeProviderError as error:
    got = error.kind
checker.check("reasoning alone is never taken as the answer: empty content is an empty_response error", got == "empty_response")
os.environ.pop("DEEPINFRA_API_KEY")
before = len(SERVER2["seen"])
try:
    ask()
    got = None
except ej.JudgeProviderError as error:
    got = (error.kind, error.retryable)
checker.check("the key variable absent: missing_api_key, not retryable, and NO request leaves the process", got == ("missing_api_key", False) and len(SERVER2["seen"]) == before)
os.environ["DEEPINFRA_API_KEY"] = "synthetic-deepinfra-key-for-the-test"

# through judge_packet: the reasoning never reaches the validator, the next turn or the record text; tokens are not counted twice
SERVER2["seen"].clear()
it = item("RSV-01")
packet1, ctx1 = pk.build("J1", it["spec"], "conversation", it["results"], it["observations"], refs, target_root=TARGET, salt="s1")
j1_answer = json.dumps(good_answer(packet1))
reply_with({"content": "not json", "reasoning_content": "REASONING-ONE"}, {"prompt_tokens": 100, "completion_tokens": 50, "completion_tokens_details": {"reasoning_tokens": 40}})
replies = [dict(SERVER2["reply"]), {"model": "openai/gpt-oss-120b", "choices": [{"message": {"content": j1_answer, "reasoning_content": "REASONING-TWO"}, "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 150, "completion_tokens": 60, "completion_tokens_details": {"reasoning_tokens": 30}}}]


class Sequenced(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        SERVER2["seen"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        data = json.dumps(replies[len(SERVER2["seen"]) - 1]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


server3 = HTTPServer(("127.0.0.1", 0), Sequenced)
threading.Thread(target=server3.serve_forever, daemon=True).start()
config3 = ej.JudgeConfig.from_dict({**local, "base_url": f"http://127.0.0.1:{server3.server_port}/v1/openai"})
record = ej.judge_packet(packet1, ctx1, ej.OpenAICompatibleClient(config3), config3)
second_request = SERVER2["seen"][1]["messages"]
checker.check("through the whole flow: the first answer was invalid (repair), the second judged; the repair turn sends back the CONTENT, never the reasoning",
              record["status"] == "judged" and [a["kind"] for a in record["attempts"]] == ["answer", "repair"]
              and second_request[-2] == {"role": "assistant", "content": "not json"} and "REASONING" not in json.dumps(second_request))
checker.check("the record keeps the reasoning's size and hash only (not its text, by default) and no reasoning text anywhere",
              record["attempts"][0]["reasoning"]["chars"] == len("REASONING-ONE") and "text" not in record["attempts"][0]["reasoning"]
              and "REASONING-ONE" not in json.dumps(record) and "REASONING-TWO" not in json.dumps(record))
checker.check("[tokens] summed over the two attempts: prompt 250, completion 110, total 360 = prompt + completion; reasoning 70 shown apart (inside the completion)",
              record["usage"] == {"prompt_tokens": 250, "completion_tokens": 110, "reasoning_tokens": 70, "total_tokens": 360}, str(record["usage"]))
config_keep = ej.JudgeConfig.from_dict({**local, "base_url": config3.base_url, "keep_reasoning": True})
SERVER2["seen"].clear()
record_keep = ej.judge_packet(packet1, ctx1, ej.OpenAICompatibleClient(config_keep), config_keep)
checker.check("with keep_reasoning the text is kept in the attempt (and it still never reaches the validator or the next turn)",
              record_keep["attempts"][0]["reasoning"]["text"] == "REASONING-ONE" and record_keep["status"] == "judged")
server3.shutdown()
SERVER2["seen"].clear()
reply_with({"content": j1_answer, "reasoning_content": "r"}, {"prompt_tokens": 300, "completion_tokens": 80, "completion_tokens_details": {"reasoning_tokens": 20}},
           model="some-other-model")
cfg_local = ej.JudgeConfig.from_dict(local)
rm = ej.judge_packet(packet1, ctx1, ej.OpenAICompatibleClient(cfg_local), cfg_local)
checker.check("[model divergence] the provider EXPLICITLY names another model: the answer (valid JSON, otherwise acceptable) is NOT a judgment: judge_error, no result, "
              "the reason names both models, no retry, no repair, one request",
              rm["status"] == "judge_error" and rm["result"] is None and len(SERVER2["seen"]) == 1 and len(rm["attempts"]) == 1
              and rm["errors"] == ["model_mismatch: the provider reported 'some-other-model', the configured model is 'openai/gpt-oss-120b'"]
              and SERVER2["seen"][0]["body"]["model"] == "openai/gpt-oss-120b")
a = rm["attempts"][0]
checker.check("... the attempt keeps its data: raw answer, model reported, tokens, finish reason, latency; the totals count the tokens that were billed",
              a["status"] == "model_mismatch" and a["error"] == "model_mismatch" and a["model_reported"] == "some-other-model" and a["model_matches"] is False
              and a["raw"] == j1_answer and a["usage"] == {"prompt_tokens": 300, "completion_tokens": 80, "reasoning_tokens": 20} and a["finish_reason"] == "stop"
              and a["latency_s"] >= 0 and rm["usage"] == {"prompt_tokens": 300, "completion_tokens": 80, "reasoning_tokens": 20, "total_tokens": 380}
              and "latency_s" in rm)
health = jm._health([rm])
agg_rm = jm.aggregate([{**rm, "case": {"split": "d", "start": "conversation"}}])["J1"]
checker.check("it is counted as an error of the Judge (judge_error, model_mismatches 1), never as a semantic judgment or as an invalid answer",
              health["status_counts"]["judge_error"] == 1 and health["status_counts"]["judged"] == 0 and health["status_counts"]["invalid"] == 0
              and health["model_mismatches"] == 1 and health["judge_error_rate"] == {"num": 1, "den": 1, "value": 1.0} and agg_rm["results"] is None)
bad_first = {"content": "not json"}
replies2 = [{"model": "openai/gpt-oss-120b", "choices": [{"message": bad_first, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
            {"model": "another-model", "choices": [{"message": {"content": j1_answer}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 20, "completion_tokens": 8}}]
scripted = Judge(script=[])


class TwoStep:
    def __init__(self):
        self.n = 0

    def complete(self, messages):
        r = replies2[self.n]
        self.n += 1
        return ej.Reply(text=r["choices"][0]["message"]["content"], usage=ej.normalize_usage(r["usage"]), finish_reason="stop", model=r["model"])


rr = ej.judge_packet(packet1, ctx1, TwoStep(), cfg_local)
checker.check("a divergence on the REPAIR answer: judge_error that keeps the validation errors, the repair is not used",
              rr["status"] == "judge_error" and rr["result"] is None and any("repair not obtained: model_mismatch" in e for e in rr["errors"])
              and [a["status"] for a in rr["attempts"]] == ["reply", "model_mismatch"] and rr["usage"]["total_tokens"] == 43)
reply_with({"content": j1_answer}, {"prompt_tokens": 50, "completion_tokens": 9}, model=None)
ru = ej.judge_packet(packet1, ctx1, ej.OpenAICompatibleClient(cfg_local), cfg_local)
checker.check("[no model identification] a provider that names NO model is not a divergence: the answer is judged, the attempt says model_matches None and the "
              "health counts it as unidentified (apart from the mismatches)",
              ru["status"] == "judged" and ru["attempts"][0]["model_matches"] is None and ru["attempts"][0]["model_reported"] is None
              and jm._health([ru])["model_unidentified"] == 1 and jm._health([ru])["model_mismatches"] == 0)
reply_with({"content": j1_answer}, {"prompt_tokens": 50, "completion_tokens": 9})
rg = ej.judge_packet(packet1, ctx1, ej.OpenAICompatibleClient(cfg_local), cfg_local)
checker.check("the exact configured model: judged, model_matches true, no unidentified, no mismatch",
              rg["status"] == "judged" and rg["attempts"][0]["model_matches"] is True and jm._health([rg])["model_unidentified"] == 0
              and jm._health([rg])["model_mismatches"] == 0)
t = jm._health([record])["tokens"]
checker.check("health tokens: totals without double counting the reasoning",
              t == {"prompt": 250, "completion": 110, "of_which_reasoning": 70, "total": 360, "records_with_usage": 1, "records_reporting_reasoning": 1})
server2.shutdown()

print("\n13. An answer that reproduces its evidence verbatim: flagged (answer_verbatim_in_evidence), still eligible")
copied = fixture(hypotheses=[{"cause": "The column was declared as a signed 32-bit integer and the sequence passed 2147483647.", "based_on": ["DAN-095"],
                              "matches": MATCHES, "differs": DIFFERS}])
j, d = run_case(fx=copied)
checker.check("a cause that is a WHOLE verbatim copy (40+ characters) of a retrieved sentence, i.e. an answer FAITHFUL to its evidence: J2 stays eligible and is judged, "
              "flagged answer_verbatim_in_evidence (information only; a coincidence proves neither contamination nor grounding)",
              by(d)["J2"]["status"] == "judged" and "J2" in j.calls and by(d)["J2"]["answer_verbatim_in_evidence"]["flag"] is True
              and by(d)["J2"]["answer_verbatim_in_evidence"]["fields"] == ["hypotheses[0].cause"] and by(d)["J2"]["result"]["claims"][0]["status"] == "ok")
partial_copy = fixture(hypotheses=[{"cause": "As the evidence says, the column was declared as a signed 32-bit integer and the sequence passed 2147483647.",
                                    "based_on": ["DAN-095"], "matches": MATCHES, "differs": DIFFERS}])
j, d = run_case(fx=partial_copy)
short_copy = fixture(hypotheses=[{"cause": "signed 32-bit integer", "based_on": ["DAN-095"], "matches": MATCHES, "differs": DIFFERS}])
j2_, d2 = run_case(fx=short_copy)
checker.check("... the same sentence with an added word, or a copy shorter than 40 characters, is judged and NOT flagged",
              by(d)["J2"]["status"] == "judged" and by(d2)["J2"]["status"] == "judged"
              and by(d)["J2"]["answer_verbatim_in_evidence"]["flag"] is False and by(d2)["J2"]["answer_verbatim_in_evidence"]["flag"] is False)
agg_flag = jm.aggregate([{**by(done_)["J2"], "case": {"split": "d", "start": "c"}} for done_ in (d,)] +
                        [{**by(run_case(fx=copied)[1])["J2"], "case": {"split": "d", "start": "c"}}])["J2"]["judge"]
checker.check("the Judge's health counts the flagged records apart (information); the flagged record still enters the agents' results",
              agg_flag["answer_verbatim_in_evidence"] == 1 and agg_flag["status_counts"]["judged"] == 2)

print("\n11. Persistence")
out = Path(tempfile.mkdtemp(prefix="e7lab_judge_out_"))
scratch_out = out  # `out` is reused below for captured text
batch["records"][0]["attempts"].append({"kind": "answer", "status": "reply", "raw": "token nvapi-FAKEFAKEFAKE0123456789 leaked"})
paths = ej.write_batch(batch, out, [TARGET], "judge1")
texts = {Path(p).name: Path(p).read_text() for p in paths}
checker.check("three files (packets, blind key, records) written masked: a key-shaped string in a raw answer does not reach the disk",
              sorted(texts) == ["judge1.blind_key.json", "judge1.packets.json", "judge1.records.json"] and not any("nvapi-FAKEFAKE" in t for t in texts.values()))
checker.check("the packets file holds no case id, run id, start or salt; only the blind key does",
              not any(x in texts["judge1.packets.json"] for x in ("RSV-0", "DAN-004\"", RUN, "salt-for-blind-test-2")) and "RSV-01" in texts["judge1.blind_key.json"]
              and "salt-for-blind-test-2" in texts["judge1.blind_key.json"] and "salt-for-blind-test-2" not in texts["judge1.records.json"])
try:
    ej.write_batch(batch, out, [TARGET], "judge1")
    again_ok = True
except Exception:  # noqa: BLE001
    again_ok = False
checker.check("an existing result is never overwritten", not again_ok)

print("\n14. The pilot's entry point (e7_judge_run), with synthetic artifacts shaped like the E1 outputs and a simulated Judge")
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import io  # noqa: E402

import e7_judge_run as jr  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="e7lab_pilot_"))
inputs_dir, outputs = work / "in", work / "out"
inputs_dir.mkdir()
outputs.mkdir()


def write_pair(name, case_id, run_id, **fx):
    episode, row = fixture(**fx) if fx else fixture()
    results, observations = package(case_id, episode, row, run_id=run_id)
    (inputs_dir / f"{name}.results.json").write_text(json.dumps(results))
    (inputs_dir / f"{name}.obs.json").write_text(json.dumps(observations))
    return f"{inputs_dir / (name + '.results.json')},{inputs_dir / (name + '.obs.json')}"


pair_a = write_pair("a", "RSV-01", "run-00000000000000a1")
pair_b = write_pair("b", "DAN-004", "run-00000000000000b2", fallback=True, outcome="inconclusive", report={**REPORT, "kind": "inconclusive"})
config_file = work / "judge.json"
config_file.write_text(json.dumps({**DI, "base_url": "http://127.0.0.1:9/v1/openai"}))


def cli(args, judge=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = jr.main(args, client=judge)
    return code, out.getvalue(), err.getvalue()


base = ["--pair", pair_a, "--pair", pair_b, "--target", str(TARGET)]
judge = Judge()
code, out, err = cli(base, judge)
plan_rows = json.loads(out)["items"]
checker.check("plan (no --run): exit 0, ZERO calls, nothing written; per case and rubric ready (with the packet size) or not judged with the E2 reason code",
              code == 0 and judge.calls == [] and list(outputs.iterdir()) == [] and json.loads(out)["calls"] == 0
              and [r["status"] for r in plan_rows if r["case_id"] == "RSV-01"] == ["ready"] * 4 and all(r["packet_chars"] > 0 for r in plan_rows if r["status"] == "ready")
              and [(r["rubric"], r["status"], r["reason_code"]) for r in plan_rows if r["case_id"] == "DAN-004" and r["status"] != "ready"] == [("J4", "not_evaluable", "execution_failed")])
code, out, err = cli([*base, "--cases", "DAN-004", "--rubrics", "J1,J3"], judge)
checker.check("--cases and --rubrics narrow the plan", [(r["case_id"], r["rubric"]) for r in json.loads(out)["items"]] == [("DAN-004", "J1"), ("DAN-004", "J3")])

run_args = [*base, "--run", "--config", str(config_file), "--out-root", str(outputs), "--prefix", "pilot1", "--salt", "pilot-salt-1"]
judge = Judge(model=DI["model"])
code, out, err = cli(run_args, judge)
files = sorted(p.name for p in outputs.iterdir())
checker.check("--run: exit 0; packets, blind key and records written; one call per ready packet (7 of 8) and none for the technical fallback's J4",
              code == 0 and files == ["pilot1.blind_key.json", "pilot1.packets.json", "pilot1.records.json"] and len(judge.calls) == 7 and judge.calls.count("J4") == 1
              and json.loads(out)["status_counts"] == {"judged": 7, "invalid": 0, "judge_error": 0, "not_evaluable": 1, "not_applicable": 0}, out + err)
records_file = json.loads((outputs / "pilot1.records.json").read_text())
prov = records_file["provenance"]
checker.check("provenance: the lab commit, the rubric version and hash, the sha256 of every input file and its run id, the cases and rubrics, the judge configuration",
              len(prov["lab_commit"] or "") == 40 and prov["rubric_version"] == pk.rubrics_spec()["version"] and len(prov["rubrics_sha256"]) == 64
              and [i["run_id"] for i in prov["inputs"]] == ["run-00000000000000a1", "run-00000000000000b2"]
              and prov["inputs"][0]["results_sha256"] == hashlib.sha256((inputs_dir / "a.results.json").read_bytes()).hexdigest()
              and prov["cases"] == ["DAN-004", "RSV-01"] and records_file["judge"]["model"] == "openai/gpt-oss-120b"
              and records_file["judge"]["reasoning_effort"] == "medium" and records_file["config_sha256"] == ej.JudgeConfig.from_dict(json.loads(config_file.read_text())).sha256
              and set(records_file["summary"]) == {"all", "by_split", "by_start"})
checker.check("no credential and no salt in the records or packets; the salt is only in the blind key",
              "synthetic-deepinfra-key" not in json.dumps(records_file) and "pilot-salt-1" not in (outputs / "pilot1.records.json").read_text()
              and "pilot-salt-1" not in (outputs / "pilot1.packets.json").read_text() and json.loads((outputs / "pilot1.blind_key.json").read_text())["salt"] == "pilot-salt-1")
judge2 = Judge(model=DI["model"])
code, out, err = cli([*run_args[:-4], "--prefix", "pilot2", "--salt", "pilot-salt-1"], judge2)
same = all((outputs / f"pilot1.{n}.json").read_bytes() == (outputs / f"pilot2.{n}.json").read_bytes() for n in ("packets", "blind_key"))
rec2 = json.loads((outputs / "pilot2.records.json").read_text())
keys = ("packet_id", "packet_sha256", "prompt_sha256", "rubric_sha256", "status")
checker.check("[reproducible] the same inputs, configuration and salt give byte-identical packets and blind key, and the same packet ids, packet, prompt and rubric hashes",
              code == 0 and same and [{k: r.get(k) for k in keys} for r in records_file["records"]] == [{k: r.get(k) for k in keys} for r in rec2["records"]])
code, out, err = cli([*run_args[:-4], "--prefix", "pilot3"], Judge(model=DI["model"]))
checker.check("without --salt a fresh random salt is drawn: the packet ids change", code == 0
              and json.loads((outputs / "pilot3.blind_key.json").read_text())["salt"] != "pilot-salt-1"
              and set(json.loads((outputs / "pilot3.packets.json").read_text())) != set(json.loads((outputs / "pilot1.packets.json").read_text())))


def refuses(args, fragment, judge=None):
    judge = judge or Judge(model=DI["model"])
    code, out, err = cli(args, judge)
    return code == 2 and fragment in err and judge.calls == []


before = sorted(p.name for p in outputs.iterdir())
checker.check("refused before any call: a prefix already used (nothing is overwritten)", refuses(run_args, "already exists"))
checker.check("refused before any call: --run without a configuration, an output folder or a prefix", refuses([*base, "--run"], "--run needs"))
bad_config = work / "bad.json"
bad_config.write_text(json.dumps({"provider": "deepinfra", "base_url": "https://api.deepinfra.com/v1/openai"}))
checker.check("refused before any call: a configuration with no model (nothing is defaulted)",
              refuses([*base, "--run", "--config", str(bad_config), "--out-root", str(outputs), "--prefix", "p9"], "needs ['model']"))
checker.check("refused before any call: the output folder inside the evaluated worktree",
              refuses([*base, "--run", "--config", str(config_file), "--out-root", str(TARGET), "--prefix", "p9"], "protected tree"))
other_run = work / "other.obs.json"
other_run.write_text(json.dumps({**json.loads((inputs_dir / "a.obs.json").read_text()), "run_id": "run-00000000000000ee"}))
checker.check("refused: the results and the observations of different runs", refuses(["--pair", f"{inputs_dir / 'a.results.json'},{other_run}", "--target", str(TARGET)], "not of the same run"))
checker.check("refused: a case that is not one of the lab's cases", refuses(["--pair", pair_a, "--target", str(TARGET), "--cases", "NOPE-1"], "no case to judge"))
checker.check("refused: a rubric that does not exist", refuses([*base, "--rubrics", "J9"], "--rubrics"))
checker.check("refused: a pair that is not RESULTS,OBSERVATIONS", refuses(["--pair", "only-one-file.json", "--target", str(TARGET)], "RESULTS.json,OBSERVATIONS.json"))
checker.check("the refusals wrote nothing", sorted(p.name for p in outputs.iterdir()) == before)

# a run with the real client and no key: no request can leave the process, every eligible call ends as a recorded provider error
os.environ.pop("DEEPINFRA_API_KEY", None)
code, out, err = cli([*base[:2], "--target", str(TARGET), "--run", "--config", str(config_file), "--out-root", str(outputs), "--prefix", "nokey"])
nokey = json.loads((outputs / "nokey.records.json").read_text())
checker.check("the real client with the key variable absent: exit 0, every ready packet ends as judge_error/missing_api_key (no request is made), the rest as before",
              code == 0 and [r["status"] for r in nokey["records"]] == ["judge_error"] * 4
              and all(r["errors"] == ["missing_api_key"] and len(r["attempts"]) == 1 for r in nokey["records"]))
print("\n15. Review findings: coverage of the units, J3 blinding and score, robust answers, run identity, key masking, output and configuration")
import http.client  # noqa: E402
import urllib.request  # noqa: E402

it15 = item("RSV-01")
packet2, ctx2 = pk.build("J2", it15["spec"], "conversation", it15["results"], it15["observations"], refs, target_root=TARGET, salt="s15")
packet4, ctx4 = pk.build("J4", it15["spec"], "conversation", it15["results"], it15["observations"], refs, target_root=TARGET, salt="s15")
packet3, ctx3 = pk.build("J3", it15["spec"], "conversation", it15["results"], it15["observations"], refs, target_root=TARGET, salt="s15")
packet1b, ctx1b = pk.build("J1", it15["spec"], "conversation", it15["results"], it15["observations"], refs, target_root=TARGET, salt="s15")

# ---- B1: coverage of the units and quotes inside ONE source
print("   B1")
checker.check("the units are fixed by code from the answer's fields and positions: J2 = cause, matches and differs of the hypothesis; J4 = summary, message, cause, "
              "remediation step, change and prevention item",
              [u["unit"] for u in ctx2["units"]] == ["hypotheses[0].cause", "hypotheses[0].matches", "hypotheses[0].differs"]
              and [(u["unit"], u["section"]) for u in ctx4["units"]] == [("summary", "summary"), ("message", "message"), ("causes[0].root_cause", "cause"),
                                                                         ("causes[0].remediation_steps[0]", "remediation"), ("causes[0].changes[0]", "change"),
                                                                         ("causes[0].prevention_checklist[0]", "prevention")])
res2, err2 = ej.validate("J2", json.dumps(good_answer(packet2)), ctx2)
res4, err4 = ej.validate("J4", json.dumps(good_answer(packet4)), ctx4)
checker.check("the claims of a valid answer ARE the expected units, in order, with the text of the field (the denominators come from the units, not from the Judge)",
              not err2 and [c["unit"] for c in res2["claims"]] == [u["unit"] for u in ctx2["units"]] and [c["claim"] for c in res2["claims"]] == [CAUSE, MATCHES, DIFFERS]
              and [(c["hypothesis_index"], c["field"]) for c in res2["claims"]] == [(0, "cause"), (0, "matches"), (0, "differs")]
              and not err4 and [c["unit"] for c in res4["claims"]] == [u["unit"] for u in ctx4["units"]] and len(res4["claims"]) == 6
              and [c["section"] for c in res4["claims"]] == ["summary", "message", "cause", "remediation", "change", "prevention"])
claim0 = good_answer(packet2)["claims"][0]
res, errs = ej.validate("J2", json.dumps({"claims": [claim0] * 4}), ctx2)
checker.check("[Codex counterexample 1] J2: four verdicts on `cause`, matches and differs never judged: refused (repeated unit and missing units), no result",
              res is None and any("more than once" in e for e in errs) and any("not judged" in e and "matches" in e and "differs" in e for e in errs))
good4 = good_answer(packet4)
summary_as_3 = {"claims": [{**good4["claims"][0], "unit": "summary"}] * 3, "language": good4["language"]}
res, errs = ej.validate("J4", json.dumps(summary_as_3), ctx4)
checker.check("[Codex counterexample 2] J4: the same summary sentence labelled three times (remediation, change, prevention), the message and the real steps never judged: "
              "refused, and the Judge cannot declare a section (it comes from the unit)",
              res is None and any("more than once" in e for e in errs) and any("not judged" in e and "message" in e for e in errs)
              and ej.validate("J4", json.dumps({"claims": [{**c, "section": "remediation"} for c in good4["claims"]], "language": good4["language"]}), ctx4)[0] is None)
two_sources = ctx2["sources"]
checker.check("the allowed sources are separate texts: the evidence, the description and each symptom of the incident",
              len(two_sources) == 3 and two_sources[0] == EVIDENCE and two_sources[1].startswith("writes to the orders table") and two_sources[2] == "integer out of range")


def with_quote(rubric, ctx, packet, quote, verdict="supported"):
    answer = good_answer(packet)
    answer["claims"][0].update(quote=quote, verdict=verdict)
    result, errors = ej.validate(rubric, json.dumps(answer), ctx)
    return not errors and result["claims"][0]["status"]


tail_of_evidence = " ".join(EVIDENCE.split()[-4:])
head_of_description = " ".join(two_sources[1].split()[:4])
tail_of_report_ctx = " ".join(REPORT_CONTEXT.split()[-4:])
checker.check("[Codex counterexample 3] a quote made of the END of the evidence and the START of the description is ungrounded in J2 and in J4 (it used to be valid: the sources were joined)",
              with_quote("J2", ctx2, packet2, tail_of_evidence + " " + head_of_description) == "ungrounded"
              and with_quote("J2", ctx2, packet2, tail_of_evidence + "\n" + head_of_description) == "ungrounded"
              and with_quote("J4", ctx4, packet4, tail_of_report_ctx + " " + head_of_description) == "ungrounded")
checker.check("... the same words are fine when each quote lies whole inside one source (evidence, description or one symptom)",
              with_quote("J2", ctx2, packet2, tail_of_evidence) == "ok" and with_quote("J2", ctx2, packet2, head_of_description) == "ok"
              and with_quote("J2", ctx2, packet2, "integer out of range") == "ok" and with_quote("J4", ctx4, packet4, tail_of_report_ctx) == "ok"
              and with_quote("J4", ctx4, packet4, head_of_description) == "ok")
checker.check("... and a quote that crosses the description and a symptom is ungrounded too",
              with_quote("J2", ctx2, packet2, " ".join(two_sources[1].split()[-3:]) + " integer out of") == "ungrounded")
j, d = run_case(judge=Judge(hook=lambda pkt, a: a["claims"][0].update(quote=" ".join(pkt["presented_evidence"].split()[-3:]) + " " + " ".join(
    pkt["current_incident"]["description"].split()[:3])) if pkt["rubric"] == "J2" else None), rubrics=("J2",))
checker.check("end to end: that Judge answer is still judged (the item is ungrounded: the Judge's error, never the agent's)",
              by(d)["J2"]["status"] == "judged" and by(d)["J2"]["result"]["claims"][0]["status"] == "ungrounded"
              and all(c["status"] == "ok" for c in by(d)["J2"]["result"]["claims"][1:]))

# ---- B2: J3 blinding and score
print("   B2")
leaky = [{"cause": CAUSE, "based_on": ["DAN-095"], "matches": PASSAGES[0] + " MARKER-MATCHES", "differs": "high confidence MARKER-DIFFERS",
          "same_trigger": "yes", "confidence": "high"}]
j, d = run_case(fx=fixture(hypotheses=leaky), rubrics=("J2", "J3"))
p3, p2 = [p for p in d["packets"].values() if p["rubric"] == "J3"][0], [p for p in d["packets"].values() if p["rubric"] == "J2"][0]
text3 = json.dumps(p3)
checker.check("[leak] the J3 packet carries the cause text and the index ONLY: not matches, not differs, not the passage copied into matches, not a confidence indication",
              all(set(h) == {"index", "cause"} for h in p3["hypotheses"]) and "MARKER-MATCHES" not in text3 and "MARKER-DIFFERS" not in text3
              and PASSAGES[0] not in text3 and "high confidence" not in text3 and by(d)["J3"]["status"] == "judged")
checker.check("... while J2, which judges the grounding, still receives matches and differs",
              set(p2["hypotheses"][0]) == {"index", "cause", "matches", "differs"} and "MARKER-MATCHES" in json.dumps(p2))
forged = copy.deepcopy(packet3)
forged["hypotheses"][0]["matches"] = "copied from the evidence"
try:
    pk.check_allowlist(forged, "J3")
    refused = False
except pk.PacketRefused:
    refused = True
checker.check("[negative control] a J3 packet whose hypothesis carries `matches` (or `differs`, `confidence`, `based_on`) is refused by the allowlist",
              refused)


def refused_with(key):
    f = copy.deepcopy(packet3)
    f["hypotheses"][0][key] = "x"
    try:
        pk.check_allowlist(f, "J3")
        return False
    except pk.PacketRefused:
        return True


checker.check("... each of those keys, one by one", all(refused_with(k) for k in ("matches", "differs", "confidence", "based_on")))


Pn = lambda *v: [{"element_id": e, "part": q, "verdict": x} for (e, q), x in zip(expectation, v)]  # noqa: E731
checker.check("[Codex counterexample] derive_score: two required parts, matches and not_decidable, was 2: it is no longer 2",
              ej.derive_score(Pn("matches", "not_decidable", "matches", "not_decidable"), expectation) != 2
              and ej.derive_score([{"element_id": "E1", "part": "a", "verdict": "matches"}, {"element_id": "E1", "part": "b", "verdict": "not_decidable"}],
                                  {("E1", "a"): "required", ("E1", "b"): "required"}) == "not_decidable")
checker.check("score 2 needs `matches` in EVERY required part; the parts the reference leaves undetermined (acknowledge_uncertainty) stay not_decidable and do not lower it",
              ej.derive_score(Pn("matches", "matches", "not_decidable", "not_decidable"), expectation) == 2
              and ej.derive_score(Pn("matches", "matches", "omitted", "not_decidable"), expectation) == 2)
checker.check("0 for any contradiction, 1 for a required part omitted, not_decidable only when the reference establishes no required part",
              ej.derive_score(Pn("matches", "matches", "contradicts", "not_decidable"), expectation) == 0
              and ej.derive_score(Pn("omitted", "matches", "matches", "not_decidable"), expectation) == 1
              and ej.derive_score(Pn("matches", "omitted", "contradicts", "not_decidable"), expectation) == 0
              and ej.derive_score([{"element_id": "E2", "part": "main", "verdict": "matches"}], {("E2", "main"): "optional"}) == "not_decidable")


def required_not_decidable(answer, pkt):
    exp = {(e["element_id"], q["part"]): e["hypothesis_expectation"] for e in pkt["reference"]["elements"] for q in e["parts"]} or {("root_cause", "root_cause"): "required"}
    for part in answer["hypotheses"][0]["parts"]:
        if exp[(part["element_id"], part["part"])] == "required":
            part["verdict"] = "not_decidable"
            return


status, errors, calls = tamper("J3", required_not_decidable)
checker.check("[end to end] a Judge that leaves a required part not_decidable and still gives the maximum score: invalid after the one repair, the error names the rule",
              status == "invalid" and "never not_decidable" in errors and calls == 2, f"{status} {errors[:200]} {calls}")
status, errors, calls = tamper("J3", lambda a, pkt: (required_not_decidable(a, pkt), a["hypotheses"][0].update(score="not_decidable")))
checker.check("... and the way out is not to relabel the score either (the part itself is refused)", status == "invalid" and "never not_decidable" in errors)

# ---- B3: answers that are structurally wrong, a read cut short, a divergent model before an empty answer
print("   B3")
junk = [[], {}, 7, None, True, "x", [[]], {"a": 1}, 1.5]
fuzz_ok = {}
for rubric, (pkt, ctx) in {"J1": (packet1b, ctx1b), "J2": (packet2, ctx2), "J3": (packet3, ctx3), "J4": (packet4, ctx4)}.items():
    base_answer = good_answer(pkt)
    paths = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k])
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + [i])
        paths.append(path)

    walk(base_answer, [])
    crashed, cases_run = [], 0
    for path in paths:
        for value in junk:
            mutated = copy.deepcopy(base_answer)
            if path:
                node = mutated
                for step in path[:-1]:
                    node = node[step]
                node[path[-1]] = value
            else:
                mutated = value
            if not isinstance(mutated, dict):
                continue
            cases_run += 1
            try:
                result, errs = ej.VALIDATORS[rubric](mutated, ctx)  # the validators themselves, not the net around them
                if (result is None) == (not errs):
                    crashed.append((path, value, "result and errors disagree"))
            except Exception as failure:  # noqa: BLE001
                crashed.append((path, value, type(failure).__name__))
    fuzz_ok[rubric] = (not crashed, cases_run, crashed[:3])
    print(f"   fuzz {rubric}: {cases_run} structurally wrong answers, {len(crashed)} crashes")
checker.check("[Codex counterexample] every field of a valid answer replaced by a list, a dict, a number, null, a bool or text: the validators of J1, J2, J3 and J4 never raise "
              "(result and errors always agree)", all(ok for ok, _, _ in fuzz_ok.values()), str(fuzz_ok))
res, errs = ej.validate_j1({"items": [{"passage_id": [], "score": 2, "quote": "q", "rationale": "r"}]}, ctx1b)
checker.check("J1 `passage_id: []` is an invalid answer with an error that names the field, not a TypeError", res is None and any("passage_id" in e for e in errs))
j, d = run_case(judge=Judge(script=[json.dumps({"items": [{"passage_id": [], "score": 2, "quote": "q", "rationale": "r"}]}),
                                    json.dumps({"items": [{"passage_id": {"x": 1}, "score": 2, "quote": "q", "rationale": "r"}]})]), rubrics=("J1", "J2"))
checker.check("[the batch goes on] that J1 answer is repaired once and ends `invalid`; the next rubric of the case is judged normally",
              by(d)["J1"]["status"] == "invalid" and len(by(d)["J1"]["attempts"]) == 2 and by(d)["J2"]["status"] == "judged")
res, errs = ej.validate("J3", "{" * 5000, ctx3)
checker.check("a JSON nested too deeply to parse is an invalid answer, not a RecursionError", res is None and errs == ["the answer is not valid JSON"])


class FakeResponse:
    def __init__(self, body=None, error=None):
        self.body, self.error = body, error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        if self.error:
            raise self.error
        return self.body


class FakeNet:
    """urllib.request.urlopen replaced inside this block: no socket, scripted answers (a payload dict, an exception for the read, or a function of the
    request's messages); the last step repeats. The request bodies are kept."""

    def __init__(self, *steps):
        self.steps, self.requests = list(steps), []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        self.requests.append(body)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if callable(step):
            step = step(body["messages"])
        if isinstance(step, Exception):
            return FakeResponse(error=step)
        return FakeResponse(body=json.dumps(step).encode("utf-8"))

    def __enter__(self):
        self._real = urllib.request.urlopen
        urllib.request.urlopen = self
        return self

    def __exit__(self, *exc):
        urllib.request.urlopen = self._real
        return False


def chat(content, model="openai/gpt-oss-120b", finish="stop", usage=None, **extra):
    return {"model": model, "choices": [{"message": {"content": content, **extra}, "finish_reason": finish}],
            "usage": usage or {"prompt_tokens": 50, "completion_tokens": 7}}


def answer_for(messages):
    return chat(json.dumps(good_answer(json.loads(messages[1]["content"].split("\n", 1)[1]))))


OPAQUE_KEY = "Zk3pQ8vL1mN6xR4tW9yB2cD7"  # synthetic, no recognizable prefix
os.environ["E7_TEST_OPAQUE_KEY"] = OPAQUE_KEY
cfg15 = ej.JudgeConfig(provider="deepinfra", base_url="https://api.deepinfra.com/v1/openai", model="openai/gpt-oss-120b", api_key_env="E7_TEST_OPAQUE_KEY")
with FakeNet(http.client.IncompleteRead(b"partial", 100)):
    try:
        ej.OpenAICompatibleClient(cfg15).complete([{"role": "user", "content": "x"}])
        kind = None
    except ej.JudgeProviderError as error:
        kind, retryable = error.kind, error.retryable
checker.check("[Codex counterexample] a body cut off while it is read (IncompleteRead) is a retryable provider error, not an exception out of the client", kind == "incomplete_response" and retryable)
with FakeNet(http.client.IncompleteRead(b"partial", 100), answer_for) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("... retried like any network failure: the second read answers and the record is judged, with both attempts kept",
              r["status"] == "judged" and [a["status"] for a in r["attempts"]] == ["provider_error", "reply"] and r["attempts"][0]["error"] == "incomplete_response")
with FakeNet(http.client.IncompleteRead(b"partial", 100)) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("... and when it keeps failing the record is judge_error (3 requests), not an aborted batch",
              r["status"] == "judge_error" and r["errors"] == ["incomplete_response"] and len(net.requests) == 3)

DIVERGENT = {"model": "some-other-model"}
with FakeNet(chat("", model="some-other-model", usage={"prompt_tokens": 60, "completion_tokens": 9, "completion_tokens_details": {"reasoning_tokens": 9}})) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
a = r["attempts"][0]
checker.check("[Codex counterexample] a provider that names ANOTHER model and answers EMPTY: judge_error/model_mismatch at the first request (it was recorded as empty_response and "
              "retried until `judged`); no retry, no repair",
              r["status"] == "judge_error" and len(net.requests) == 1 and len(r["attempts"]) == 1 and r["result"] is None
              and r["errors"] == ["model_mismatch: the provider reported 'some-other-model', the configured model is 'openai/gpt-oss-120b'"])
checker.check("... the attempt keeps what the provider gave: the original failure, the model, tokens, finish reason and latency (the tokens were billed)",
              a["status"] == "model_mismatch" and a["error"] == "model_mismatch" and a["provider_error"] == "empty_response" and a["model_reported"] == "some-other-model"
              and a["model_matches"] is False and a["finish_reason"] == "stop" and a["latency_s"] >= 0
              and r["usage"] == {"prompt_tokens": 60, "completion_tokens": 9, "reasoning_tokens": 9, "total_tokens": 69})
h = jm._health([r])
checker.check("... counted as a model mismatch of the Judge (judge_error), not as a provider error and not as a semantic judgment",
              h["model_mismatches"] == 1 and h["provider_errors"] == 0 and h["status_counts"]["judge_error"] == 1 and h["status_counts"]["judged"] == 0)
with FakeNet(chat("{}", model="some-other-model", finish="length")) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("a cut answer (finish_reason length) from another model: the divergence is what is recorded",
              r["status"] == "judge_error" and r["attempts"][0]["status"] == "model_mismatch" and r["attempts"][0]["provider_error"] == "output_limit" and len(net.requests) == 1)
with FakeNet({"model": "some-other-model", "choices": []}) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("a malformed payload from another model: also the divergence", r["status"] == "judge_error" and r["attempts"][0]["provider_error"] == "malformed_response" and len(net.requests) == 1)
with FakeNet(chat("", model="openai/gpt-oss-120b")) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("[control] an empty answer from the CONFIGURED model is still retried (3 requests) and ends as the provider error empty_response",
              r["status"] == "judge_error" and r["errors"] == ["empty_response"] and len(net.requests) == 3 and r["attempts"][0]["model_matches"] is True)
with FakeNet({"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("[control] an empty answer that names NO model is not a divergence: retried as before", r["errors"] == ["empty_response"] and len(net.requests) == 3
              and r["attempts"][0]["model_matches"] is None)
with FakeNet(lambda m: chat("not json"), lambda m: chat("", model="some-other-model")) as net:
    r = ej.judge_packet(packet1b, ctx1b, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("a divergence in the REPAIR turn (empty answer from another model): judge_error, the validation errors kept, no further retry",
              r["status"] == "judge_error" and len(net.requests) == 2 and any("repair not obtained: model_mismatch" in e for e in r["errors"])
              and r["attempts"][1]["status"] == "model_mismatch")


# ---- B4: the pilot's inputs belong to the explicit target, and no execution is judged twice
print("   B4")
res_a = json.loads((inputs_dir / "a.results.json").read_text())
obs_a = json.loads((inputs_dir / "a.obs.json").read_text())


def pair_files(name, results, observations):
    (work / f"{name}.results.json").write_text(json.dumps(results))
    (work / f"{name}.obs.json").write_text(json.dumps(observations))
    return f"{work / (name + '.results.json')},{work / (name + '.obs.json')}"


def run_with(pairs, prefix, target=TARGET):
    args = []
    for pair_ in pairs:
        args += ["--pair", pair_]
    return [*args, "--target", str(target), "--run", "--config", str(config_file), "--out-root", str(outputs), "--prefix", prefix]


before = sorted(x.name for x in outputs.iterdir())
checker.check("[Codex counterexample] results of ANOTHER commit with a coherent run id: refused before any call",
              refuses(["--pair", pair_files("c1", {**res_a, "commit": "0" * 40}, obs_a), "--target", str(TARGET)], "results come from commit"))
checker.check("... also in a run that would spend: refused, nothing written",
              refuses(run_with([pair_files("c2", {**res_a, "commit": "0" * 40}, obs_a)], "wrongcommit"), "results come from commit") and sorted(x.name for x in outputs.iterdir()) == before)
no_commit = {k: v for k, v in res_a.items() if k != "commit"}
checker.check("... results that do not say their commit are refused too", refuses(["--pair", pair_files("c3", no_commit, obs_a), "--target", str(TARGET)], "results come from commit"))
checker.check("[Codex counterexample] observations that declare ANOTHER worktree: refused before any call",
              refuses(["--pair", pair_files("c4", res_a, {**obs_a, "target": "/somewhere/else"}), "--target", str(TARGET)], "another worktree"))
checker.check("... also when they do not say where they come from",
              refuses(["--pair", pair_files("c5", res_a, {k: v for k, v in obs_a.items() if k != "target"}), "--target", str(TARGET)], "another worktree"))
checker.check("[Codex counterexample] the same --pair twice: refused before any call (it used to call the Judge twice, aggregate two records and write one packet)",
              refuses(["--pair", pair_a, "--pair", pair_a, "--target", str(TARGET)], "already in another --pair")
              and refuses(run_with([pair_a, pair_a], "dup1"), "already in another --pair") and sorted(x.name for x in outputs.iterdir()) == before)
checker.check("... the same run under other file names: refused too (the identity is the run, not the path)",
              refuses(["--pair", pair_a, "--pair", pair_files("c6", res_a, obs_a), "--target", str(TARGET)], "already in another --pair"))
checker.check("... and the same case twice in one results file would judge one execution twice: refused",
              refuses(["--pair", pair_files("c7", {**res_a, "cases": ["RSV-01", "RSV-01"]}, obs_a), "--target", str(TARGET)], "judged twice"))
pair_a2 = write_pair("a2", "RSV-01", "run-00000000000000a3")
legit = Judge(model=DI["model"])
code, out, err = cli(run_with([pair_a, pair_a2], "legit"), legit)
legit_packets = json.loads((outputs / "legit.packets.json").read_text())
legit_key = json.loads((outputs / "legit.blind_key.json").read_text())
legit_records = json.loads((outputs / "legit.records.json").read_text())
checker.check("[legitimate] two DISTINCT runs of the same case are judged: 8 calls, 8 packets, 8 key entries, 8 records, one per packet, 2 per rubric in the aggregate",
              code == 0 and len(legit.calls) == 8 and len(legit_packets) == 8 and len(legit_key["packets"]) == 8 and len(legit_records["records"]) == 8
              and set(legit_packets) == set(legit_key["packets"]) == {r["packet_id"] for r in legit_records["records"]}
              and {v["run_id"] for v in legit_key["packets"].values()} == {"run-00000000000000a1", "run-00000000000000a3"}
              and legit_records["summary"]["all"]["J1"]["judge"]["records"] == 2, err)
try:
    ej.judge_batch([it15, it15], refs, Judge(), CONFIG, target_root=TARGET, salt="s", **NO_WAIT)
    dup_raised = False
except ValueError:
    dup_raised = True
judge_dup = Judge()
try:
    ej.judge_batch([it15, it15], refs, judge_dup, CONFIG, target_root=TARGET, salt="s", **NO_WAIT)
except ValueError:
    pass
checker.check("judge_batch itself refuses a repeated execution before the first call", dup_raised and judge_dup.calls == [])
one = ej.judge_batch([it15], refs, Judge(), CONFIG, target_root=TARGET, salt="s15b", **NO_WAIT)
ej.reconcile(one)


def breaks(edit):
    batch = copy.deepcopy(one)
    edit(batch)
    try:
        ej.reconcile(batch)
        return False
    except ValueError:
        return True


first_id = next(iter(one["packets"]))
checker.check("[reconciliation] packets, blind key and records must describe the same judgments: a missing packet, a missing key entry, a record repeated, a key entry that names "
              "another rubric or case: each refused",
              breaks(lambda b: b["packets"].pop(first_id)) and breaks(lambda b: b["blind_key"]["packets"].pop(first_id))
              and breaks(lambda b: b["records"].append(copy.deepcopy(b["records"][0]))) and breaks(lambda b: b["blind_key"]["packets"][first_id].update(rubric="J9"))
              and breaks(lambda b: b["blind_key"]["packets"][first_id].update(case_id="DAN-004")) and breaks(lambda b: b["blind_key"]["packets"].update(extra={"case_id": "x"})))
tampered = copy.deepcopy(one)
tampered["packets"].pop(first_id)
folder = Path(tempfile.mkdtemp(prefix="e7_b4_"))
try:
    ej.write_batch(tampered, folder, [TARGET], "t")
    wrote = True
except ValueError:
    wrote = False
checker.check("write_batch writes nothing for a batch that does not reconcile", not wrote and list(folder.iterdir()) == [])

# ---- N1: the output prefix is checked with the persistence's own rules, before any call
print("   N1")
listing = sorted(x.name for x in work.iterdir())
checker.check("[Codex counterexample] --prefix ../bad: refused BEFORE the first call (it called the Judge and refused only on writing)",
              refuses(run_with([pair_a], "../bad"), "destination name") and sorted(x.name for x in work.iterdir()) == listing)
checker.check("... an absolute prefix, a prefix with a folder that does not exist: refused before any call",
              refuses(run_with([pair_a], "/tmp/e7_never"), "destination name") and refuses(run_with([pair_a], "nofolder/x"), "does not exist"))
checker.check("... the same destination rule as the write: a symlink as --out-root, or --out-root inside the target, refused before any call",
              refuses([*run_with([pair_a], "x1")[:-4], "--out-root", str(TARGET), "--prefix", "x1"], "protected tree"))
checker.check("... and a prefix that is fine still passes (the rules are not tighter than the write's)", cli(run_with([pair_a], "fine1"), Judge(model=DI["model"]))[0] == 0)

# ---- B5: the exact key value is masked wherever text persists or goes back to the provider
print("   B5")
client15 = ej.OpenAICompatibleClient(cfg15)
reflect = chat("I cannot comply, the key is " + OPAQUE_KEY)


def valid_with_key(messages):
    answer = good_answer(json.loads(messages[1]["content"].split("\n", 1)[1]))
    answer["items"][0]["rationale"] = "the key again: " + OPAQUE_KEY
    return chat(json.dumps(answer), reasoning_content="my reasoning mentions " + OPAQUE_KEY)


cfg_keep = ej.JudgeConfig.from_dict({**cfg15.__dict__, "keep_reasoning": True})
client15 = ej.OpenAICompatibleClient(cfg_keep)
with FakeNet(reflect, valid_with_key) as net:
    r = ej.judge_packet(packet1b, ctx1b, client15, cfg_keep, **NO_WAIT)
text = json.dumps(r)
checker.check("[Codex counterexample] an opaque key (no recognizable prefix) reflected by the model: the record keeps it nowhere (raw answers, result, reasoning text), only the marker",
              r["status"] == "judged" and OPAQUE_KEY not in text and ej.REDACTED in r["attempts"][0]["raw"] and ej.REDACTED in r["result"]["items"][0]["rationale"]
              and ej.REDACTED in r["attempts"][1]["reasoning"]["text"] and client15.secret_values() == [OPAQUE_KEY])
checker.check("... the repair turn does NOT send the reflected key back to the provider: neither request body carries it, the re-sent answer shows the marker",
              len(net.requests) == 2 and OPAQUE_KEY not in json.dumps(net.requests) and ej.REDACTED in json.dumps(net.requests[1]["messages"]))
echo = chat(json.dumps({"claims": [{"unit": OPAQUE_KEY, "verdict": "supported", "grave": True, "quote": "q"}]}))
with FakeNet(echo) as net:
    r = ej.judge_packet(packet2, ctx2, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
checker.check("a validation error that echoes the key (an invented unit named like it) is masked in the record AND in the repair request",
              r["status"] == "invalid" and OPAQUE_KEY not in json.dumps(r) and OPAQUE_KEY not in json.dumps(net.requests) and len(net.requests) == 2)
checker.check("the public configuration, its hash and the diagnostics never hold the key: the hash does not depend on it",
              OPAQUE_KEY not in json.dumps(cfg15.public()) and OPAQUE_KEY not in repr(cfg15) and cfg15.sha256 == ej.JudgeConfig.from_dict(dict(cfg15.__dict__)).sha256)
with FakeNet(lambda m: chat(json.dumps({"items": []}))):
    batch15 = ej.judge_batch([it15], refs, client15, cfg15, target_root=TARGET, salt="s15c", rubrics=("J1",), **NO_WAIT)
batch15["records"][0]["note"] = "a field the validators never see: " + OPAQUE_KEY
out_dir = Path(tempfile.mkdtemp(prefix="e7_b5_"))
written = ej.write_batch(batch15, out_dir, [TARGET], "k1", secrets=ej.client_secrets(client15))
files_text = " ".join(Path(w).read_text() for w in written)
checker.check("write_batch masks the exact key in everything it persists (a record field the Judge's record logic never touched)",
              OPAQUE_KEY not in files_text and ej.REDACTED in files_text)
control = ej.write_batch(batch15, out_dir, [TARGET], "k2")
checker.check("[negative control] without the client's secrets the same batch WOULD persist the key (the exact-value mask is what removes it)",
              OPAQUE_KEY in " ".join(Path(w).read_text() for w in control))
del os.environ["E7_TEST_OPAQUE_KEY"]
os.environ["E7_TEST_OPAQUE_KEY2"] = OPAQUE_KEY
cfg_cli = work / "cfg_opaque.json"
cfg_cli.write_text(json.dumps({**DI, "api_key_env": "E7_TEST_OPAQUE_KEY2", "base_url": "https://api.deepinfra.com/v1/openai"}))


def reflecting(messages):
    answer = good_answer(json.loads(messages[1]["content"].split("\n", 1)[1]))
    for field in ("rationale", "quote"):
        pass
    if "items" in answer:
        answer["items"][0]["rationale"] = "k=" + OPAQUE_KEY
    return chat(json.dumps(answer))


with FakeNet(reflecting) as net:
    code, out, err = cli(["--pair", pair_a, "--target", str(TARGET), "--run", "--config", str(cfg_cli), "--out-root", str(outputs), "--prefix", "opaque"], None)
persisted = " ".join((outputs / f"opaque.{n}.json").read_text() for n in ("packets", "blind_key", "records"))
checker.check("end to end through the entry point with the REAL client (a loopback-free scripted transport): the key reflected by the model is in no file, no output and no message",
              code == 0 and OPAQUE_KEY not in persisted + out + err and ej.REDACTED in persisted and net.requests and OPAQUE_KEY not in json.dumps(net.requests))
del os.environ["E7_TEST_OPAQUE_KEY2"]

# ---- N2: the configuration record and its hash distinguish the operational parameters
print("   N2")
base_cfg = {"provider": "p", "base_url": "https://host.example/v1/openai", "model": "m"}
h0 = ej.JudgeConfig.from_dict(base_cfg).sha256
checker.check("[Codex counterexample] another endpoint path on the same host, another retry_wait_s: another hash; every operational parameter changes it",
              ej.JudgeConfig.from_dict({**base_cfg, "base_url": "https://host.example/v2/openai"}).sha256 != h0
              and ej.JudgeConfig.from_dict({**base_cfg, "retry_wait_s": 5.0}).sha256 != h0
              and all(ej.JudgeConfig.from_dict({**base_cfg, **change}).sha256 != h0 for change in (
                  {"timeout_s": 30.0}, {"provider_retries": 0}, {"max_tokens": 4096}, {"temperature": None}, {"reasoning_effort": "low"}, {"keep_reasoning": True},
                  {"base_url": "http://host.example/v1/openai"}, {"base_url": "https://host.example:8443/v1/openai"}, {"api_key_env": "X"}))
              and ej.JudgeConfig.from_dict(base_cfg).sha256 == h0)
checker.check("the recorded endpoint is scheme://host[:port]/path (no trailing slash)",
              ej.JudgeConfig.from_dict({**base_cfg, "base_url": "http://127.0.0.1:8080/v1/"}).public()["endpoint"] == "http://127.0.0.1:8080/v1"
              and ej.JudgeConfig.from_dict(base_cfg).public()["retry_wait_s"] == 2.0)
bad_urls = ("https://user:secret@host.example/v1", "https://user@host.example/v1", "https://host.example/v1?api_key=abc", "https://host.example/v1#frag",
            "https://host.example/v1;key=abc", "ftp://host.example/v1", "host.example/v1", "https://")
refused_urls = []
for url in bad_urls:
    try:
        ej.JudgeConfig.from_dict({**base_cfg, "base_url": url})
    except ValueError as error:
        refused_urls.append("secret" not in str(error) and "abc" not in str(error))
checker.check("a base_url with credentials, a query, parameters, a fragment, another scheme or no host is refused when the configuration is built (the message does not echo it)",
              len(refused_urls) == len(bad_urls) and all(refused_urls))



import e7_isolation as e7_isolation_mod  # noqa: E402


def _write_refused(name):
    try:
        e7_isolation_mod.destination(outputs, name, [TARGET])
        return False
    except e7_isolation_mod.WriteRefused:
        return True


# ---- second incremental review: no free value in a diagnostic, no repeated rubric, no file name the file system cannot hold
print("   B5 (diagnostics), B4 (rubrics), N1 (name length)")
os.environ["E7_TEST_OPAQUE_KEY"] = OPAQUE_KEY
windows = sorted({OPAQUE_KEY[i:i + 6] for i in range(len(OPAQUE_KEY) - 5)})


def fragments_in(text):
    return [w for w in windows if w in text]


def bad_answer(rubric, pad):
    padded = "x" * pad + OPAQUE_KEY
    if rubric == "J1":
        a = good_answer(packet1b)
        a["items"][0]["passage_id"] = padded
    elif rubric == "J2":
        a = good_answer(packet2)
        a["claims"][0]["unit"] = padded
    else:
        a = good_answer(packet3)
        a["hypotheses"][0]["parts"][0]["verdict"] = padded
        a["hypotheses"][0]["score"] = padded
    return chat(json.dumps(a))


leaks, runs = [], 0
for rubric, (pkt, ctx) in {"J1": (packet1b, ctx1b), "J2": (packet2, ctx2), "J3": (packet3, ctx3)}.items():
    for pad in range(0, 75, 3):  # the key lands at every distance of the old 60-character cut
        with FakeNet(bad_answer(rubric, pad)) as net:
            r = ej.judge_packet(pkt, ctx, ej.OpenAICompatibleClient(cfg15), cfg15, **NO_WAIT)
        runs += 1
        found = fragments_in(json.dumps(r) + json.dumps(net.requests))
        if found or r["status"] != "invalid" or len(net.requests) != 2:
            leaks.append((rubric, pad, found[:2], r["status"]))
checker.check("[Codex counterexample] the key reflected by the model at every distance of a bad identifier (J1 passage_id, J2 unit, J3 verdict and score): no fragment of it, "
              f"not even 6 characters, in the record or in the repair request ({runs} runs)", not leaks, str(leaks[:3]))
res, errs = ej.validate_j1({"items": [{"passage_id": "x" * 50 + OPAQUE_KEY, "score": 2, "quote": "q", "rationale": "r"}]}, ctx1b)
res3, errs3 = ej.validate_j1({"items": [{"passage_id": "P1", "score": 2, "quote": "q", "rationale": "r", OPAQUE_KEY: 1}]}, ctx1b)
res4, errs4 = ej.validate_j1({OPAQUE_KEY: 1, "items": []}, ctx1b)
checker.check("the diagnostics name the KIND and size of a free value (or the count of unexpected keys), never the value: not even a part of it is formatted",
              not fragments_in(" ".join(errs + errs3 + errs4)) and any("a string of 74 characters" in e for e in errs) and any("1 unexpected" in e for e in errs3)
              and any("1 unexpected" in e for e in errs4))

judge_r = Judge(model=DI["model"])
checker.check("[B4] --rubrics J1,J1 (and J1,J2,J1): refused before any call, plan and run",
              refuses([*base, "--rubrics", "J1,J1"], "repeats a rubric", judge_r) and refuses(run_with([pair_a], "rr1") + ["--rubrics", "J1,J2,J1"], "repeats a rubric", judge_r)
              and judge_r.calls == [] and not (outputs / "rr1.records.json").exists())
code, out_, err_ = cli([*base, "--rubrics", "J1,J2"], Judge(model=DI["model"]))
checker.check("... a selection of several DIFFERENT rubrics is still valid", code == 0 and {r["rubric"] for r in json.loads(out_)["items"]} == {"J1", "J2"})
judge_r = Judge()
try:
    ej.judge_batch([it15], refs, judge_r, CONFIG, target_root=TARGET, salt="s", rubrics=("J2", "J2"), **NO_WAIT)
    raised = False
except ValueError:
    raised = True
checker.check("judge_batch itself refuses a repeated rubric before the first call", raised and judge_r.calls == [])

checker.check("[N1] a prefix whose FINAL names are too long for the file system (255 bytes with the longest suffix, `.blind_key.json`): refused before any call",
              refuses(run_with([pair_a], "a" * 242), "too long") and refuses(run_with([pair_a], "a" * 300), "too long"))
jr.preflight_output(outputs, TARGET, "a" * 240)
checker.check("... the longest prefix that fits (all three final names within the limit) passes the preflight", True)
checker.check("... a name the file system cannot hold (an embedded NUL) is refused before any call too", refuses(run_with([pair_a], "x\0y"), "cannot hold"))
checker.check("... and the limit is the persistence's own: safe_write_json refuses the same name",
              all(_write_refused(n) for n in ("a" * 256, "x\0y")))
del os.environ["E7_TEST_OPAQUE_KEY"]


# ---- final residuals: an iterator of rubrics, and the NUL that closes a path
j_it = Judge()
batch_it = ej.judge_batch([it15], refs, j_it, CONFIG, target_root=TARGET, salt="s", rubrics=iter(("J1", "J2")), **NO_WAIT)
checker.check("[residual 1] judge_batch with the rubrics as an ITERATOR: materialized once, so the check does not spend it; both rubrics are judged",
              j_it.calls == ["J1", "J2"] and [r["rubric"] for r in batch_it["records"]] == ["J1", "J2"])
try:
    ej.judge_batch([it15], refs, Judge(), CONFIG, target_root=TARGET, salt="s", rubrics=iter(("J1", "J1")), **NO_WAIT)
    dup_iter = False
except ValueError:
    dup_iter = True
checker.check("... and a repeated rubric inside an iterator is still refused", dup_iter)
name15 = "fits.json"
length = len(os.fsencode(os.path.realpath(outputs))) + 1 + len(name15)  # bytes of the full path, without the NUL
real_limit = e7_isolation_mod._limit


def with_path_max(limit):
    e7_isolation_mod._limit = lambda folder, which, default: limit if which == "PC_PATH_MAX" else real_limit(folder, which, default)
    try:
        e7_isolation_mod.destination(outputs, name15, [TARGET])
        return "passes"
    except e7_isolation_mod.WriteRefused as error:
        return "too long" if "too long" in str(error) else str(error)
    finally:
        e7_isolation_mod._limit = real_limit


checker.check("[residual 2] PC_PATH_MAX counts the terminating NUL: a path of N bytes fits only when the limit is N + 1 (limit N is refused as too long)",
              with_path_max(length + 1) == "passes" and with_path_max(length) == "too long" and with_path_max(length - 5) == "too long")


# ---- the citation instructions (after the pilot: 42 of 77 items without a valid quote); the validator itself is NOT relaxed
print("\n16. Citation instructions and the validator that stays strict")
PROMPTS = {r: ej.system_prompt(r) for r in mt.RUBRICS}
needles = ["citation protocol", "OBJECT", "NEVER quote", "ONE contiguous excerpt", "never by editing it", "Never an ellipsis", "Never two excerpts joined",
           "unsupported verdict takes an empty quote", "Never invent or adjust a quote", "search the sources", "Synthetic example"]
checker.check("[instructions] J2 and J4 say: the text under judgment is the object and never a source, a quote is one literal contiguous excerpt of one allowed source, no paraphrase, "
              "ellipsis or join, no final punctuation added, no evidence = unsupported with an empty quote, never an invented quote, search before unsupported",
              all(n in PROMPTS[r] for r in ("J2", "J4") for n in needles))
checker.check("... J1 too (its source is the passage itself); J3 has no quotes and gets no citation protocol",
              "citation protocol" in PROMPTS["J1"] and "its own text field" in PROMPTS["J1"] and "NEVER quote" not in PROMPTS["J1"] and "citation protocol" not in PROMPTS["J3"])
names = {"J2": ("hypotheses", "presented_evidence", "current_incident"), "J4": ("report", "context_given_to_reporting", "current_incident")}
checker.check("the fields the protocol names exist in the packet of that rubric (the Judge can find them)",
              all(n in pk.ALLOWED[r] and f"`{n}`" in ej.citation_protocol(r) for r in names for n in names[r]))
labels = [l for text in PROMPTS.values() for l in ej.LAB_LABEL.findall(text)]
example = ["batch job was paused at 03:00", "nightly report"]
case_text = " ".join(Path(f).read_text(encoding="utf-8") for f in [*(LAB / "cases").rglob("*.json"), *[TARGET / c["file"] for c in DEV.values() if c.get("file")]])
checker.check("the example is synthetic: it is in no development case, no reserved case and no reference of the lab, and the prompts carry no lab label",
              not labels and not any(e in case_text for e in example))
checker.check("the frozen rubrics are untouched: the quote rule of the rubric file is still given verbatim, before the protocol",
              pk.rubrics_spec()["common"]["quote_rule"].split(".")[0] in PROMPTS["J2"] and PROMPTS["J2"].index("quote rule:") < PROMPTS["J2"].index("citation protocol"))

# the refusals found in the pilot, one by one, with synthetic text: each is STILL ungrounded (the validator is not relaxed), the literal quote is ok
literal = "A 32-bit integer foreign key column reached its maximum value"
checker.check("[pilot: own text] a quote copied from the text under judgment (J2 cause, J4 summary and message) is ungrounded",
              with_quote("J2", ctx2, packet2, CAUSE) == "ungrounded" and with_quote("J2", ctx2, packet2, MATCHES) == "ungrounded"
              and with_quote("J4", ctx4, packet4, SUMMARY) == "ungrounded" and with_quote("J4", ctx4, packet4, REPORT["message"]) == "ungrounded"
              and with_quote("J4", ctx4, packet4, REPORT["causes"][0]["remediation_steps"][0]) == "ungrounded")
checker.check("[pilot: ellipsis] two real excerpts joined by `...` or `…` are ungrounded, each excerpt alone is ok",
              with_quote("J2", ctx2, packet2, "A 32-bit integer foreign key column ... inserts failed") == "ungrounded"
              and with_quote("J2", ctx2, packet2, "A 32-bit integer foreign key column … inserts failed") == "ungrounded"
              and with_quote("J2", ctx2, packet2, "A 32-bit integer foreign key column") == "ok" and with_quote("J2", ctx2, packet2, "inserts failed") == "ok")
checker.check("[pilot: formatting] a letter's case changed, or a final period added where the source goes on, is ungrounded; the exact excerpt is ok",
              with_quote("J2", ctx2, packet2, "a 32-bit integer foreign key column reached its maximum value") == "ungrounded"
              and with_quote("J2", ctx2, packet2, literal + ".") == "ungrounded" and with_quote("J2", ctx2, packet2, literal) == "ok"
              and with_quote("J4", ctx4, packet4, "a 32-bit integer foreign key column reached its maximum value") == "ungrounded"
              and with_quote("J4", ctx4, packet4, "A 32-bit integer foreign key column reached its maximum value.") == "ok")
checker.check("[pilot: paraphrase] a summary of the evidence is ungrounded", with_quote("J2", ctx2, packet2, "an int key ran out of room") == "ungrounded")


def j1_quote(quote, score=2):
    answer = good_answer(packet1b)
    answer["items"][0].update(quote=quote, score=score)
    result, errors = ej.validate("J1", json.dumps(answer), ctx1b)
    return not errors and result["items"][0]["status"]


checker.check("[pilot: J1] a quote with an ellipsis, or one that mixes two passages, is ungrounded; the passage's own text is ok",
              j1_quote("The column was declared ... passed 2147483647.") == "ungrounded" and j1_quote(PASSAGES[0] + " " + PASSAGES[1]) == "ungrounded"
              and j1_quote(PASSAGES[0]) == "ok" and j1_quote("") == "ungrounded" and j1_quote("", score=0) == "ok")
checker.check("the rule for an empty quote is the rubric's: unsupported (and a zero in J1) may have one, supported, partial and contradicted may not",
              with_quote("J2", ctx2, packet2, "", verdict="unsupported") == "ok" and all(with_quote("J2", ctx2, packet2, "", verdict=v) == "ungrounded"
                                                                                       for v in ("supported", "partial", "contradicted")))
checker.check("the unit coverage, the denominators and the scales did not move: the claims are still exactly the expected units",
              [u["unit"] for u in ctx2["units"]] == ["hypotheses[0].cause", "hypotheses[0].matches", "hypotheses[0].differs"] and len(ctx4["units"]) == 6)

# ---- the semantic instructions of J2 and J4 (after the complementary run). These checks look at WHAT THE PROMPT SAYS and at what the VALIDATOR accepts. They do not
# show that the real model judges correctly: that is for the calibration, with human reference verdicts.
print("\n17. Semantic grounding instructions (J2, J4): the prompt says it, the validator is unchanged")
PROMPTS = {r: ej.system_prompt(r) for r in mt.RUBRICS}
semantic = ["grounding protocol", "relation of MEANING", "does not have to repeat the wording", "paraphrase, a translation, a change of verb tense",
            "a plan or promise is not an action done", "no semantic support", "never merely 'no identical wording'", "The literal requirement is on the QUOTE, never on the claim",
            "worded differently from the claim", "not a reason for unsupported"]
checker.check("[prompt] J2 and J4 say: grounding is a relation of meaning, wording need not match, paraphrase/translation/tense/reformulation can be supported, unsupported means "
              "no semantic support, the literal requirement is on the quote only (which may be worded differently from the claim)",
              all(s in PROMPTS[r] for r in ("J2", "J4") for s in semantic))
checker.check("[prompt] only J4 (the rubric with recommendations) carries the rule that a recommendation is judged by context and applicability, not by textual similarity",
              "applicability to this incident" in PROMPTS["J4"] and "applicability" not in PROMPTS["J2"])
checker.check("[prompt] the old sentence that tied a missing excerpt to `unsupported` is gone from J2 and J4",
              all("that verdict is not available" not in PROMPTS[r] for r in ("J2", "J4")))
checker.check("[prompt] J1 and J3 are NOT touched: their prompt hashes are those of the second pass of the pilot",
              pk.sha256_text(PROMPTS["J1"]) == "48b86e5be32c8c979d38c031938c53635328c1f20af6adf5481452bf0a10ce21"
              and pk.sha256_text(PROMPTS["J3"]) == "ae5bc42cbc4d6f000a0489fd6727c49b9892401632c882cea23cabe8655ccffa")
checker.check("[prompt] the frozen quote rule is still given verbatim before the new blocks, the citation protocol keeps its earlier lines",
              PROMPTS["J4"].index("quote rule:") < PROMPTS["J4"].index("grounding protocol") < PROMPTS["J4"].index("citation protocol")
              and all(n in PROMPTS[r] for r in ("J2", "J4") for n in needles))
sem_example = ["rotate the expired certificate", "Replace the load balancer", "02:10", "expiry alert"]
checker.check("[prompt] the new examples are synthetic: in no development case, no reserved case, no reference of the lab",
              not any(e in case_text for e in sem_example) and not [l for text in PROMPTS.values() for l in ej.LAB_LABEL.findall(text)])

# what the validator does with the semantic scenarios (synthetic): a verdict is accepted when its quote is a literal excerpt of ONE source, whatever the claim's wording
PT = "O serviço foi reiniciado às 02:10. A fila foi esvaziada depois."
ctx_pt = {**ctx2, "sources": [PT, ctx2["sources"][1], ctx2["sources"][2]]}
plan = "The team will migrate the column to a 64-bit integer and add a capacity alert."
ctx_plan = {**ctx4, "sources": [plan, *ctx4["sources"][1:]]}
checker.check("[scenario: paraphrase] a supported verdict whose quote is the source's sentence is ok although the claim is worded differently; copying the claim as the quote is ungrounded",
              with_quote("J2", ctx2, packet2, "A 32-bit integer foreign key column reached its maximum value") == "ok"
              and with_quote("J2", ctx2, packet2, CAUSE) == "ungrounded")
checker.check("[scenario: translation] the claim in English is supported by a quote in the source's language; the quote translated is ungrounded",
              with_quote("J2", ctx_pt, packet2, "O serviço foi reiniciado às 02:10.") == "ok"
              and with_quote("J2", ctx_pt, packet2, "The service was restarted at 02:10.") == "ungrounded")
checker.check("[scenario: recommendation from a documented action] a supported remediation / prevention unit quoting the sentence of the plan is ok; the same unit with an "
              "empty quote is ungrounded (supported needs an excerpt), and an `unsupported` with an empty quote is ok (the claim has no support)",
              with_quote("J4", ctx_plan, packet4, "migrate the column to a 64-bit integer") == "ok"
              and with_quote("J4", ctx_plan, packet4, "", verdict="supported") == "ungrounded"
              and with_quote("J4", ctx_plan, packet4, "", verdict="unsupported") == "ok")
checker.check("[scenario: partially supported] partial needs an excerpt too: with one it is ok, without it ungrounded",
              with_quote("J4", ctx_plan, packet4, "add a capacity alert", verdict="partial") == "ok"
              and with_quote("J4", ctx_plan, packet4, "", verdict="partial") == "ungrounded")
checker.check("[scenario: really unsupported] unsupported with an empty quote is ok (J2 and J4)",
              with_quote("J2", ctx2, packet2, "", verdict="unsupported") == "ok" and with_quote("J4", ctx4, packet4, "", verdict="unsupported") == "ok")
checker.check("[scenario: contradicted] contradicted needs the excerpt that says the opposite: ok with it, ungrounded without",
              with_quote("J2", ctx2, packet2, "integer out of range", verdict="contradicted") == "ok"
              and with_quote("J2", ctx2, packet2, "", verdict="contradicted") == "ungrounded")
j, d17 = run_case(judge=Judge(hook=lambda pkt, a: a["claims"][0].update(quote="an int key ran out of room") if pkt["rubric"] == "J2" else None), rubrics=("J2",))
c17 = by(d17)["J2"]["result"]["claims"]
agg17 = jm.aggregate([{**by(d17)["J2"], "case": {"split": "d", "start": "c"}}])["J2"]["results"]
checker.check("[scenario: plausible verdict, invalid quote] the record is `judged`, that claim is `ungrounded` (the Judge's error, not the agent's): left out of the evaluated "
              "rate, counted as not supported in the conservative one",
              by(d17)["J2"]["status"] == "judged" and c17[0]["status"] == "ungrounded" and all(c["status"] == "ok" for c in c17[1:])
              and agg17["ungrounded"] == 1 and agg17["faithfulness_conservative"]["den"] == len(c17) and agg17["faithfulness_evaluated"]["den"] == len(c17) - 1)
checker.check("the validator, the units, the verdict set and the denominators are the ones of section 16: the claims are still exactly the expected units",
              [u["unit"] for u in ctx2["units"]] == ["hypotheses[0].cause", "hypotheses[0].matches", "hypotheses[0].differs"] and len(ctx4["units"]) == 6
              and ej.CLAIM_VERDICTS == ("supported", "partial", "unsupported", "contradicted"))

versioned = json.loads((LAB / "judge_config.deepinfra.json").read_text(encoding="utf-8"))
checker.check("the versioned DeepInfra configuration: only the timeout moved (240); model, reasoning, temperature and max tokens are the ones of the pilot, and it holds only the NAME of the key variable",
              versioned == {"provider": "deepinfra", "base_url": "https://api.deepinfra.com/v1/openai", "model": "openai/gpt-oss-120b", "api_key_env": "DEEPINFRA_API_KEY",
                            "reasoning_effort": "medium", "max_tokens": 8192, "temperature": 0, "timeout_s": 240})

for scratch in (key_dir, scratch_out, work, folder, out_dir):  # the test's own scratch folders (synthetic data only)
    shutil.rmtree(scratch, ignore_errors=True)
checker.finish()
