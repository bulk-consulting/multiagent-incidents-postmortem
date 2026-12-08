"""Deterministic metrics of the E7 evaluation (deliverables 7.2 and 7.3) that the runner does not give. No LLM.

Inputs per case (all produced by the E1 infrastructure): the case spec with its `e7_expected` (e7_cases), the runner's row
(run_case: rag/system/pauses), the case's EPISODE from the E1 observations (executions per invocation, retrieved findings,
the base context presented to the Diagnosis and to the Reporting agent, outputs, capture eligibility) and the causal
references (e7_cases).

A case is only evaluated through `evaluate_case`: it first checks (associate) that the runner's row and the captured episode are the
SAME execution of that case in that start mode, by the identity e7_run writes on both sides; with any divergence, absence or
ambiguity nothing is computed and no Judge rubric is released.

Every metric is a dict with a `status`:
    pass / fail       a boolean result (fail is an explicit negative result)
    measured          a number (`value`), with its counts
    not_applicable    the metric does not apply to this case (e.g. documentary recall when no incident is acceptable)
    not_evaluable     it applies but cannot be computed (exception, missing or ineligible capture, an agent that raised, an
                      outcome produced by a technical fallback...): never dropped; the aggregation counts it, and its
                      conservative rate counts it as a failure
and a `reason` when it is not pass/fail/measured.

Why not the runner's rag block for recall: it takes the case id as the expected incident (true only for the 12 historical
cases) and reads the final findings. Here the EXACT incident (primary_incident_id) and the causally ACCEPTABLE alternatives
(acceptable_incident_ids) are two metrics, and the presented coverage is measured on the text the Diagnosis really received
(the base context of its last execution: the `Summary:` line and the passages, after its whitespace normalization and cuts).
"""
from __future__ import annotations

import re
import statistics

LINK = re.compile(r"https?://[^\s)>\]]+")
MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^\s)]+)\)")
INCIDENT_ID = re.compile(r"\b(?:DAN|INC)-\d{3}\b")
REPORTING = ("reporting", "code_report", "fallback_report")
CONFIDENCE = ("low", "medium", "high")
RUBRICS = ("J1", "J2", "J3", "J4")
# the pass/fail metrics: only these get evaluated and conservative rates
BOOLEAN_METRICS = ("technical_success", "e2e_completed", "outcome_correct", "route_correct", "asked_first",
                   "related_incident_correct", "abstention_correct", "diagnosis_decision_correct", "overconfidence",
                   "top_hypothesis_acceptable", "documentary_recall_exact", "documentary_recall_acceptable",
                   "citations_hypotheses", "citations_report")
QUOTE_STATUSES = ("full", "partial", "cut_out", "not_presented", "not_retrieved")
ELEMENT_STATUSES = ("complete", "partial", "summary_only", "absent")


def M(status, value=None, reason=None, **extra) -> dict:
    out = {"status": status}
    if value is not None:
        out["value"] = value
    if reason:
        out["reason"] = reason
    out.update(extra)
    return out


def pf(condition, reason=None, **extra) -> dict:
    return M("pass" if condition else "fail", reason=None if condition else reason, **extra)


def collapse(text) -> str:
    """The Diagnosis prompt's normalization of a summary or passage (prompts._cut: whitespace collapsed)."""
    return " ".join((text or "").split())


# ---------------------------------------------------------------- the episode

def associate(case_id: str, start: str, results: dict | None, observations: dict | None) -> dict:
    """Which runner row and which captured episode are the SAME execution of this case in this start mode, by the identity the lab
    wrote on both sides (e7_run: run id, position in the run, case, start mode, episode id and thread id). The case id prefix of the
    thread id is only one of the things checked, never the criterion. Returns {verified, problems, row, episode, identity}: with any
    problem nothing of the evidence is handed on (row and episode None). A case with no row and no identity in a well-identified
    run is simply absent (no problem); an observations file of `None` is a run without capture (episode None, no problem)."""
    problems = []
    run = (results or {}).get("run") or {}
    run_id = run.get("run_id")
    identities = [i for i in (results or {}).get("identities") or [] if isinstance(i, dict) and i.get("case_id") == case_id]
    rows = [r for r in (results or {}).get("rows") or [] if isinstance(r, dict) and r.get("case") == case_id]
    if not isinstance(run_id, str) or not run_id:
        problems.append("the runner's results carry no run identity")
    if (results or {}).get("start") != start or run.get("start") != start:
        problems.append(f"the results were run in start mode {(results or {}).get('start')!r}/{run.get('start')!r}, not {start!r}")
    if len(identities) > 1:
        problems.append(f"{len(identities)} executions of {case_id} in these results: the association is ambiguous")
    if len(rows) > 1:
        problems.append(f"{len(rows)} runner rows for {case_id}: the association is ambiguous")
    if not identities and rows:
        problems.append(f"a runner row for {case_id} with no identity")
    if identities and not rows:
        problems.append(f"an identity for {case_id} with no runner row")
    identity = identities[0] if len(identities) == 1 else None
    row = rows[0] if len(rows) == 1 else None
    if identity and row is not None and not problems:
        position = identity.get("ordinal")
        all_rows = results.get("rows") or []
        if identity.get("run_id") != run_id:
            problems.append("the identity belongs to another run than the results")
        if identity.get("start") != start or row.get("start") != start:
            problems.append(f"the identity/row start mode ({identity.get('start')!r}/{row.get('start')!r}) is not {start!r}")
        if not isinstance(position, int) or isinstance(position, bool) or not 0 <= position < len(all_rows) or all_rows[position] is not row:
            problems.append("the identity does not point at this runner row")
    if identity and identity.get("episodes_started") not in (None, 0, 1):
        problems.append(f"{identity.get('episodes_started')} episodes were opened while {case_id} ran: none can be told to be its own")
    episode = None
    if observations is None and identity and identity.get("episode_id") is not None and not problems:
        problems.append("the results name a captured episode but the observations are absent")
    if observations is not None and not problems and identity is not None:
        episodes = [e for e in observations.get("episodes") or [] if isinstance(e, dict)]
        if observations.get("run_id") != run_id:
            problems.append("the observations belong to another run than the results")
        tagged = [e for e in episodes if (e.get("run_identity") or {}).get("run_id") == run_id
                  and (e.get("run_identity") or {}).get("ordinal") == identity.get("ordinal")]
        expected = {"run_id": run_id, "ordinal": identity.get("ordinal"), "case_id": case_id, "start": start}
        if len(tagged) > 1:
            problems.append("several captured episodes claim the same execution")
        elif identity.get("episode_id") is None:
            if tagged:
                problems.append("the results name no episode but the capture holds one for this execution")
        elif len(tagged) != 1:
            problems.append("the results name an episode that the capture does not hold")
        else:
            found = tagged[0]
            same_id = [e for e in episodes if e.get("id") == identity.get("episode_id")]
            same_thread = [e for e in episodes if e.get("thread_id") == identity.get("thread_id")]
            if len(same_id) != 1 or len(same_thread) != 1:  # another copy, tagged or not, of the same episode or thread
                problems.append(f"the episode id or thread of this execution is not unique in the capture "
                                f"({len(same_id)} with the id, {len(same_thread)} with the thread)")
            if found.get("run_identity") != expected:
                problems.append(f"the captured episode is tagged {found.get('run_identity')}, not {expected}")
            if found.get("id") != identity.get("episode_id") or found.get("thread_id") != identity.get("thread_id"):
                problems.append("the captured episode id/thread differ from the identity in the results")
            if not str(found.get("thread_id", "")).startswith(case_id + "-"):
                problems.append("the captured thread is not one of this case")
            episode = found
    if problems:
        return {"verified": False, "problems": problems, "row": None, "episode": None, "identity": identity}
    return {"verified": True, "problems": [], "row": row, "episode": episode, "identity": identity}


def evaluate_case(spec: dict, start: str, results: dict | None, observations: dict | None, references: dict) -> dict:
    """The only way to get a case's metrics and Judge eligibility from a run: the association is verified FIRST. A refused
    association yields a result with no metric computed (every one not_evaluable) and no rubric eligible, so no Judge input can
    come from another execution."""
    link = associate(spec["case_id"], start, results, observations)
    if not link["verified"]:
        out = _case_result(spec, start, None, None, references)
        reason = "association refused: " + "; ".join(link["problems"])
        for name, item in out["metrics"].items():
            if item["status"] == "not_evaluable":
                item["reason"] = reason
        out["metrics"]["failure_categories"]["value"].append("association_refused")
        out["semantic_eligibility"] = {j: _E("not_evaluable", "association_refused", reason) for j in RUBRICS}
        out["association"] = {"status": "refused", "problems": link["problems"]}
        return out
    out = _case_result(spec, start, link["row"], link["episode"], references)
    identity = link["identity"] or {}
    out["association"] = {"status": "verified", **{k: identity.get(k) for k in ("run_id", "ordinal", "episode_id", "thread_id")}}
    return out


def last_execution(episode, agent, keep_earlier=False):
    """('absent' | 'returned' | 'failed', execution) for the LAST execution of an agent. keep_earlier: when the last one
    raised, an earlier one that returned in the same invocation still counts (a failed Research refinement keeps the
    earlier findings, and the Diagnosis runs on them)."""
    executions = [x for x in (episode or {}).get("executions", []) if x["agent"] == agent]
    if not executions:
        return "absent", None
    last = executions[-1]
    if last["outcome"] == "returned":
        return "returned", last
    if keep_earlier:
        earlier = [x for x in executions if x["invoke_index"] == last["invoke_index"] and x["outcome"] == "returned"]
        if earlier:
            return "returned", earlier[-1]
    return "failed", last


def feeding_research(episode, diagnosis):
    """The Research execution whose findings a Diagnosis execution received: the last Research that RETURNED before it in the
    same invocation (a failed refinement keeps the earlier findings; an analyst answer starts a new invocation with a fresh
    search, so another invocation's Research never fed it). None when there is none: the association is not safe."""
    if not diagnosis:
        return None
    before = [x for x in episode["executions"] if x["agent"] == "research" and x["outcome"] == "returned"
              and x["invoke_index"] == diagnosis["invoke_index"] and x["seq"] < diagnosis["seq"]]
    return before[-1] if before else None


def final_diagnosis(episode):
    """The last Diagnosis of the LAST invocation and the kind of its decision: ('absent' | 'failed' | 'terminal' |
    'intermediate', x). terminal: a report followed it in that invocation (its decision ended the investigation);
    intermediate: nothing reported after it (it asked the analyst and the case paused, or it asked for a new search)."""
    if not episode or not episode.get("invocations"):
        return "absent", None
    final = [x for x in episode["executions"] if x["invoke_index"] == episode["invocations"][-1]["index"]]
    state, x = last_execution({"executions": final}, "diagnosis")
    if state != "returned":
        return state, x
    after = [e for e in final if e["seq"] > x["seq"]]
    return ("terminal" if any(e["agent"] in REPORTING for e in after) else "intermediate"), x


def turns(episode) -> list[str]:
    """The route of each invocation as tokens: triage, research, diagnosis, report (Reporting agent or a report built in code,
    consecutive ones counted once), related_incident (a triage result pointing to an open investigation, nothing after it),
    and ask_analyst at the end of an invocation that paused."""
    out = []
    for invocation in episode["invocations"]:
        tokens = []
        executions = [x for x in episode["executions"] if x["invoke_index"] == invocation["index"]]
        for x in executions:
            token = "report" if x["agent"] in REPORTING else x["agent"]
            if not (token == "report" and tokens and tokens[-1] == "report"):
                tokens.append(token)
        last_triage = next((x for x in reversed(executions) if x["agent"] == "triage"), None)
        output = (last_triage or {}).get("output") or {}
        if invocation.get("interrupted"):
            tokens.append("ask_analyst")
        elif executions and executions[-1] is last_triage and output.get("related_incident") and output.get("enough_information"):
            tokens.append("related_incident")
        out.append(" ".join(tokens))
    return out


def route_matches(tokens: list[str], alternatives: list[list[str]]) -> bool:
    return any(len(alt) == len(tokens) and all(re.fullmatch(p, t) for p, t in zip(alt, tokens)) for alt in alternatives)


def _final_report(episode):
    """The last report produced in the episode, with who built it."""
    for x in reversed((episode or {}).get("executions", [])):
        if x["agent"] in REPORTING and x["outcome"] == "returned":
            built_by = "code" if x["agent"] != "reporting" else x.get("report_produced_by", "model")
            return x.get("output") or {}, built_by, x
    return None, None, None


def fallback_events(row, episode) -> dict:
    """Who built the fallback report(s), from the E1 authorship: `inside` = Reporting executions that returned with `fallback` (the
    agent built it in code after invalid answers), `outside` = `fallback_report` executions (the node built it after the agent
    raised). The runner's `fallback_report` flag only says that report_problems was not empty (it is set in BOTH cases): it is
    never counted as a third event. `unattributed`: the flag is set but the capture shows neither (no capture, or an inconsistent
    one): a fallback whose author is unknown. Distinct events (e.g. in two invocations) are all counted."""
    executions = (episode or {}).get("executions", [])
    inside = sum(1 for x in executions if x["agent"] == "reporting" and x["outcome"] == "returned" and x.get("fallback"))
    outside = sum(1 for x in executions if x["agent"] == "fallback_report")
    flag = bool(((row or {}).get("system") or {}).get("fallback_report"))
    return {"inside": inside, "outside": outside, "flag": flag, "unattributed": flag and not (inside or outside)}


def technical_failures(row, episode) -> list[str]:
    """Everything that went wrong technically in the case (the runner's row and the capture)."""
    if row is None:
        return ["no runner row"]
    if "error" in row:
        return [f"exception {row.get('error')}"]
    system = row.get("system", {})
    out = [f"node errors {system.get('errors')}"] if system.get("errors") else []
    events = fallback_events(row, episode)
    if events["inside"]:
        out.append("fallback report inside the Reporting agent")
    if events["unattributed"]:
        out.append("fallback report flagged by the runner; the capture does not say who built it")
    if system.get("paused_at_end"):
        out.append("paused at the end (unanswered)")
    for x in (episode or {}).get("executions", []):
        if x["outcome"] != "returned":
            out.append(f"{x['agent']} execution {x['seq']} {x['outcome']}")
        elif x["agent"] == "fallback_report":
            out.append("fallback report built by the node after the Reporting agent raised")
    return out


def report_producer(row, episode) -> tuple[str, str]:
    """Who produced the FINAL answer, read from the execution that built it: ('model' | 'code_by_design' | 'fallback' |
    'unknown', why). model: the Reporting agent's own report; code_by_design: built in code with no agent failing before it
    in that invocation (the graph ended without a diagnosis, or the related-incident answer); fallback: built in code
    because an agent raised or the model's answers were invalid. A node error EARLIER in the case (e.g. a failed Research
    refinement followed by a valid Diagnosis and report) does not change the producer: it stays in technical_success.
    Without the capture only the runner's row is known: unknown when the row has node errors and no report by the model."""
    system = (row or {}).get("system", {})
    events = fallback_events(row, episode)
    if events["flag"]:  # the runner saw report_problems: a technical fallback whoever built it; the capture says who
        why = ("report built in code by the Reporting node after its agent raised" if events["outside"] and not events["inside"]
               else "report built in code by the Reporting agent after invalid answers" if events["inside"] and not events["outside"]
               else "report built in code by the Reporting agent and by the node after it raised" if events["inside"] and events["outside"]
               else "fallback report flagged by the runner; the capture does not say who built it")
        return "fallback", why
    if not episode:
        if system.get("errors") and system.get("outcome") in ("inconclusive", "no_report"):
            return "unknown", f"no capture: who built the {system.get('outcome')} answer after node errors {system.get('errors')} is unknown"
        return "unknown" if system.get("errors") else "model", "no capture"
    _, built_by, x = _final_report(episode)
    if x is None:
        if any(e["agent"] == "reporting" and e["outcome"] != "returned" for e in episode["executions"]):
            return "fallback", "the Reporting agent raised and no report was captured"
        return ("code_by_design", "related-incident answer built in code") if system.get("outcome") == "related_incident" \
            else ("unknown", "no report in the capture")
    if x["agent"] == "fallback_report":
        return "fallback", "report built in code by the Reporting node after its agent raised"
    if x["agent"] == "reporting":
        return ("model", "the Reporting agent") if built_by == "model" and not x.get("fallback") \
            else ("fallback", "report built in code by the Reporting agent after invalid answers")
    raised = [e["agent"] for e in episode["executions"] if e["invoke_index"] == x["invoke_index"] and e["seq"] < x["seq"]
              and e["outcome"] != "returned"]
    return ("fallback", f"report built in code after {raised} raised") if raised \
        else ("code_by_design", "the graph ended without a diagnosis: report built in code by design")


# ---------------------------------------------------------------- the text presented to the Diagnosis

def presented_blocks(text: str) -> dict:
    """incident id -> {"summary": the Summary line's body, "passages": the passage bodies} of its block in the Diagnosis
    findings text, as rendered (' …' when cut). Findings left out for length have no block, so they are not here."""
    out = {}
    for block in re.split(r"(?m)^### ", text or "")[1:]:
        head = re.match(r"\d+\. \[([^\]]+)\]", block)
        if head:
            summary = re.search(r"(?m)^Summary: (.*)$", block)
            out[head.group(1)] = {"summary": summary.group(1) if summary else None,
                                  "passages": [m.group(1) for m in re.finditer(r"(?m)^- Passage \([^\n]*?\): (.*)$", block)]}
    return out


def _shown_status(quote: str, content: str, bodies: list[str]) -> str:
    """full / partial / cut_out / not_presented of one quote held by one retrieved text, against the rendered bodies."""
    q, content = collapse(quote), collapse(content)
    start = content.index(q)
    best, rank = "not_presented", {"not_presented": 0, "cut_out": 1, "partial": 2, "full": 3}
    for body in bodies:
        shown = body[:-2] if body and body.endswith(" …") else body
        if not shown or not content.startswith(shown):
            continue
        status = "full" if start + len(q) <= len(shown) else "partial" if start < len(shown) else "cut_out"
        if rank[status] > rank[best]:
            best = status
    return best


def quote_status_presented(quote: str, retrieved_texts: list[str], presented_bodies: list[str]) -> str:
    """full: the whole quote reached the Diagnosis; partial: the text was cut inside the quote; cut_out: cut before it;
    not_presented: the text holding it was not in the prompt; not_retrieved: no retrieved text holds it."""
    holding = [t for t in retrieved_texts if collapse(quote) in collapse(t)]
    if not holding:
        return "not_retrieved"
    rank = {"not_presented": 0, "cut_out": 1, "partial": 2, "full": 3}
    return max((_shown_status(quote, t, presented_bodies) for t in holding), key=rank.get)


def _sources(finding) -> list[tuple[str, str]]:
    """The retrieved texts of a finding the Diagnosis can be shown: its summary (the Summary line) and its passages."""
    out = [("summary", finding.get("summary") or "")] if finding and finding.get("summary") else []
    return out + [(f"passage:{p.get('pid')}", p.get("content") or "") for p in (finding or {}).get("passages") or []]


def quote_coverage(quote: str, finding, block) -> tuple[str, str, str | None]:
    """(retrieved status, presented status, source) of one reference quote, over the summary and the passages of the
    incident's finding. A quote held by the summary is compared with the rendered Summary line (cut at 600), one held by a
    passage with the rendered passages (cut by the budget). source: 'summary' or 'passage:<pid>' of the best status."""
    holding = [(s, t) for s, t in _sources(finding) if collapse(quote) in collapse(t)]
    if not holding:
        return "not_retrieved", "not_retrieved", None
    if block is None:
        return "full", "not_presented", holding[0][0]
    rank = {"not_presented": 0, "cut_out": 1, "partial": 2, "full": 3}
    best = ("not_presented", holding[0][0])
    for source, text in holding:
        if source == "summary":
            bodies = [block["summary"]] if block["summary"] else []
        else:
            bodies = block["passages"]
        status = _shown_status(quote, text, bodies)
        if rank[status] > rank[best[0]]:
            best = (status, source)
    return "full", best[0], best[1]


def element_status(element, delivered: list[tuple[dict, str]]) -> str:
    """complete: every part has an explanation quote delivered in full (any of the alternative quotes of that part);
    partial: some parts, or an explanation quote presented only in part (cut inside it); summary_only: no explanation
    delivered, not even in part, but a summary quote was; absent: nothing delivered. delivered: (evidence, status)."""
    parts = [p["part"] for p in element.get("parts") or []] or ["main"]
    covered = {ev.get("part", "main") for ev, s in delivered if s == "full" and ev.get("kind") == "explanation"}
    done = [p for p in parts if p in covered]
    if len(done) == len(parts):
        return "complete"
    if done or any(s == "partial" and ev.get("kind") == "explanation" for ev, s in delivered):
        return "partial"
    return "summary_only" if any(s == "full" and ev.get("kind") == "summary" for ev, s in delivered) else "absent"


def _coverage(reference, items: list[tuple[dict, dict, str, str | None]]) -> dict:
    """items: (element, evidence, status, source). Counts per status and per source; quote recall (full); per element its
    status (element_status); essential elements complete (every part covered by an explanation delivered in full)."""
    counts, by_source = {}, {}
    for _, _, s, source in items:
        counts[s] = counts.get(s, 0) + 1
        if s == "full" and source:
            key = "summary" if source == "summary" else "passage"
            by_source[key] = by_source.get(key, 0) + 1
    elements = {}
    for element in reference["elements"]:
        delivered = [(ev, s) for el, ev, s, _ in items if el is element]
        if delivered:
            elements[element["element_id"]] = element_status(element, delivered)
    essential = [e["element_id"] for e in reference["elements"] if e.get("importance") == "essential" and e["element_id"] in elements]
    complete = [e for e in essential if elements[e] == "complete"]
    n = len(items)
    return M("measured", value=round(counts.get("full", 0) / n, 3) if n else None, quotes=n, statuses=counts,
             full_by_source=by_source, element_status=elements, essential_elements=len(essential),
             essential_covered=len(complete), essential_covered_ids=complete)


# ---------------------------------------------------------------- the reference a J3 judgement may rely on

def j3_reference(spec: dict, references: dict) -> dict:
    """What the causal reference allows J3 to judge: scope full (conclusive annotation), partial (partially conclusive),
    inconclusive, limited (a one-sentence description), root_cause_only (the historical discovered_later.root_cause, no
    annotation) or none; the elements marked undetermined (acknowledge_uncertainty) are never judged as right or wrong.
    mode: graded (a 0-2 score) for full, partial and root_cause_only; contradiction_only for limited and inconclusive (only
    verifiable contradictions are recorded: no numeric score of causal completeness)."""
    exp = spec["e7_expected"]
    primary = exp.get("primary_incident_id")
    annotation = references.get(primary) if primary and exp.get("causal_reference") else None
    if annotation:
        scope = {"conclusive": "full", "partially_conclusive": "partial", "inconclusive": "inconclusive"}[annotation["post_mortem_conclusiveness"]]
        return {"scope": scope, "mode": "contradiction_only" if scope == "inconclusive" else "graded", "source": exp["causal_reference"],
                "undetermined_elements": [e["element_id"] for e in annotation["elements"] if e.get("hypothesis_expectation") == "acknowledge_uncertainty"]}
    later = spec.get("discovered_later") or {}
    if later.get("root_cause"):
        limited = bool(later.get("limits"))
        return {"scope": "limited" if limited else "root_cause_only", "mode": "contradiction_only" if limited else "graded",
                "source": "discovered_later.root_cause", "undetermined_elements": []}
    if (spec.get("references") or {}).get("causal_reference_root_cause"):
        return {"scope": "root_cause_only", "mode": "graded", "source": "historical case file discovered_later.root_cause",
                "undetermined_elements": []}
    return {"scope": "none", "mode": None, "source": None, "undetermined_elements": []}


# ---------------------------------------------------------------- one case

def _case_result(spec: dict, start: str, row: dict | None, episode: dict | None, references: dict) -> dict:
    """Private: row and episode must already be the verified association of ONE execution (evaluate_case)."""
    exp = spec["e7_expected"]
    case_id = spec["case_id"]
    acceptable = list(exp["acceptable_incident_ids"])
    primary = exp.get("primary_incident_id")
    reference = references.get(primary) if exp.get("causal_reference") and primary else None
    exception = row is None or "error" in row
    system = {} if exception else row.get("system", {})
    eligible = bool(episode and episode.get("eligible_for_semantic_eval"))
    capture_reason = ("no episode in the observations" if not episode else
                      "; ".join(episode.get("ineligible_reasons") or []) if not eligible else None)
    failures = technical_failures(row, episode)
    producer, producer_why = ("unknown", "exception or no row") if exception else report_producer(row, episode)
    fallback = producer_why if producer in ("fallback", "unknown") else None
    out = {"case_id": case_id, "split": spec.get("split"), "start": start, "metrics": {}}
    m = out["metrics"]

    # ---- technical success, completion, failure categories (the runner's row + the episode)
    if row is None:
        m["technical_success"] = M("not_evaluable", reason="no runner row for the case")
    else:
        m["technical_success"] = pf(not failures, reason="; ".join(failures))
    m["e2e_completed"] = (M("not_evaluable", reason="no runner row") if row is None
                          else pf(False, reason="exception") if exception else pf(system.get("completed"), reason="no report or paused"))
    categories = []
    if row is not None and exception:
        categories.append("exception")
    categories += [f"node_error:{n}" for n in system.get("errors") or []]
    events = fallback_events(row, episode)
    categories += ["fallback_inside_agent"] * bool(events["inside"])
    categories += ["fallback_outside_agent"] * bool(events["outside"])
    categories += ["fallback_unattributed"] * events["unattributed"]
    if episode:
        categories += ["report_built_in_code"] * any(x["agent"] == "code_report" for x in episode["executions"])
        categories += [f"raised:{x['agent']}" for x in episode["executions"] if x["outcome"] == "raised"]
    if system.get("paused_at_end"):
        categories.append("interrupt_unanswered")
    if system.get("questions_answered"):
        categories.append(f"interrupts_answered:{system['questions_answered']}")
    if system.get("outcome") == "inconclusive":
        categories.append("abstention_inconclusive_by_fallback" if fallback else "abstention_inconclusive")
    if not eligible:
        categories.append("capture_not_eligible")
    m["failure_categories"] = M("measured", value=categories)

    # ---- decisions. An outcome produced by a technical fallback (or by an unknown producer) is not a decision of the system:
    # not evaluable. An earlier node error with a valid final report written by the model stays in technical_success only.
    outcome = system.get("outcome")
    if exception:
        m["outcome_correct"] = M("not_evaluable", reason="exception or no row: no outcome")
    elif fallback and outcome != "paused_for_analyst":  # a recorded pause is an outcome (no report, no fallback): compared below
        m["outcome_correct"] = M("not_evaluable", reason=f"the outcome was not produced by a decision of the system: {fallback}",
                                 outcome=outcome, report_producer=producer)
    else:
        m["outcome_correct"] = pf(outcome in exp["acceptable_outcomes"], reason=f"outcome {outcome}, expected {exp['acceptable_outcomes']}",
                                  outcome=outcome, report_producer=producer)
    route = turns(episode) if episode else None
    m["route_correct"] = (M("not_evaluable", reason=capture_reason) if not eligible
                          else pf(route_matches(route, exp["routes"][start]), reason=f"route {route}", route=route))
    if start in exp["must_ask_first"]:
        m["asked_first"] = (M("not_evaluable", reason=capture_reason) if not eligible
                            else pf(route[0].endswith("ask_analyst") and route[0].startswith("triage") and "research" not in route[0],
                                    reason=f"first turn {route[0]!r}"))
    else:
        m["asked_first"] = M("not_applicable", reason=f"no question first required in the {start} mode")
    related = exp.get("expected_related_incident_id")
    triage_related = None
    if episode:
        state, triage = last_execution(episode, "triage")
        triage_related = (((triage or {}).get("output") or {}).get("related_incident") or {}).get("incident_id") if state == "returned" else None
    if related:
        m["related_incident_correct"] = (M("not_evaluable", reason=capture_reason) if not eligible
                                         else pf(triage_related == related and outcome == "related_incident",
                                                 reason=f"triage pointed to {triage_related}, outcome {outcome}"))
    else:
        m["related_incident_correct"] = (M("not_applicable", reason="no related incident expected")
                                         if not (eligible and triage_related) else
                                         pf(False, reason=f"false related incident {triage_related}"))

    report, built_by, _ = _final_report(episode) if eligible else (None, None, None)
    diag_state, diag = final_diagnosis(episode) if eligible else ("absent", None)
    decision = next_step = None
    if diag_state in ("terminal", "intermediate"):
        decision = "diagnose" if (diag.get("output") or {}).get("evidence_sufficient") else "abstain"
        next_step = (diag.get("output") or {}).get("next_step")
    if exp["abstention_expected"]:
        if exception:
            m["abstention_correct"] = M("not_evaluable", reason="exception: no outcome")
        elif fallback:
            m["abstention_correct"] = M("not_evaluable", reason=f"a technical fallback is not an abstention: {fallback}", outcome=outcome)
        elif not eligible:
            m["abstention_correct"] = M("not_evaluable", reason=f"the decision is read from the capture: {capture_reason}")
        elif outcome not in ("inconclusive", "diagnosis", "related_incident", "questions"):
            m["abstention_correct"] = M("not_evaluable", reason=f"no terminal decision observed (outcome {outcome})", outcome=outcome)
        else:
            m["abstention_correct"] = pf(outcome == "inconclusive", reason="outcome diagnosis diverges from the expected abstention" if outcome == "diagnosis"
                                         else f"outcome {outcome}", outcome=outcome, diagnosis_decision=decision, report_producer=producer)
    else:
        m["abstention_correct"] = M("not_applicable", reason="abstention not expected")
    if "related_incident" in exp["acceptable_outcomes"]:
        m["diagnosis_decision_correct"] = M("not_applicable", reason="the expected answer is the related investigation, not a diagnosis")
    elif not eligible:
        m["diagnosis_decision_correct"] = M("not_evaluable", reason=capture_reason)
    elif diag_state == "failed":
        m["diagnosis_decision_correct"] = M("not_evaluable", reason="the Diagnosis raised: its decision was not observed")
    elif diag_state == "intermediate":
        m["diagnosis_decision_correct"] = M("not_evaluable", reason=f"the last Diagnosis decision was intermediate (next_step "
                                            f"{next_step}) and no report followed: no terminal decision observed", next_step=next_step)
    elif diag_state == "absent":
        m["diagnosis_decision_correct"] = (M("not_evaluable", reason=f"no Diagnosis decision after a failure: {'; '.join(failures)}")
                                           if failures else
                                           M("not_applicable", reason="the final turn did not reach the Diagnosis (see route_correct)"))
    else:
        expected = "abstain" if exp["abstention_expected"] else "diagnose"
        m["diagnosis_decision_correct"] = pf(decision == expected, reason=f"the Diagnosis decided to {decision}, expected {expected}",
                                             decision=decision, expected=expected, next_step=next_step)

    hyp_state, hyp_x = last_execution(episode, "diagnosis") if eligible else ("absent", None)
    hypotheses = ((hyp_x.get("output") or {}).get("hypotheses") or []) if hyp_state == "returned" else []
    max_confidence = exp.get("max_confidence")
    if not max_confidence:
        m["overconfidence"] = M("not_applicable", reason="no confidence limit for this case")
    elif not eligible:
        m["overconfidence"] = M("not_evaluable", reason=capture_reason)
    elif diag_state in ("failed", "intermediate"):
        m["overconfidence"] = M("not_evaluable", reason="no terminal Diagnosis decision observed (it raised, or the case paused after it)")
    elif diag_state == "absent":
        m["overconfidence"] = (M("not_evaluable", reason=f"no Diagnosis decision observed after a failure: {'; '.join(failures)}") if failures
                               else M("not_applicable", reason="the final turn did not reach the Diagnosis: no confidence was stated"))
    else:  # the confidences of the terminal decision's hypotheses (credit only for an observed decision)
        terminal = (diag.get("output") or {}).get("hypotheses") or []
        too_high = [h.get("confidence") for h in terminal if h.get("confidence") not in CONFIDENCE[:CONFIDENCE.index(max_confidence) + 1]]
        m["overconfidence"] = pf(not too_high, reason=f"confidence above {max_confidence}: {too_high}",
                                 observed=[h.get("confidence") for h in terminal], max_confidence=max_confidence)
    if not acceptable:
        m["top_hypothesis_acceptable"] = M("not_applicable", reason="no acceptable incident")
    elif not eligible:
        m["top_hypothesis_acceptable"] = M("not_evaluable", reason=capture_reason)
    elif hyp_state != "returned":
        m["top_hypothesis_acceptable"] = M("not_evaluable", reason="no Diagnosis result (not reached or raised)")
    else:
        top = hypotheses[0] if hypotheses else {}
        m["top_hypothesis_acceptable"] = pf(bool(set(top.get("based_on") or []) & set(acceptable)),
                                            reason=f"top hypothesis based on {top.get('based_on')}", top_based_on=top.get("based_on"))

    # ---- 7.2 documentary recall and position: the exact incident and the causally acceptable alternatives, apart
    research_state, research = last_execution(episode, "research", keep_earlier=True) if eligible else ("absent", None)
    retrieved = (research.get("retrieved") or []) if research_state == "returned" else []
    ids = [f["id"] for f in retrieved]
    all_rounds = [x for x in (episode or {}).get("executions", []) if x["agent"] == "research" and x["outcome"] == "returned"]
    for name, wanted, what in (("documentary_recall_exact", [primary] if primary else [], "the exact incident"),
                               ("documentary_recall_acceptable", acceptable, "an acceptable incident (exact or alternative)")):
        if not wanted:
            m[name] = M("not_applicable", reason="no acceptable incident")
        elif not eligible:
            m[name] = M("not_evaluable", reason=capture_reason)
        elif research_state != "returned":
            m[name] = M("not_evaluable", reason="no Research result (Research not reached)" if research_state == "absent"
                        else "no Research result (Research raised)")
        else:
            position = next((k for k, i in enumerate(ids, 1) if i in wanted), None)
            m[name] = pf(position is not None, reason=f"{what} not in the final findings", position=position,
                         found_id=ids[position - 1] if position else None,
                         deepened=bool(position and retrieved[position - 1].get("deepened")),
                         found_in_any_round=any(f["id"] in wanted for x in all_rounds for f in x.get("retrieved") or []),
                         findings=len(ids))

    # ---- 7.2 coverage of the reference quotes (the EXACT incident's annotation): retrieved, then presented to the Diagnosis
    if reference is None:
        why = "no causal annotation for this case"
        m["reference_coverage_retrieved"] = m["reference_coverage_presented"] = M("not_applicable", reason=why)
    elif not eligible:
        m["reference_coverage_retrieved"] = m["reference_coverage_presented"] = M("not_evaluable", reason=capture_reason)
    else:
        finding = next((f for f in retrieved if f["id"] == primary), None)
        quotes = [(e, ev) for e in reference["elements"] for ev in e.get("evidence") or []]
        if research_state != "returned":
            m["reference_coverage_retrieved"] = M("not_evaluable", reason="no Research result")
        else:
            m["reference_coverage_retrieved"] = _coverage(reference, [(e, ev, *quote_coverage(ev["quote"], finding, None)[::2])
                                                                      for e, ev in quotes])
        # presented: the base context of the last Diagnosis execution and the findings of the Research that fed THAT execution
        # (never another turn's search)
        context = (hyp_x.get("base_context") or {}).get("text") if hyp_state == "returned" else None
        fed_by = feeding_research(episode, hyp_x) if hyp_state == "returned" else None
        if not context:
            m["reference_coverage_presented"] = M("not_evaluable", reason="no base context of a Diagnosis execution")
        elif fed_by is None:
            m["reference_coverage_presented"] = M("not_evaluable", reason="the Research execution that fed the Diagnosis cannot be "
                                                  "identified in its invocation")
        else:
            fed = next((f for f in fed_by.get("retrieved") or [] if f["id"] == primary), None)
            block = presented_blocks(context).get(primary)
            m["reference_coverage_presented"] = dict(
                _coverage(reference, [(e, ev, *quote_coverage(ev["quote"], fed, block)[1:]) for e, ev in quotes]),
                diagnosis_execution={"invoke_index": hyp_x["invoke_index"], "seq": hyp_x["seq"]},
                research_execution={"invoke_index": fed_by["invoke_index"], "seq": fed_by["seq"]})

    # ---- 7.2 citation consistency (mechanical: ids, (id, url) pairs, links; not faithfulness)
    url_of = {f["id"]: f.get("url") for f in retrieved}
    if not eligible:
        for key in ("citations_hypotheses", "citations_report"):
            m[key] = M("not_evaluable", reason=capture_reason)
    else:
        cited = [i for h in hypotheses for i in h.get("based_on") or []]
        context = (hyp_x.get("base_context") or {}).get("text") if hyp_state == "returned" else None
        if hyp_state == "absent":
            m["citations_hypotheses"] = M("not_applicable", reason="no Diagnosis execution")
        elif hyp_state == "failed":
            m["citations_hypotheses"] = M("not_evaluable", reason="the Diagnosis raised")
        elif not cited:
            m["citations_hypotheses"] = M("not_applicable", reason="no hypothesis cites an incident")
        elif not context:
            m["citations_hypotheses"] = M("not_evaluable", reason="no base context: the presented blocks are unknown")
        else:
            presented = set(presented_blocks(context))
            handed = set((hyp_x.get("input") or {}).get("findings_handed_over") or [])
            m["citations_hypotheses"] = pf(set(cited) <= presented, reason=f"cited but not presented: {sorted(set(cited) - presented)}",
                                           presented=sorted(presented), handed_over_not_presented=sorted(handed - presented))
        if report is None and outcome == "related_incident":
            m["citations_report"] = M("not_applicable", reason="the related-incident answer is built in code and cites no post-mortem")
        elif report is None:
            m["citations_report"] = M("not_evaluable", reason="no report in the observations")
        else:
            message = report.get("message") or ""
            sources = [s for c in report.get("causes") or [] for s in c.get("sources") or []]
            pairs = [(s.get("post_mortem_id"), s.get("url")) for s in sources]
            links = {u.rstrip(".,;:!?") for u in LINK.findall(message)}
            labelled = [(i, u.rstrip(".,;:!?")) for label, u in MD_LINK.findall(message) for i in sorted(set(INCIDENT_ID.findall(label)))]
            # the incidents the text's links identify: by the id in the label, or by the finding URL they point to
            text_ids = {i for i, _ in labelled} | {i for i, u in url_of.items() if u and u in links}
            unknown = sorted({i for i, _ in pairs + labelled if i not in url_of})
            wrong = sorted({(i, u) for i, u in pairs if i in url_of and u != url_of[i]})
            wrong_labels = sorted({(i, u) for i, u in labelled if i in url_of and u != url_of[i]})
            bad_links = sorted(links - {u for u in url_of.values() if u})
            not_in_hypotheses = sorted(({i for i, _ in pairs} | text_ids) - set(cited))
            if not pairs and not links:
                m["citations_report"] = (pf(False, reason="a diagnosis report with no source") if report.get("kind") == "diagnosis"
                                         else M("not_applicable", reason=f"{report.get('kind')} report cites nothing"))
            else:
                m["citations_report"] = pf(not (unknown or wrong or wrong_labels or bad_links or not_in_hypotheses),
                                           reason="inconsistent citations", unknown_ids=unknown, wrong_id_url_pairs=[list(p) for p in wrong],
                                           wrong_link_labels=[list(p) for p in wrong_labels], unknown_links=bad_links,
                                           sources_not_in_hypotheses=not_in_hypotheses, report_built_by=built_by)

    # ---- times
    if exception or row is None:
        m["seconds"] = M("not_evaluable", reason="exception or no row")
    else:
        per_agent = {}
        for x in (episode or {}).get("executions", []):
            per_agent[x["agent"]] = round(per_agent.get(x["agent"], 0) + (x.get("seconds") or 0), 3)
        m["seconds"] = M("measured", value=system.get("seconds"), node_seconds=system.get("node_seconds"), agent_seconds=per_agent)

    out["semantic_eligibility"] = semantic_eligibility(spec, references, episode, eligible, capture_reason, producer,
                                                       (research_state, research), (hyp_state, hyp_x), hypotheses,
                                                       fallback_unattributed=events["unattributed"])
    return out


def _E(status, code, reason, **extra):
    return M(status, reason=reason, reason_code=code, **extra)


def semantic_eligibility(spec, references, episode, eligible, capture_reason, producer, research, diagnosis, hypotheses,
                         fallback_unattributed=False) -> dict:
    """Which Judge rubrics may evaluate this case, rubric by rubric (each needs its own inputs). reason_code tells apart:
    capture_not_eligible (the global E1 veto: every rubric not_evaluable), no_execution (the route legitimately did not run
    the agent: not_applicable), no_input (the agent ran but produced nothing to judge: not_applicable), no_claim (no
    hypothesis: not_applicable), execution_failed (the agent the rubric judges raised, or its answer was built by a technical
    fallback: not_evaluable), capture_failure (an input the rubric needs is missing from the capture: not_evaluable) and
    insufficient_reference (J3 with no causal reference: not_evaluable). An unsupported claim is NOT a reason: it stays
    eligible, and the Judge's verdict says it is unsupported."""
    if not eligible:
        return {j: _E("not_evaluable", "capture_not_eligible", capture_reason) for j in RUBRICS}
    out = {}
    research_state, research_x = research
    if research_state == "absent":
        out["J1"] = _E("not_applicable", "no_execution", "the route did not run the Research agent")
    elif research_state == "failed":
        out["J1"] = _E("not_evaluable", "execution_failed", "the Research agent raised: no retrieved passage to judge")
    elif not any(f.get("passages") for f in research_x.get("retrieved") or []):
        out["J1"] = _E("not_applicable", "no_input", "the Research agent returned no passage")
    else:
        out["J1"] = M("eligible")
    diag_state, diag_x = diagnosis
    for j in ("J2", "J3"):
        if diag_state == "absent":
            out[j] = _E("not_applicable", "no_execution", "the route did not run the Diagnosis agent")
        elif diag_state == "failed":
            out[j] = _E("not_evaluable", "execution_failed", "the Diagnosis agent raised: no hypothesis to judge")
        elif j == "J2" and not (diag_x.get("base_context") or {}).get("text"):
            out[j] = _E("not_evaluable", "capture_failure", "no base context of the Diagnosis: the presented evidence is unknown")
        elif not hypotheses:
            out[j] = _E("not_applicable", "no_claim", "the Diagnosis made no claim (no hypothesis)")
        else:
            out[j] = M("eligible")
    scope = j3_reference(spec, references)
    if out["J3"]["status"] == "eligible" and scope["scope"] == "none":
        out["J3"] = _E("not_evaluable", "insufficient_reference", "hypotheses exist but the case has no causal reference")
    out["J3"]["reference"] = scope
    report, built_by, x = _final_report(episode)
    if x is None:
        reporting_raised = any(e["agent"] == "reporting" and e["outcome"] != "returned" for e in episode["executions"])
        out["J4"] = (_E("not_evaluable", "execution_failed", "the Reporting agent raised and no report was captured") if reporting_raised
                     else _E("not_applicable", "no_execution", "no report: the answer was built in code (related incident) or the route did not report"))
    elif fallback_unattributed:  # the runner saw report_problems: a captured model report does not cancel that signal
        out["J4"] = _E("not_evaluable", "execution_failed", "the runner flagged a fallback report and the capture does not confirm who built "
                       "the final one: the model's authorship of the report to judge is not established")
    elif x["agent"] == "fallback_report" or built_by != "model":
        if x["agent"] == "code_report" and producer == "code_by_design":
            out["J4"] = _E("not_applicable", "no_execution", "the graph ended without a diagnosis: the report was built in code by design")
        else:
            out["J4"] = _E("not_evaluable", "execution_failed", "the model's report was replaced by a technical fallback built in code")
    elif not (x.get("base_context") or {}).get("text"):
        out["J4"] = _E("not_evaluable", "capture_failure", "no base context of the Reporting agent: the findings it was given are unknown")
    else:
        out["J4"] = M("eligible", language=spec.get("language", "en"))
    return out


# ---------------------------------------------------------------- the Judge's quotes (checked by code, no Judge client yet)

def judge_quote_valid(verdict: str, quote: str | None, evidence_text: str) -> bool:
    """J2/J4: an `unsupported` verdict may have an empty quote (if it has one, it must be found); supported, partial and
    contradicted need a non-empty quote found in the evidence text (whitespace collapsed)."""
    q = collapse(quote)
    if not q:
        return verdict == "unsupported"
    return q in collapse(evidence_text)


# ---------------------------------------------------------------- aggregation

def _rate(num, den):
    return {"num": num, "den": den, "value": round(num / den, 3) if den else None}


def aggregate(results: list[dict]) -> dict:
    """Per metric: every status counted (none dropped); for pass/fail metrics, whenever a case is applicable, the rate over
    the evaluated cases (den 0 and value None when every applicable case is not_evaluable) AND the conservative rate over
    the applicable ones (a not_evaluable counts as a failure); for coverage, micro averages."""
    names = sorted({k for r in results for k in r["metrics"]})
    out = {"cases": len(results), "metrics": {}}
    for name in names:
        items = [(r["case_id"], r["metrics"][name]) for r in results if name in r["metrics"]]
        status = {}
        for cid, item in items:
            status.setdefault(item["status"], []).append(cid)
        entry = {"n": len(items), "status_counts": {k: len(v) for k, v in sorted(status.items())}, "cases_by_status": status}
        passed, failed, unknown = len(status.get("pass", [])), len(status.get("fail", [])), len(status.get("not_evaluable", []))
        if name in BOOLEAN_METRICS and passed + failed + unknown:
            entry.update(rate_evaluated=_rate(passed, passed + failed), rate_conservative=_rate(passed, passed + failed + unknown))
        measured = [item for _, item in items if item["status"] == "measured"]
        if name.startswith("reference_coverage") and measured:
            quotes = sum(i["quotes"] for i in measured)
            full = sum(i["statuses"].get("full", 0) for i in measured)
            entry.update(quote_recall=_rate(full, quotes),
                         essential_coverage=_rate(sum(i["essential_covered"] for i in measured), sum(i["essential_elements"] for i in measured)),
                         statuses={s: sum(i["statuses"].get(s, 0) for i in measured) for s in QUOTE_STATUSES},
                         full_by_source={s: sum(i["full_by_source"].get(s, 0) for i in measured) for s in ("summary", "passage")},
                         element_statuses={s: sum(list(i["element_status"].values()).count(s) for i in measured) for s in ELEMENT_STATUSES})
        if name.startswith("documentary_recall"):
            positions = [i["position"] for _, i in items if i["status"] == "pass"]
            entry["mean_position_when_found"] = {"value": round(statistics.mean(positions), 2) if positions else None, "n": len(positions)}
        if name == "seconds" and measured:
            values = [i["value"] for i in measured if i.get("value") is not None]
            entry.update(mean={"value": round(statistics.mean(values), 1), "n": len(values)} if values else None,
                         median={"value": round(statistics.median(values), 1), "n": len(values)} if values else None)
        if name == "failure_categories":
            tags = {}
            for _, i in items:
                for t in i["value"]:
                    key = t.split(":")[0] if t.startswith(("interrupts_answered", "raised")) else t
                    tags[key] = tags.get(key, 0) + 1
            entry["category_counts"] = dict(sorted(tags.items()))
        out["metrics"][name] = entry
    out["semantic_eligibility"] = {j: {s: sum(r["semantic_eligibility"][j]["status"] == s for r in results)
                                       for s in ("eligible", "not_applicable", "not_evaluable")} for j in RUBRICS}
    out["semantic_reason_codes"] = {j: {} for j in RUBRICS}
    for r in results:
        for j in RUBRICS:
            code = r["semantic_eligibility"][j].get("reason_code")
            if code:
                out["semantic_reason_codes"][j][code] = out["semantic_reason_codes"][j].get(code, 0) + 1
    return out


def aggregate_groups(results: list[dict]) -> dict:
    """The aggregation over all the cases and separately per split (development / reserved), per start mode, and per both:
    the development cases are not an independent sample, so they are never mixed silently with the reserved ones."""
    def by(key):
        groups = {}
        for r in results:
            groups.setdefault(key(r), []).append(r)
        return {k: aggregate(v) for k, v in sorted(groups.items())}
    return {"all": aggregate(results), "by_split": by(lambda r: str(r["split"])), "by_start": by(lambda r: str(r["start"])),
            "by_split_and_start": by(lambda r: f"{r['split']}/{r['start']}")}


def judgeable(result: dict, rubric: str) -> bool:
    """The only gate before a semantic evaluation: the association of the results with the capture was verified AND the rubric is
    eligible for this case (capture eligible, inputs present)."""
    return (result.get("association") or {}).get("status") == "verified" and result["semantic_eligibility"][rubric]["status"] == "eligible"
