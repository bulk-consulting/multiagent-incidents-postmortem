"""Unit tests of e7_observe with stand-in agents (no evaluated system, no network): the wrapper changes nothing, a capture
failure never reaches the agent, secrets are masked before storage, identities are explicit, retrieved evidence and the base
context are different records, functional success is not capture success, and the checks can tell a harmful wrapper from a harmless one.

Run:  <venv python> -I -B e7lab/tests/test_observe_unit.py
"""
import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_observe as ob  # noqa: E402
from e7_check import Checker  # noqa: E402

checker = Checker()
SECRET_KEY, SECRET_BEARER, SECRET_VALUE = "nvapi-FAKEFAKEFAKE1234567890", "Bearer abcdefghij123456", "TOPSECRETVALUE"


class Model:  # stands in for a pydantic result
    def __init__(self, **fields):
        self.fields = fields

    def model_dump(self, mode="json"):
        return copy.deepcopy(self.fields)


def redact(text):
    return text.replace(SECRET_VALUE, "[known secret]")


def make(fn_triage=None, fn_research=None, fn_diagnosis=None, fn_reporting=None):
    def triage(user_message):
        return Model(symptoms=["s"], enough_information=True, note=user_message)

    def research(description, symptoms, request, previous):
        return {"findings": [{"post_mortem_id": "DAN-1", "title": "T", "url": "u", "deepened": True, "summary": "sum",
                              "passages": [{"section": "Root cause", "content": "FULL PASSAGE " + "x" * 50, "origin": "deep"}]}]}

    def diagnosis(description, triage, findings, research_round, max_rounds, previous_requests):
        messages = [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "CUT CONTEXT for DAN-1"},
                    {"role": "assistant", "content": "bad"}, {"role": "user", "content": "fix it"},
                    {"role": "assistant", "content": "good"}]
        return Model(next_step="report"), messages

    def reporting(state):
        return Model(kind="inconclusive"), [{"role": "system", "content": "S"}, {"role": "user", "content": "REPORT CONTEXT"},
                                            {"role": "assistant", "content": "x"}], 1, ["a problem"]
    return SimpleNamespace(run_triage=fn_triage or triage, run_research=fn_research or research,
                           run_diagnosis=fn_diagnosis or diagnosis, run_reporting=fn_reporting or reporting)


def wrapped(agents, recorder):
    for name, agent in (("run_triage", "triage"), ("run_research", "research"), ("run_diagnosis", "diagnosis"),
                        ("run_reporting", "reporting")):
        ob.observe(agents, name, agent, recorder)
    return agents


print("1. The wrapper changes nothing")
rec = ob.Recorder(redact=redact)
agents = wrapped(make(), rec)
args = {"findings": [{"post_mortem_id": "DAN-1"}], "triage": {"symptoms": ["s"]}}
before = copy.deepcopy(args)
sentinel = object()
seen = []
plain = make(fn_research=lambda d, s, r, p: seen.append((d, s, r, p)) or sentinel)
wrapped(plain, rec)
result = plain.run_research("desc", ["a"], "req", None)
checker.check("returns the very same object, calls the original once with the same arguments",
              result is sentinel and seen == [("desc", ["a"], "req", None)])
agents.run_diagnosis("d", args["triage"], args["findings"], 1, 3, [])
checker.check("the arguments are not mutated by the observation", args == before)


class Boom(Exception):
    pass


error = Boom("original failure")


def raiser(*a, **k):
    raise error


failing = wrapped(make(fn_research=raiser), rec)
try:
    failing.run_research("d", [], "", None)
    raised = None
except BaseException as caught:  # noqa: BLE001
    raised = caught
checker.check("an exception propagates: the same object, the same type", raised is error and type(raised) is Boom)
checker.check("the raised execution is recorded as raised, with its type", rec.unattached[-1]["outcome"] == "raised"
              and rec.unattached[-1]["error"]["type"] == "Boom")

print("\n2. A capture failure never reaches the agent")
broken = ob.Recorder(redact=redact)
broken.begin = broken.end_ok = broken.end_error = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("capture broke"))
agents2 = wrapped(make(), broken)
checker.check("begin/end failing: the result is the original's", agents2.run_triage("m").fields["note"] == "m")
agents3 = wrapped(make(fn_research=raiser), broken)
try:
    agents3.run_research("d", [], "", None)
    propagated = None
except BaseException as caught:  # noqa: BLE001
    propagated = caught
checker.check("begin/end_error failing: the original exception still propagates", propagated is error)
saved = dict(ob.PROJECTORS)
ob.PROJECTORS["triage"] = lambda *a: (_ for _ in ()).throw(ValueError("projection broke"))
rec4 = ob.Recorder(redact=redact)
agents4 = wrapped(make(), rec4)
agents4.run_triage("m")
ob.PROJECTORS.update(saved)
checker.check("a projection failing is noted (type only) and the result is untouched",
              [(c["where"], c["error"]) for c in rec4.capture_errors] == [("end_ok", "ValueError")]
              and rec4.unattached[0]["outcome"] == "returned")

print("\n3. Secrets are masked before they are stored")
rec5 = ob.Recorder(redact=redact)
agents5 = wrapped(make(), rec5)
agents5.run_triage(f"my key is {SECRET_KEY}, header {SECRET_BEARER}, internal {SECRET_VALUE}")
text = json.dumps(rec5.to_json())
checker.check("key shape, bearer token and the system's known secret are gone from the export",
              SECRET_KEY not in text and SECRET_BEARER not in text and SECRET_VALUE not in text and "[REDACTED]" in text)
checker.check("masked at capture time too (before export)", SECRET_KEY not in json.dumps(rec5.unattached))
checker.check("a masking failure drops the string instead of keeping it",
              ob.mask("keep me", lambda t: (_ for _ in ()).throw(RuntimeError("x"))) == "[MASK_FAILED]")
err_rec = ob.Recorder(redact=redact)
failing2 = wrapped(make(fn_research=lambda *a: (_ for _ in ()).throw(Boom(f"leaked {SECRET_KEY}"))), err_rec)
try:
    failing2.run_research("d", [], "", None)
except Boom:
    pass
checker.check("a secret inside an exception message is masked", SECRET_KEY not in json.dumps(err_rec.to_json()))

print("\n4. Identities are explicit")


class FakeGraph:
    def __init__(self, agents, interrupt_first=True):
        self.agents, self.calls, self.interrupt_first = agents, 0, interrupt_first

    def invoke(self, input, config=None, **kw):
        self.calls += 1
        self.agents.run_triage("m")
        if self.calls == 1:
            self.agents.run_research("d", [], "", None)
            self.agents.run_diagnosis("d", {}, [], 1, 3, [])
            return {"__interrupt__": [SimpleNamespace(value={"questions": ["which service?"]})]}
        self.agents.run_reporting({"incident_id": "I"})
        return {"report": 1}

    def get_state(self, config):
        return "state"


class Command:  # the class NAME is what the recorder looks for
    def __init__(self, resume):
        self.resume = resume


rec6 = ob.Recorder(redact=redact)
agents6 = wrapped(make(), rec6)
g = ob.RecordingGraph(FakeGraph(agents6), rec6)
cfg = {"configurable": {"thread_id": "t1"}}
out1 = g.invoke({"description": "x"}, cfg)
out2 = g.invoke(Command(resume="answer"), cfg)
g.invoke({"description": "y"}, {"configurable": {"thread_id": "t2"}})
episodes = list(rec6.episodes.values())
e1, e2 = episodes
checker.check("two threads are two episodes; resume is invocation 1 of the same episode",
              len(episodes) == 2 and [i["index"] for i in e1["invocations"]] == [0, 1]
              and [i["resumed"] for i in e1["invocations"]] == [False, True])
checker.check("the pause is recorded on the invocation that returned it",
              e1["invocations"][0]["interrupted"] is True and e1["invocations"][0]["interrupts"][0]["questions"] == ["which service?"]
              and e1["invocations"][1]["interrupted"] is False)
checker.check("executions carry the invocation they ran in and a per-agent counter (no timestamps involved)",
              [(x["agent"], x["n"], x["invoke_index"]) for x in e1["executions"]]
              == [("triage", 1, 0), ("research", 1, 0), ("diagnosis", 1, 0), ("triage", 2, 1), ("reporting", 1, 1)])
checker.check("the graph's return values and delegation are intact", out1.get("__interrupt__") and out2 == {"report": 1}
              and g.get_state(cfg) == "state")
rec6.begin("research")
checker.check("a call outside any recorded invoke is kept apart (no episode)", rec6.unattached[-1]["invoke_index"] is None)
second = ob.Recorder(redact=redact)
attempts = []


def flaky(*a):
    attempts.append(1)
    if len(attempts) == 1:
        raise Boom("first")
    return {"findings": []}


agents7 = wrapped(make(fn_research=flaky), second)
try:
    agents7.run_research("d", [], "", None)
except Boom:
    pass
agents7.run_research("d", [], "", None)
checker.check("a retried execution is another execution of the same agent", [x["outcome"] for x in second.unattached] == ["raised", "returned"])


class Failing:
    def invoke(self, input, config=None):
        raise error


rg = ob.RecordingGraph(Failing(), ob.Recorder(redact=redact))
try:
    rg.invoke({"d": 1}, cfg)
    outcome = None
except BaseException as caught:  # noqa: BLE001
    outcome = caught
checker.check("a graph exception is raised again unchanged and recorded", outcome is error
              and list(rg._recorder.episodes.values())[0]["invocations"][0]["outcome"] == "raised" and rg._recorder.current is None)

print("\n5. Retrieved is not presented")
rec8 = ob.Recorder(redact=redact)
agents8 = wrapped(make(), rec8)
agents8.run_research("d", [], "", None)
agents8.run_diagnosis("d", {"symptoms": ["s"]}, [{"post_mortem_id": "DAN-1"}], 1, 3, [])
agents8.run_reporting({"incident_id": "I", "findings": [{"post_mortem_id": "DAN-1"}]})
research, diagnosis, reporting = rec8.unattached
checker.check("Research: the findings as retrieved, each passage with a local id",
              research["retrieved"][0]["passages"][0]["pid"] == "F1.P1" and "FULL PASSAGE" in research["retrieved"][0]["passages"][0]["content"]
              and "base_context" not in research)
checker.check("Diagnosis: only the ids handed over, and the BASE context text, with turns and corrections",
              diagnosis["input"]["findings_handed_over"] == ["DAN-1"] and diagnosis["base_context"]["text"] == "CUT CONTEXT for DAN-1"
              and diagnosis["base_context"]["turns"] == 2 and diagnosis["base_context"]["corrections_built"] == 1
              and diagnosis["base_context"]["corrections_sent"] == 1 and "retrieved" not in diagnosis
              and "base context" in diagnosis["base_context"]["scope"] and "presented" not in diagnosis
              and "FULL PASSAGE" not in json.dumps(diagnosis))
checker.check("Reporting: presented text, attempts, problems and the fallback flag",
              reporting["base_context"]["text"] == "REPORT CONTEXT" and reporting["attempts"] == 1 and reporting["fallback"] is True)
checker.check("the system prompt is kept as a hash only", len(diagnosis["base_context"]["system_prompt_original_sha256"]) == 64
              and "SYSTEM" not in json.dumps(diagnosis))

print("\n6. The checks tell a harmful wrapper from a harmless one")


def equivalent(wrapper_installer):
    sentinel_result = object()
    calls = []
    ns = SimpleNamespace(run_research=lambda *a: calls.append(a) or sentinel_result)
    wrapper_installer(ns)
    return ns.run_research("d", [1], "r", None) is sentinel_result and calls == [("d", [1], "r", None)]


def harmful_install(ns):
    original = ns.run_research
    ns.run_research = lambda *a: (original(*a), "altered")[1]


def harmful_arg_install(ns):
    original = ns.run_research
    ns.run_research = lambda d, *a: original(d + "!", *a)


checker.check("positive control: the real wrapper passes the predicate", equivalent(lambda ns: ob.observe(ns, "run_research", "research", ob.Recorder())))
checker.check("negative control: a wrapper that alters the result is detected", not equivalent(harmful_install))
checker.check("negative control: a wrapper that alters an argument is detected", not equivalent(harmful_arg_install))

print("\n7. Corrections built vs really sent")
history = [{"role": "system", "content": "S"}, {"role": "user", "content": "ctx"}, {"role": "assistant", "content": "bad1"},
           {"role": "user", "content": "fix1"}, {"role": "assistant", "content": "bad2"}, {"role": "user", "content": "fix2"}]
ctx = ob._base_context(history)
checker.check("a correction with no model answer after it was built but never sent", ctx["corrections_built"] == 2
              and ctx["corrections_sent"] == 1 and ctx["turns"] == 2, str(ctx))
ctx = ob._base_context(history + [{"role": "assistant", "content": "ok"}])
checker.check("once the model answers it, it was sent", ctx["corrections_built"] == 2 and ctx["corrections_sent"] == 2)

print("\n8. Functional success is not capture success; incomplete evidence is ineligible")


def graph_run(recorder, agents_):
    class G:
        def invoke(self, input, config=None):
            agents_.run_triage("m")
            agents_.run_diagnosis("d", {}, [], 1, 3, [])
            return {"report": 1}
    return ob.RecordingGraph(G(), recorder).invoke({"d": 1}, {"configurable": {"thread_id": "ok"}})


rec9 = ob.Recorder(redact=redact)
graph_run(rec9, wrapped(make(), rec9))
data9 = rec9.to_json()
checker.check("a clean capture: every execution and invocation complete, the episode eligible",
              data9["episodes"][0]["eligible_for_semantic_eval"] is True and data9["capture"]["complete"] is True
              and all(x["capture_complete"] for x in data9["episodes"][0]["executions"]))
saved = dict(ob.PROJECTORS)
ob.PROJECTORS["diagnosis"] = lambda *a: (_ for _ in ()).throw(ValueError("projection broke"))
rec10 = ob.Recorder(redact=redact)
result10 = graph_run(rec10, wrapped(make(), rec10))
ob.PROJECTORS.update(saved)
data10 = rec10.to_json()
bad = data10["episodes"][0]
checker.check("the agents SUCCEEDED (outcome returned, same result) but the capture is incomplete and the episode ineligible",
              result10 == {"report": 1} and [x["outcome"] for x in bad["executions"]] == ["returned", "returned"]
              and [x["capture_complete"] for x in bad["executions"]] == [True, False]
              and bad["eligible_for_semantic_eval"] is False and data10["capture"]["complete"] is False
              and any("not fully captured" in r for r in bad["ineligible_reasons"]), str(bad["ineligible_reasons"]))
rec11 = ob.Recorder(redact=redact)
rec11.begin = lambda *a: (_ for _ in ()).throw(RuntimeError("cannot start"))
agents11 = wrapped(make(), rec11)
checker.check("an execution that could not even start is counted as missed (the agent still runs)",
              graph_run(rec11, agents11) == {"report": 1} and len(rec11.missed) == 2
              and rec11.to_json()["episodes"][0]["eligible_for_semantic_eval"] is False)
rec12 = ob.Recorder(redact=redact)
agents12 = wrapped(make(), rec12)
ob.mask = lambda value, redact=None: "[MASK_FAILED]" if isinstance(value, dict) and "input" in value else value
try:
    agents12.run_triage("m")
finally:
    import importlib
    importlib.reload(ob)
checker.check("a record whose masking failed is not complete", rec12.unattached[0]["capture_complete"] is False)
rec13 = ob.Recorder(redact=redact)
agents13 = wrapped(make(), rec13)
unfinished = ob.RecordingGraph(SimpleNamespace(invoke=lambda *a, **k: None), rec13)
rec13.begin_invoke("g", {}, {"configurable": {"thread_id": "x"}})  # an invocation that never ended
checker.check("an invocation that never finished being captured makes its episode ineligible",
              rec13.to_json()["episodes"][0]["eligible_for_semantic_eval"] is False)

print("\n9. One active invocation per recorder: an overlap is detected, never supported")
rec14 = ob.Recorder(redact=redact)
inner_calls = []


class Nested:
    def __init__(self, other=None):
        self.other = other

    def invoke(self, input, config=None):
        if self.other:
            inner_calls.append(self.other.invoke({"d": 2}, {"configurable": {"thread_id": "second"}}))
        return {"report": 1}


outer = ob.RecordingGraph(Nested(ob.RecordingGraph(Nested(), rec14)), rec14)
checker.check("the graph results are untouched", outer.invoke({"d": 1}, {"configurable": {"thread_id": "first"}}) == {"report": 1}
              and inner_calls == [{"report": 1}])
data14 = rec14.to_json()
checker.check("both episodes are marked as overlapping and ineligible", len(data14["episodes"]) == 2
              and all(e["overlap"] and not e["eligible_for_semantic_eval"] for e in data14["episodes"])
              and rec14.current is None)

print("\n10. Reports built in code are identified")
rec15 = ob.Recorder(redact=redact)
code_ns = SimpleNamespace(code_report_node=lambda state: {"report": {"kind": "inconclusive"}},
                          fallback_report=lambda state: {"kind": "inconclusive", "summary": "fallback"})
ob.observe(code_ns, "code_report_node", "code_report", rec15)
ob.observe(code_ns, "fallback_report", "fallback_report", rec15)
code_ns.code_report_node({"incident_id": "I", "findings": [{"post_mortem_id": "DAN-1"}]})
code_ns.fallback_report({"incident_id": "I"})
a, b = rec15.unattached
checker.check("produced_by is code, no model called, and the output is the report that was built",
              a["produced_by"] == "code" and a["model_called"] is False and a["output"] == {"kind": "inconclusive"}
              and b["produced_by"] == "code" and b["output"]["summary"] == "fallback" and a["capture_complete"] and b["capture_complete"])
checker.check("a model agent is produced_by model", rec8.unattached[0]["produced_by"] == "model")
checker.check("a Reporting execution whose report came from the agent's code fallback says report_produced_by=code",
              rec8.unattached[2]["fallback"] is True and rec8.unattached[2]["report_produced_by"] == "code")

print("\n11. The Codex review's reproductions (each must now be caught)")
rec16 = ob.Recorder(redact=redact)
graph_run(rec16, wrapped(make(fn_diagnosis=lambda *a: (Model(next_step="report"), [])), rec16))
e16 = rec16.to_json()["episodes"][0]
checker.check("a Diagnosis that returned WITHOUT history (base_context None): the episode is NOT eligible",
              e16["executions"][1]["base_context"] is None and e16["eligible_for_semantic_eval"] is False
              and any("required evidence missing" in r for r in e16["ineligible_reasons"]), str(e16["ineligible_reasons"]))


def touchy_redact(text):
    if "BOOM" in text:
        raise ValueError("redaction broke")
    return text


rec17 = ob.Recorder(redact=touchy_redact)


class Raising:
    def invoke(self, input, config=None):
        raise RuntimeError("BOOM in the graph")


try:
    ob.RecordingGraph(Raising(), rec17).invoke({"d": 1}, {"configurable": {"thread_id": "m"}})
except RuntimeError:
    pass
d17 = rec17.to_json()
checker.check("masking failing on an invocation's error: [MASK_FAILED] in the record, capture NOT complete, episode ineligible",
              "[MASK_FAILED]" in json.dumps(d17) and d17["capture"]["complete"] is False
              and d17["episodes"][0]["eligible_for_semantic_eval"] is False, str(d17["episodes"][0]["ineligible_reasons"]))
d18 = rec9.to_json(rejected=["origin violations: 1"])
checker.check("a run rejected by the isolation controls: its (otherwise clean) episode is NOT eligible",
              d18["episodes"][0]["eligible_for_semantic_eval"] is False and d18["capture"]["rejected_by_isolation"] == ["origin violations: 1"]
              and d18["capture"]["complete"] is False)
empty = ob.Recorder(redact=redact).to_json(rejected=["db_attempts: 2"])
checker.check("regression: a rejected run with NO episode is still capture.complete=false",
              empty["episodes"] == [] and empty["capture"]["complete"] is False and empty["capture"]["episodes_eligible"] == 0
              and empty["capture"]["rejected_by_isolation"] == ["db_attempts: 2"], str(empty["capture"]))
rec19 = ob.Recorder(redact=redact)
agents19 = wrapped(make(), rec19)
graph_run(rec19, agents19)
agents19.run_triage("outside any invoke")  # an orphan execution
d19 = rec19.to_json()
checker.check("an orphan (unattached) execution: capture NOT complete and the episodes NOT eligible",
              d19["capture"]["complete"] is False and d19["episodes"][0]["eligible_for_semantic_eval"] is False
              and any("orphan" in r for r in d19["episodes"][0]["ineligible_reasons"]))
keyed = ob.mask({SECRET_KEY: 1, "nvapi-ANOTHERFAKEKEY99": 2, "ok": 3}, redact)
checker.check("dictionary KEYS are masked too, and two keys masking to the same text are both kept",
              SECRET_KEY not in json.dumps(keyed) and keyed == {"[REDACTED]": 1, "[REDACTED]~2": 2, "ok": 3}, str(keyed))
rec20 = ob.Recorder(redact=redact)
wrapped(make(fn_reporting=raiser), rec20)
try:
    rec20_agents = wrapped(make(fn_reporting=raiser, fn_diagnosis=raiser), rec20)
    rec20_agents.run_reporting({"incident_id": "I"})
except Boom:
    pass
try:
    rec20_agents.run_diagnosis("d", {}, [], 1, 3, [])
except Boom:
    pass
checker.check("a raised Reporting/Diagnosis execution: corrections unknown (None, observable false), never 0",
              all(x["corrections"] == {"observable": False, "built": None, "sent": None} for x in rec20.unattached))
rec21 = ob.Recorder(redact=redact)
secret_ctx = lambda *a: (Model(next_step="report"), [{"role": "system", "content": "S"},  # noqa: E731
                                                     {"role": "user", "content": f"ctx with {SECRET_VALUE}"}, {"role": "assistant", "content": "x"}])
graph_run(rec21, wrapped(make(fn_diagnosis=secret_ctx), rec21))
ctx21 = rec21.to_json()["episodes"][0]["executions"][1]["base_context"]
checker.check("each hash says what it is computed on: original (before masking) vs exported (the text in the file)",
              ctx21["original_text_sha256"] == ob._sha(f"ctx with {SECRET_VALUE}")
              and ctx21["exported_text_sha256"] == ob._sha(ctx21["text"]) and ctx21["original_text_sha256"] != ctx21["exported_text_sha256"])
checker.finish()
