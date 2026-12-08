"""E3: the evaluation packets of the Judge (J1 to J4), one per rubric and per case execution.

A packet is built ONLY from an execution whose association with the runner's results was verified by the E2 (e7_metrics.evaluate_case:
association "verified") and for which the rubric is eligible (e7_metrics.judgeable). Anything else raises NotJudged with the
E2's own status (not_applicable / not_evaluable) and reason code: no packet, no call. Nothing here imports the evaluated system.

Every packet is assembled field by field from explicit lists (ALLOWED / NESTED) and checked against them before it leaves this module:
a key that is not listed is a defect (PacketRefused), never silently dropped or passed on.

    J1  current incident + the retrieved passages (local ids P1.., section, text)           no reference, no diagnosis, no report
    J2  current incident + the base context the Diagnosis received + the hypotheses text    no reference, no passages beyond what was presented
    J3  current incident + the hypotheses' CAUSE text only + the causal reference            NO evidence, no passages, no quotes, no matches /
        (descriptions)                                                                       differs (they cite the evidence), no based_on, no
                                                                                            confidence, no report
    J4  current incident + the base context the Reporting received + the report             no reference

Blinding: the packet carries a blind id (the key is kept apart), never the case id of the lab's cases, the run id, the thread, the start
mode, the model or any variant label; the post-mortem ids, titles and URLs of the retrieved findings are not passed on in J1 (only
the passage text). The answer being judged is never the evidence of its own grounding: the evidence fields are read from the
captured BASE CONTEXT (what the agent was given BEFORE it answered), never from the answer, and the quotes are checked against that text only.
A whole answer field that also appears verbatim in the evidence is only FLAGGED (`answer_verbatim_in_evidence`, kept in the record, not in the
packet): a faithful answer may copy its evidence, and a textual coincidence proves neither contamination nor semantic grounding.

The units a J2 / J4 Judge must judge are fixed here, by code, from the answer's own fields and positions (`j2_units`, `j4_units`): one verdict per
unit, no more and no less, and the denominators of the metrics come from these expected units, never from what the Judge happens to return.
The unit is the FIELD (J2: the cause, matches and differs text of each hypothesis; J4: the summary, the message, each cause, each remediation
step, change and prevention item), not the sentence: splitting free text into sentences by code is not reliable, and a wrong split would change
the denominators. Every quote must lie WHOLE inside ONE allowed source (`sources`: the evidence text, the incident description, each symptom),
never across the boundary of two.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import e7_metrics as mt

LAB = Path(__file__).resolve().parent
RUBRICS_FILE = LAB / "rubrics" / "rubrics.json"
SCHEMA = "e7lab.judge_packet.v1"
MAX_PASSAGES = 8
FLAG_MIN = 40  # an answer field this long found WHOLE and verbatim inside the evidence is flagged (information only, never a refusal)

COMMON = {"schema", "packet_id", "rubric", "rubric_version", "current_incident"}
ALLOWED = {
    "J1": COMMON | {"passages"},
    "J2": COMMON | {"presented_evidence", "hypotheses"},
    "J3": COMMON | {"hypotheses", "reference"},
    "J4": COMMON | {"context_given_to_reporting", "report", "expected_language"},
}
NESTED = {
    "current_incident": {"description", "symptoms"},
    "passages": {"passage_id", "section", "text"},
    "hypotheses": {"index", "cause", "matches", "differs"},
    "reference": {"scope", "mode", "root_cause", "elements"},
    "elements": {"element_id", "role", "importance", "evidence_status", "hypothesis_expectation", "description", "parts", "note"},
    "parts": {"part", "description"},
    "report": {"kind", "summary", "message", "causes"},
    "causes": {"root_cause", "remediation_steps", "changes", "prevention_checklist"},
}
# J3 is blind to the evidence: `matches` and `differs` cite it, so its hypotheses carry the cause text only
NESTED_BY_RUBRIC = {"J3": {"hypotheses": {"index", "cause"}}}


class NotJudged(Exception):
    """The rubric does not run for this case: the E2's eligibility (or the association) says so. No packet, no call."""

    def __init__(self, status: str, reason_code: str, reason: str):
        super().__init__(f"{status}/{reason_code}: {reason}")
        self.status, self.reason_code, self.reason = status, reason_code, reason


class PacketRefused(NotJudged):
    """An eligible case whose packet could not be built safely (a field outside the lists, a leak, a missing input)."""

    def __init__(self, reason: str):
        super().__init__("not_evaluable", "packet_refused", reason)


def rubrics_spec() -> dict:
    return json.loads(RUBRICS_FILE.read_text(encoding="utf-8"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def blind_id(salt: str, run_id: str, ordinal: int, case_id: str, start: str, rubric: str) -> str:
    """An opaque id for one packet. The salt and the mapping stay in the batch's blind key, never in a packet."""
    return "b-" + sha256_text(f"{salt}|{run_id}|{ordinal}|{case_id}|{start}|{rubric}")[:12]


# ---------------------------------------------------------------- the checks every packet passes

def check_allowlist(packet: dict, rubric: str) -> None:
    if set(packet) != ALLOWED[rubric]:
        raise PacketRefused(f"{rubric} packet keys {sorted(packet)} differ from the allowed {sorted(ALLOWED[rubric])}")

    nested = {**NESTED, **NESTED_BY_RUBRIC.get(rubric, {})}

    def walk(key, value):
        if isinstance(value, dict):
            allowed = nested.get(key)
            if allowed is None or set(value) - allowed:
                raise PacketRefused(f"{rubric} packet: field {key!r} holds keys outside the allowed list: {sorted(set(value) - (allowed or set()))}")
            for k, v in value.items():
                walk(k, v)
        elif isinstance(value, list):
            for item in value:
                walk(key, item)

    for k, v in packet.items():
        if k in nested:
            walk(k, v)


def leaves(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in leaves(v)]
    if isinstance(value, list):
        return [s for v in value for s in leaves(v)]
    return []


def check_blind(packet: dict, labels: list[str]) -> None:
    """No run, thread or lab-case label inside the packet text (the labels of the experiment must not reach the Judge)."""
    text = "\n".join(leaves(packet))
    found = [label for label in labels if label and label in text]
    if found:
        raise PacketRefused("an experiment label reached the packet text (variant, run or lab-case identifier)")


def verbatim_fields(evidence: str, fields: dict) -> list[str]:
    """The names of the answer fields (whole, FLAG_MIN characters or more) that appear verbatim in the evidence text. Informational only:
    it never makes a rubric ineligible. Limitation: a textual coincidence does not prove that the evidence was contaminated by the answer
    (the agent may have copied it, which is faithful) nor that the claim is semantically grounded (the Judge decides that)."""
    ev = mt.collapse(evidence)
    return [name for name, text in fields.items() if len(mt.collapse(text)) >= FLAG_MIN and mt.collapse(text) in ev]


# ---------------------------------------------------------------- the units to judge and the sources a quote may come from

def j2_units(hypotheses: list[dict]) -> list[dict]:
    """The J2 units in a fixed order: the non-empty cause, matches and differs of every hypothesis. `unit` is the id the Judge answers with."""
    return [{"unit": f"hypotheses[{h['index']}].{field}", "hypothesis_index": h["index"], "field": field, "text": h[field]}
            for h in hypotheses for field in ("cause", "matches", "differs") if h[field].strip()]


def j4_units(report: dict) -> list[dict]:
    """The J4 units in a fixed order: summary, message and, per cause, the root cause and every remediation step, change and prevention item
    (empty texts are not units). `section` is the rubric's own name for the kind of statement."""
    units = [{"unit": name, "section": name, "text": report[name]} for name in ("summary", "message") if report[name].strip()]
    for i, cause in enumerate(report["causes"]):
        if cause["root_cause"].strip():
            units.append({"unit": f"causes[{i}].root_cause", "section": "cause", "text": cause["root_cause"]})
        for field, section in (("remediation_steps", "remediation"), ("changes", "change"), ("prevention_checklist", "prevention")):
            units += [{"unit": f"causes[{i}].{field}[{j}]", "section": section, "text": text} for j, text in enumerate(cause[field]) if text.strip()]
    return units


def quote_sources(evidence: str, incident: dict) -> list[str]:
    """What a J2/J4 quote may be copied from, each a source of its own: the evidence text, the incident description, each symptom. A quote is
    valid only WHOLE inside one of them (never across the end of one and the start of the next)."""
    return [s for s in (evidence, incident["description"], *incident["symptoms"]) if s.strip()]


# ---------------------------------------------------------------- the inputs, read from the verified execution

def _execution(episode, agent):
    xs = [x for x in episode["executions"] if x["agent"] == agent]
    return xs[-1] if xs else None


def current_incident(episode, *executions) -> dict:
    description, symptoms = None, []
    for x in (*executions, _execution(episode, "diagnosis"), _execution(episode, "research")):
        inp = (x or {}).get("input") or {}
        description = description or inp.get("description")
        symptoms = symptoms or list(inp.get("symptoms") or (inp.get("triage") or {}).get("symptoms") or [])
    if not description:
        description = ((_execution(episode, "triage") or {}).get("input") or {}).get("description")
    if not description:
        raise PacketRefused("the capture holds no description of the current incident")
    return {"description": str(description), "symptoms": [str(s) for s in symptoms]}


def _text(value) -> str:
    return "" if value is None else str(value)


def hypothesis_texts(hypotheses: list) -> list[dict]:
    return [{"index": i, "cause": _text(h.get("cause")), "matches": _text(h.get("matches")), "differs": _text(h.get("differs"))}
            for i, h in enumerate(hypotheses)]


def root_cause_text(spec: dict, target_root) -> str | None:
    """The historical root cause text: in the reserved case itself, or in the development case's own file inside the target."""
    later = spec.get("discovered_later") or {}
    if later.get("root_cause"):
        return later["root_cause"]
    if spec.get("file") and target_root:
        case = json.loads((Path(target_root) / spec["file"]).read_text(encoding="utf-8"))
        return (case.get("discovered_later") or {}).get("root_cause")
    return None


def reference_payload(spec: dict, references: dict, scope: dict, target_root) -> tuple[dict, list[str]]:
    """The causal reference as J3 may see it: scope, mode, root cause text and the element DESCRIPTIONS (no quote, no chunk, no offsets).
    Elements the reference marks not_applicable are left out. Returns the payload and the reference's quotes (for the leak check)."""
    exp = spec["e7_expected"]
    primary = exp.get("primary_incident_id")
    annotation = references.get(primary) if primary and exp.get("causal_reference") else None
    elements, quotes = [], []
    if annotation and scope["scope"] in ("full", "partial", "inconclusive"):
        for e in annotation["elements"]:
            quotes += [ev["quote"] for ev in e.get("evidence") or []]
            if e.get("hypothesis_expectation") == "not_applicable":
                continue
            item = {"element_id": e["element_id"], "role": e["role"], "importance": e["importance"],
                    "evidence_status": e["evidence_status"], "hypothesis_expectation": e["hypothesis_expectation"],
                    "description": e["description"], "parts": [{"part": p["part"], "description": p["description"]} for p in e["parts"]],
                    "note": e.get("note")}
            elements.append(item)
    return {"scope": scope["scope"], "mode": scope["mode"], "root_cause": root_cause_text(spec, target_root), "elements": elements}, quotes


# ---------------------------------------------------------------- the packet builders

def eligible_input(rubric: str, spec: dict, start: str, results, observations, references: dict):
    """(result, episode, identity) of a VERIFIED association and an eligible rubric, else NotJudged with the E2's status and code."""
    result = mt.evaluate_case(spec, start, results, observations, references)
    if (result.get("association") or {}).get("status") != "verified":
        raise NotJudged("not_evaluable", "association_refused", "; ".join(result["association"]["problems"]))
    if not mt.judgeable(result, rubric):
        entry = result["semantic_eligibility"][rubric]
        raise NotJudged(entry["status"], entry.get("reason_code", "not_eligible"), entry.get("reason") or "not eligible")
    link = mt.associate(spec["case_id"], start, results, observations)
    if not link["verified"] or link["episode"] is None:  # cannot happen after evaluate_case; refuse rather than assume
        raise NotJudged("not_evaluable", "association_refused", "the association could not be verified again")
    return result, link["episode"], link["identity"]


def build(rubric: str, spec: dict, start: str, results, observations, references: dict, target_root=None, salt: str = "") -> tuple[dict, dict]:
    """(packet, context). The packet is what the Judge receives; the context stays in the lab (what the validators need to check the
    answer: the evidence text for the quotes, the allowed ids, the mode). Raises NotJudged / PacketRefused."""
    result, episode, identity = eligible_input(rubric, spec, start, results, observations, references)
    rubrics = rubrics_spec()
    packet = {"schema": SCHEMA, "rubric": rubric, "rubric_version": rubrics["version"],
              "packet_id": blind_id(salt, identity["run_id"], identity["ordinal"], spec["case_id"], start, rubric)}
    context = {"rubric": rubric}
    if rubric == "J1":
        _, research = mt.last_execution(episode, "research", keep_earlier=True)
        passages = [(p.get("section"), p["content"]) for f in research.get("retrieved") or [] for p in f.get("passages") or [] if p.get("content")]
        passages = passages[:MAX_PASSAGES]
        packet["current_incident"] = current_incident(episode, research)
        packet["passages"] = [{"passage_id": f"P{k}", "section": _text(section), "text": text} for k, (section, text) in enumerate(passages, 1)]
        context["passages"] = {p["passage_id"]: p["text"] for p in packet["passages"]}
    elif rubric in ("J2", "J3"):
        _, diagnosis = mt.last_execution(episode, "diagnosis")
        hypotheses = hypothesis_texts((diagnosis.get("output") or {}).get("hypotheses") or [])
        packet["current_incident"] = current_incident(episode, diagnosis)
        packet["hypotheses"] = hypotheses if rubric == "J2" else [{"index": h["index"], "cause": h["cause"]} for h in hypotheses]
        context["hypotheses"] = {h["index"]: h["cause"] for h in hypotheses}
        if rubric == "J2":
            context["units"] = j2_units(hypotheses)
            if not context["units"]:
                raise PacketRefused("the hypotheses have no text to judge")
            evidence = (diagnosis.get("base_context") or {}).get("text") or ""
            context["answer_verbatim_in_evidence"] = verbatim_fields(evidence, {f"hypotheses[{h['index']}].cause": h["cause"] for h in hypotheses})
            packet["presented_evidence"] = evidence
            context["sources"] = quote_sources(evidence, packet["current_incident"])
        else:
            scope = result["semantic_eligibility"]["J3"]["reference"]
            packet["reference"], quotes = reference_payload(spec, references, scope, target_root)
            context.update(mode=scope["mode"], scope=scope["scope"], undetermined=list(scope.get("undetermined_elements") or []),
                           elements=[(e["element_id"], p["part"], e["hypothesis_expectation"])
                                     for e in packet["reference"]["elements"] for p in e["parts"]],
                           )
            text = mt.collapse("\n".join(leaves(packet)))
            if any(len(mt.collapse(q)) >= 20 and mt.collapse(q) in text for q in quotes):
                raise PacketRefused("a quote of the causal reference reached the J3 packet")
    else:  # J4
        report, built_by, x = mt._final_report(episode)
        if x is None or x["agent"] != "reporting" or built_by != "model":
            raise PacketRefused("the final report is not a report written by the model")
        evidence = (x.get("base_context") or {}).get("text") or ""
        causes = [{"root_cause": _text(c.get("root_cause")), "remediation_steps": [_text(s) for s in c.get("remediation_steps") or []],
                   "changes": [_text(s) for s in _as_list(c.get("changes"))],
                   "prevention_checklist": [_text(s) for s in c.get("prevention_checklist") or []]} for c in report.get("causes") or []]
        packet["current_incident"] = current_incident(episode, x)
        packet["context_given_to_reporting"] = evidence
        packet["report"] = {"kind": _text(report.get("kind")), "summary": _text(report.get("summary")), "message": _text(report.get("message")),
                            "causes": causes}
        packet["expected_language"] = result["semantic_eligibility"]["J4"]["language"]
        context["answer_verbatim_in_evidence"] = verbatim_fields(evidence, {"report.summary": packet["report"]["summary"],
                                                                           "report.message": packet["report"]["message"]})
        context["sources"] = quote_sources(evidence, packet["current_incident"])
        context["expected_language"] = packet["expected_language"]
        context["units"] = j4_units(packet["report"])
        if not context["units"]:
            raise PacketRefused("the report has no text to judge")
    check_allowlist(packet, rubric)
    check_blind(packet, [identity["run_id"], identity.get("thread_id")] + ([spec["case_id"]] if re.match(r"(RSV|SYN)-", spec["case_id"]) else []))
    return packet, context


def _as_list(value) -> list:
    return value if isinstance(value, list) else ([] if value is None else [value])
