"""Passive observers of the E7 lab: what the agents received and returned, for the evaluation, with no change to them.

No HTTP, no timestamps to associate anything, no tokens, no model reasoning. Observation happens at the call points the graph
really uses, by replacing the module attribute with a wrapper that calls the original ONCE with the same arguments and gives
back its result, or raises its exception, unchanged:

    triage      agents.triage.node.run_agent           (the name triage_node calls)
    research    agents.orchestration.graph.run_research
    diagnosis   agents.diagnosis.agent.run_agent       (graph._run_diagnosis calls it and drops the message history)
    reporting   agents.reporting.node.run_reporting_agent
    graph       agents.orchestration.graph.build_graph (the compiled graph comes back inside a RecordingGraph)

Identity is explicit, never inferred: RecordingGraph numbers the episode (one investigation = one thread of one graph) and the
invocation (0 = the first invoke, k = the k-th resume); the wrapper of each agent numbers the executions (`seq` in the episode,
`n` per agent). A retried execution (the graph's retry policy, a second call after an exception) is simply another execution.

Two different kinds of evidence are kept apart:
    retrieved      what the Research agent returned (findings and passages), as found
    base_context   the BASE context of the Diagnosis and the Reporting agents: the first user message of the history they
                   return, after their own cuts. It is NOT the whole conversation with the model: the later turns (the model's
                   answers, the corrections) are only counted, and the corrections are counted twice: `corrections_built`
                   (every correction the agent appended) and `corrections_sent` (those that were really followed by a model
                   answer: the last one of a failed run is built and never sent)

Not everything is produced by a model: `produced_by` says "code" for the report built in code by the graph (`code_report`) and
for the fallback report built by the Reporting node after its agent raised (`fallback_report`); a Reporting execution that
returned `problems` carries `fallback: true` (the fallback was built inside the agent).

Functional success and capture success are different things. `outcome` is what the agent did (returned / raised). `capture_complete`
says whether everything about that execution was recorded; an episode with an incomplete execution or invocation, a capture error,
a missed execution, an overlapping invocation, a returned execution without its required evidence (REQUIRED), a `[MASK_FAILED]`
anywhere in it, an orphan execution in the run, or a run rejected by the isolation controls is `eligible_for_semantic_eval: false`
with its reasons. Eligibility is computed in to_json on the record AS EXPORTED (after the last mask). A Reporting execution whose
report was built in code after invalid answers has `report_produced_by: "code"`. A raised Diagnosis/Reporting execution has
`corrections: {"observable": false, "built": null, "sent": null}`: unknown, never 0. Hashes: `original_text_sha256` is of the text
before masking, `exported_text_sha256` of the text as exported. One recorder follows ONE
active invocation at a time (no concurrency support): an overlap is detected and marks the episodes involved as ineligible.

A capture failure never reaches the agent: every capture step is guarded and only noted in `capture_errors` (the type of the
error, nothing else). Every string is masked BEFORE it is stored (the system's own redaction, then a backstop of patterns),
and the final export masks again; if masking itself fails the string is dropped, never kept.
"""
from __future__ import annotations

import functools
import hashlib
import inspect
import json
import re
import time

SCHEMA = "e7lab.observations.v1"
ACTIVE = None  # the Recorder of this process (set by e7_run)
MAX_ERROR_CHARS = 300

# A second line of defence after the system's redaction: shapes of keys and credentials that must never reach a file.
BACKSTOP = re.compile(r"nvapi-[A-Za-z0-9_\-]{8,}|sk-[A-Za-z0-9_\-]{16,}|Bearer\s+[A-Za-z0-9._\-]{8,}"
                      r"|(?i:(?:api[_-]?key|authorization|secret|password)\s*[:=]\s*)\S+")


def mask(value, redact=None):
    """The value with every string masked: redact(text) first (the system's own function), then the backstop patterns.
    A string whose masking raises is replaced by a fixed marker."""
    if isinstance(value, str):
        try:
            text = redact(value) if redact else value
            return BACKSTOP.sub("[REDACTED]", text)
        except Exception:  # noqa: BLE001 - fail closed: the original text is never kept
            return "[MASK_FAILED]"
    if isinstance(value, dict):  # the keys too; two keys that mask to the same text are both kept (suffix ~2, ~3...)
        out = {}
        for k, v in value.items():
            key = mask(str(k), redact)
            if key in out:
                n = 2
                while f"{key}~{n}" in out:
                    n += 1
                key = f"{key}~{n}"
            out[key] = mask(v, redact)
        return out
    if isinstance(value, (list, tuple, set)):
        return [mask(v, redact) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return mask(str(value), redact)


def _dump(value):
    """A detached JSON-like copy (models through model_dump), so later changes of the original cannot alter the record."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.loads(json.dumps(value, default=str))


def _sha(text) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _bound(fn, args, kwargs) -> dict:
    return dict(inspect.signature(fn).bind_partial(*args, **kwargs).arguments)


def _findings(findings) -> list:
    """The findings of the Research agent as retrieved: ids, title, url, deepened, and each passage with a local id."""
    out = []
    for i, f in enumerate(findings or [], 1):
        out.append({"id": f.get("post_mortem_id"), "title": f.get("title"), "url": f.get("url"), "deepened": f.get("deepened"),
                    "summary": f.get("summary"), "why": f.get("why"),
                    "passages": [{"pid": f"F{i}.P{k}", "section": p.get("section"), "origin": p.get("origin"),
                                  "query_source": p.get("query_source"), "content": p.get("content")}
                                 for k, p in enumerate(f.get("passages") or [], 1)]})
    return out


def _base_context(messages) -> dict | None:
    """The BASE context of an agent that keeps a history [system, user, (assistant, user)*, assistant?]: the first user message
    (the context after the agent's own cuts) in full, the system prompt only as a hash, the number of turns, and the corrections
    built vs sent. A correction was sent only if a model answer follows it in the history."""
    if not messages or len(messages) < 2:
        return None
    system, first_user = messages[0], messages[1]
    text = first_user.get("content") or ""
    later = messages[2:]
    built = [i for i, m in enumerate(later) if m.get("role") == "user"]
    sent = [i for i in built if any(m.get("role") == "assistant" for m in later[i + 1:])]
    return {"scope": "base context: first user message after the agent's own cuts; later turns and corrections not included",
            "text": text, "original_text_sha256": _sha(text),  # of the text BEFORE masking (exported_text_sha256: of `text` as exported)
            "system_prompt_original_sha256": _sha(system.get("content") or ""),
            "turns": sum(m.get("role") == "assistant" for m in messages),
            "corrections_built": len(built), "corrections_sent": len(sent)}


def _triage(args, result):
    return {"input": {"description": args["user_message"]}, "output": _dump(result)}


def _research(args, result):
    return {"input": {"description": args.get("description"), "symptoms": list(args.get("symptoms") or []),
                      "request": args.get("request"), "refinement": args.get("previous") is not None},
            "retrieved": _findings((result or {}).get("findings"))}


def _diagnosis(args, result):
    diagnosis, messages = result
    triage = args.get("triage") or {}
    return {"input": {"description": args.get("description"), "research_round": args.get("research_round"),
                      "max_rounds": args.get("max_rounds"), "previous_requests": list(args.get("previous_requests") or []),
                      "triage": {k: triage.get(k) for k in ("affected_service", "symptoms", "category", "triggers")},
                      "findings_handed_over": [f.get("post_mortem_id") for f in args.get("findings") or []]},
            "output": _dump(diagnosis), "base_context": _base_context(messages)}


def _reporting(args, result):
    report, messages, attempts, problems = result
    state = args.get("state") or {}
    return {"input": {"incident_id": state.get("incident_id"),
                      "findings_handed_over": [f.get("post_mortem_id") for f in state.get("findings") or []]},
            "output": _dump(report), "attempts": attempts, "problems": _dump(problems), "fallback": bool(problems),
            "fallback_scope": "inside the Reporting agent (built in code after invalid answers)" if problems else None,
            "report_produced_by": "code" if problems else "model",  # the model was called, but this REPORT was built in code
            "base_context": _base_context(messages)}


def _code_report(args, result):
    """The report the graph builds in code (no model): when there is no diagnosis, or as a stand-in for the Reporting agent."""
    state = args.get("state") or {}
    return {"input": {"incident_id": state.get("incident_id"), "diagnosis_present": state.get("diagnosis") is not None,
                      "findings_handed_over": [f.get("post_mortem_id") for f in state.get("findings") or []]},
            "output": _dump((result or {}).get("report") if isinstance(result, dict) else result), "model_called": False}


def _fallback_report(args, result):
    """The fallback report the Reporting NODE builds in code after its agent raised: outside the agent."""
    state = args.get("state") or {}
    return {"input": {"incident_id": state.get("incident_id"),
                      "findings_handed_over": [f.get("post_mortem_id") for f in state.get("findings") or []]},
            "output": _dump(result), "model_called": False}


def _inputs_only(agent, args):
    """What can be said of the call when it raised: the arguments, no result and no history. For the agents that correct the
    model, how many corrections were built or sent is UNKNOWN (no history came back): None, never 0."""
    out = {"input": _dump({k: v for k, v in args.items() if k in ("description", "user_message", "symptoms", "request",
                                                                "research_round", "max_rounds")})}
    if agent in ("diagnosis", "reporting"):
        out["corrections"] = {"observable": False, "built": None, "sent": None}
    return out


PROJECTORS = {"triage": _triage, "research": _research, "diagnosis": _diagnosis, "reporting": _reporting,
              "code_report": _code_report, "fallback_report": _fallback_report}
CODE_AGENTS = ("code_report", "fallback_report")  # produced by code, not by a model


class Recorder:
    def __init__(self, redact=None):
        self._redact = redact
        self.episodes: dict = {}
        self.unattached: list = []
        self.capture_errors: list = []
        self.missed: list = []  # executions / invocations whose recording could not even start
        self.current = None  # (episode, invocation) while a recorded graph is running: ONE active invocation per recorder

    def _safe(self, where, fn, *args):
        try:
            return fn(*args)
        except Exception as error:  # noqa: BLE001 - a capture failure is noted, never raised into the agent
            self.capture_errors.append({"where": where, "error": type(error).__name__, "episode": self._episode_id()})
            return None

    def _episode_id(self):
        return self.current[0]["id"] if self.current else None

    def missed_start(self, kind, name):
        """The recording of an execution or invocation could not start: it is missing from the record, and its episode ineligible."""
        self.missed.append({"kind": kind, "name": name, "episode": self._episode_id()})

    def _mask(self, value):
        return mask(value, self._redact)

    # ---- graph level: episodes and invocations
    def begin_invoke(self, graph_key, input, config):
        thread = ((config or {}).get("configurable") or {}).get("thread_id")
        key = (graph_key, thread)
        episode = self.episodes.get(key)
        if episode is None:
            episode = {"id": f"E{len(self.episodes) + 1}", "thread_id": self._mask(thread), "invocations": [],
                       "executions": [], "overlap": False, "_n": {}}
            self.episodes[key] = episode
        invocation = {"index": len(episode["invocations"]), "resumed": type(input).__name__ == "Command", "outcome": "running",
                      "capture_complete": False}
        episode["invocations"].append(invocation)
        if self.current is not None:  # a second invocation while another one is active: this recorder cannot tell them apart
            episode["overlap"] = self.current[0]["overlap"] = True
        previous, self.current = self.current, (episode, invocation)
        return previous, invocation

    def end_invoke(self, invocation, out, error):
        if error is not None:
            invocation.update(outcome="raised", error=self._error(error))
        else:
            invocation["outcome"] = "returned"
            interrupts = out.get("__interrupt__") if isinstance(out, dict) else None
            invocation["interrupted"] = bool(interrupts)
            if interrupts:
                invocation["interrupts"] = self._mask([_dump(getattr(i, "value", i)) for i in interrupts])
        invocation["capture_complete"] = True

    def _error(self, error):
        return {"type": type(error).__name__, "message": self._mask(str(error))[:MAX_ERROR_CHARS]}

    # ---- agent level: executions
    def begin(self, agent):
        episode, invocation = self.current if self.current else (None, None)
        if episode is None:
            execution = {"seq": len(self.unattached), "agent": agent, "n": None, "invoke_index": None, "outcome": "running",
                         "produced_by": "code" if agent in CODE_AGENTS else "model", "capture_complete": False}
            self.unattached.append(execution)
        else:
            episode["_n"][agent] = episode["_n"].get(agent, 0) + 1
            execution = {"seq": len(episode["executions"]), "agent": agent, "n": episode["_n"][agent],
                         "invoke_index": invocation["index"], "outcome": "running",
                         "produced_by": "code" if agent in CODE_AGENTS else "model", "capture_complete": False}
            episode["executions"].append(execution)
        return execution, time.perf_counter()

    def end_ok(self, token, agent, fn, args, kwargs, result):
        execution, t0 = token
        execution.update(outcome="returned", seconds=round(time.perf_counter() - t0, 3))
        execution.update(self._mask(PROJECTORS[agent](_bound(fn, args, kwargs), result)))
        execution["capture_complete"] = "[MASK_FAILED]" not in json.dumps(execution, default=str)
        return True

    def end_error(self, token, agent, fn, args, kwargs, error):
        execution, t0 = token
        execution.update(outcome="raised", seconds=round(time.perf_counter() - t0, 3), error=self._error(error))
        execution.update(self._mask(_inputs_only(agent, _bound(fn, args, kwargs))))
        execution["capture_complete"] = "[MASK_FAILED]" not in json.dumps(execution, default=str)
        return True

    # ---- export
    def to_json(self, extra=None, rejected=()) -> dict:
        """The observations, masked once more as the last gate before they are persisted; THEN, on that masked copy, the
        eligibility of every episode for semantic evaluation. `rejected`: the reasons the whole run was rejected by the isolation
        controls (origin violation, offline breach): a rejected run's episodes are never eligible."""
        episodes = [{k: v for k, v in e.items() if not k.startswith("_")} for e in self.episodes.values()]
        data = mask({"schema": SCHEMA, **(extra or {}), "episodes": episodes, "unattached": self.unattached,
                     "missed": self.missed, "capture_errors": self.capture_errors}, self._redact)
        unattributed = any(c["episode"] is None for c in data["capture_errors"] + data["missed"])
        for e in data["episodes"]:
            for x in e["executions"]:
                if isinstance(x.get("base_context"), dict):
                    x["base_context"]["exported_text_sha256"] = _sha(x["base_context"].get("text"))
            reasons = [f"run rejected by the isolation controls ({'; '.join(rejected)})"] if rejected else []
            if e["overlap"]:
                reasons.append("overlapping invocations: the recorder follows one active invocation at a time")
            if any(not x["capture_complete"] for x in e["executions"]):
                reasons.append("an execution was not fully captured")
            missing = [f"{x['agent']}#{x['n']}" for x in e["executions"] if x["outcome"] == "returned" and _missing_evidence(x)]
            if missing:
                reasons.append(f"required evidence missing: {missing}")
            if any(not i["capture_complete"] or i["outcome"] == "running" for i in e["invocations"]):
                reasons.append("an invocation did not finish being captured")
            if "[MASK_FAILED]" in json.dumps(e):
                reasons.append("masking failed on part of the record")
            if any(c["episode"] == e["id"] for c in data["capture_errors"]):
                reasons.append("a capture error happened in it")
            if any(c["episode"] == e["id"] for c in data["missed"]):
                reasons.append("an execution or invocation could not be recorded")
            if unattributed:
                reasons.append("a capture failure that cannot be attributed to an episode")
            if data["unattached"]:
                reasons.append("orphan executions (outside any recorded invocation) cannot be attributed safely")
            e["eligible_for_semantic_eval"], e["ineligible_reasons"] = not reasons, reasons
        data["capture"] = {"complete": not (rejected or data["capture_errors"] or data["missed"] or data["unattached"]
                                            or any(not e["eligible_for_semantic_eval"] for e in data["episodes"])),
                           "rejected_by_isolation": list(rejected), "episodes": len(data["episodes"]),
                           "episodes_eligible": sum(e["eligible_for_semantic_eval"] for e in data["episodes"]),
                           "capture_errors": len(data["capture_errors"]), "missed": len(data["missed"]),
                           "unattached": len(data["unattached"])}
        return data


# the evidence a RETURNED execution must carry to be judged (checked on the masked record)
REQUIRED = {"triage": ("output",), "research": ("retrieved",), "diagnosis": ("output", "base_context"),
            "reporting": ("output", "base_context"), "code_report": ("output",), "fallback_report": ("output",)}


def _missing_evidence(execution) -> bool:
    return any(execution.get(key) is None for key in REQUIRED.get(execution["agent"], ()))

def observe(owner, name, agent, recorder):
    """Replaces owner.name by a wrapper that records the call and changes nothing. Returns the function that undoes it."""
    original = getattr(owner, name)

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        token = recorder._safe("begin", recorder.begin, agent)
        if token is None:
            recorder.missed_start("execution", agent)
        try:
            result = original(*args, **kwargs)
        except BaseException as error:
            if token:
                recorder._safe("end_error", recorder.end_error, token, agent, original, args, kwargs, error)
            raise
        if token:
            recorder._safe("end_ok", recorder.end_ok, token, agent, original, args, kwargs, result)
        return result

    wrapper.__e7_original__ = original
    setattr(owner, name, wrapper)
    return lambda: setattr(owner, name, original)


class RecordingGraph:
    """The compiled graph with the same behaviour: invoke goes straight to the real graph (same arguments, same result or
    exception); everything else (get_state, ...) is the real graph's own."""

    def __init__(self, inner, recorder):
        self._inner, self._recorder = inner, recorder

    def invoke(self, input, *args, **kwargs):
        config = args[0] if args else kwargs.get("config")
        state = self._recorder._safe("begin_invoke", self._recorder.begin_invoke, id(self._inner), input, config)
        if state is None:
            self._recorder.missed_start("invocation", "graph")
        try:
            out = self._inner.invoke(input, *args, **kwargs)
        except BaseException as error:
            self._finish(state, None, error)
            raise
        self._finish(state, out, None)
        return out

    def _finish(self, state, out, error):
        if state is None:  # the capture of this invocation failed: nothing to close
            return
        previous, invocation = state
        self._recorder._safe("end_invoke", self._recorder.end_invoke, invocation, out, error)
        self._recorder.current = previous

    def __getattr__(self, name):
        return getattr(self._inner, name)


def install_observers(recorder) -> list:
    """Wrap the call points of the evaluated system (the four agents, the two reports built in code, the graph) (imports them, so the caller must have configured the clients first).
    Returns the undo functions."""
    import agents.diagnosis.agent as diagnosis_agent
    import agents.orchestration.graph as graph
    import agents.reporting.node as reporting_node
    import agents.triage.node as triage_node

    undo = [observe(graph, "code_report_node", "code_report", recorder),
            observe(reporting_node, "fallback_report", "fallback_report", recorder),
            observe(triage_node, "run_agent", "triage", recorder),
            observe(graph, "run_research", "research", recorder),
            observe(diagnosis_agent, "run_agent", "diagnosis", recorder),
            observe(reporting_node, "run_reporting_agent", "reporting", recorder)]
    build_graph = graph.build_graph

    @functools.wraps(build_graph)
    def recording_build_graph(*args, **kwargs):
        return RecordingGraph(build_graph(*args, **kwargs), recorder)

    graph.build_graph = recording_build_graph
    undo.append(lambda: setattr(graph, "build_graph", build_graph))
    return undo
