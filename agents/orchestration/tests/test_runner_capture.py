"""Test: the experiment runners with the context capture (run_research_scenarios.py, run_diagnosis_cases.py).

Filters of the isolated runner, results names that never reuse a captured run, arguments and trace directory checked
before any model starts, the trace reference marked incomplete when a write fails, the three kinds of failure kept
apart, the final summary saved, and the capture-off behavior unchanged. The agents are fakes (the Diagnosis agent is
the real one with a fake client); results and traces go to a temporary folder. No LLM, no database.

Run from the repository root:
    python -m agents.orchestration.tests.test_runner_capture
"""
import json
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from agents.diagnosis import agent as diagnosis
from agents.orchestration.experiments import run_diagnosis_cases as rdc
from agents.orchestration.experiments import run_research_scenarios as rrs
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
TMP = Path(tempfile.mkdtemp(prefix="runner_capture_test_"))
(TMP / "results").mkdir()
REAL_HERE = rrs.HERE
rrs.HERE = rdc.HERE = TMP  # results/ and context_traces/ of the runners go to TMP
SECRET_QUERY = "secret query text from the model"


def calls():
    return [{"seconds": 1, "usage": None, "finish_reason": "tool_calls", "prompt_mode": "legacy", "skills": [],
             "tool_calls": [{"name": "find_similar_incidents", "args": {"queries": [SECRET_QUERY]}}],
             "invalid": [{"name": "search_inside_incidents", "args": "{bad json with " + SECRET_QUERY}]}]


def fake_state(trace_config=None, **kw):
    finding = {"post_mortem_id": "DAN-020", "company": "Co", "title": "T", "summary": "s", "deepened": True,
               "passages": [{"section": "Root cause", "content": "cause " * 60, "origin": "deep_search", "query": "q",
                             "query_source": "cause", "similarity": 0.5}]}
    state = {"findings": [finding], "plan": {"deepen": [{"id": "DAN-020"}], "new_queries": [], "warnings": []},
             "new_post_mortems": [{"post_mortem_id": "DAN-020"}], "messages": [], "llm_calls": calls(), "search_log": []}
    if trace_config:
        state["context_trace"] = {"status": "complete", "failures": [], "ids": dict(trace_config.ids),
                                  "llm_calls": [{"args": ct.text_field({"queries": [SECRET_QUERY]}, trace_config.mode)}]}
    return state


def run_main(module, argv):
    old = sys.argv
    sys.argv = ["runner", *argv]
    try:
        module.main()
        return None
    except SystemExit as stop:
        return str(stop.code)
    finally:
        sys.argv = old


try:
    # ------------------------------------------------------------ filters of the isolated runner
    print("run_research_scenarios.py: --inputs, --cases, --rounds")
    jobs = rrs.jobs_from_triage()
    original = [j for j in jobs if j["input"] in "concat,search,complete".split(",")]  # the code before the filters
    checker.check("without filters: exactly the original set of jobs, in the original order (108)",
                  rrs.select_jobs(jobs) == original and len(original) == 108)
    checker.check("--inputs concat alone: the same as the original filter",
                  rrs.select_jobs(jobs, "concat") == [j for j in jobs if j["input"] in ["concat"]])
    picked = rrs.select_jobs(jobs, " complete , complete", " DAN-211, DAN-125 ,DAN-211 ", "1, 1")
    checker.check("spaces and duplicates are ignored; the original order is kept",
                  [(j["case"], j["round"], j["input"]) for j in picked] == [("DAN-125", 1, "complete"), ("DAN-211", 1, "complete")])
    for args, word in ((("concat,typo",), "unknown --inputs"), (("concat", "DAN-999"), "unknown --cases"),
                       (("concat", "", "7"), "unknown --rounds"), ((" , ",), "--inputs is empty")):
        try:
            rrs.select_jobs(jobs, *args)
            message = ""
        except ValueError as error:
            message = str(error)
        checker.check(f"clear error: {word}", word in message)
    try:
        rrs.select_jobs([{"case": "DAN-1", "round": 1, "input": "concat"}, {"case": "DAN-2", "round": 2, "input": "search"}],
                        "concat", "DAN-2")
        message = ""
    except ValueError as error:
        message = str(error)
    checker.check("an empty selection is an error, not an empty run", "no job matches" in message)

    print("\nChecked before the models start")
    started = []
    rrs.tools.busca.vetorizar = lambda text: started.append("embedding")
    rrs.agent.llm_with_tools = lambda: started.append("llm")
    message = run_main(rrs, ["--cases", "DAN-999", "--context-trace", "metadata"])
    checker.check("an unknown case stops the run before the embedding model and the LLM client",
                  message and "unknown --cases" in message and started == [])
    (TMP / "not_a_dir").write_text("x")
    message = run_main(rrs, ["--cases", "DAN-211", "--context-trace", "metadata", "--trace-dir", str(TMP / "not_a_dir")])
    checker.check("an unusable trace directory stops the run before the models",
                  message and "not a directory" in message and started == [])
    checker.check("...and leaves no results file behind", list((TMP / "results").iterdir()) == [])

    print("\nResults names")
    now = datetime(2026, 12, 1, 18, 54, 7)
    off_name = rrs.results_file("research_scenarios", "_x", False, now)
    checker.check("capture off: the historical name, minute precision, nothing created",
                  off_name.name == "research_scenarios_2026-12-01_1854_x.json" and not off_name.exists())
    on_name = rrs.results_file("research_scenarios", "_x", True, now)
    rrs.reserve(on_name)
    checker.check("capture on: seconds in the name, the file reserved", on_name.name == "research_scenarios_2026-12-01_185407_x.json"
                  and json.loads(on_name.read_text()) == [])
    try:
        rrs.results_file("research_scenarios", "_x", True, now)
        again = False
    except ct.TraceDirError:
        again = True
    try:
        rrs.reserve(on_name)
        reserved_twice = False
    except ct.TraceDirError:
        reserved_twice = True
    checker.check("the same captured name again is refused (results and traces are never reused)", again and reserved_twice)
    on_name.unlink()

    print("\nrun_one: the reference of each capture")
    writer = ct.TraceWriter(TMP / "context_traces" / "unit", "unit")
    real_run_agent = rrs.agent.run_agent
    job = next(j for j in jobs if j["case"] == "DAN-211")
    rrs.agent.run_agent = lambda text, symptoms, prompt_mode="legacy", trace_config=None: fake_state(trace_config)
    row = rrs.run_one(job, "legacy", "metadata", writer, "unit")
    checker.check("everything fine: status complete, persisted, agent ok",
                  row["context_trace"]["status"] == "complete" and row["context_trace"]["persisted"]
                  and row["context_trace"]["agent_status"] == "ok")
    real_write = ct.TraceWriter.write
    ct.TraceWriter.write = lambda self, record: None
    try:
        row = rrs.run_one(job, "legacy", "metadata", writer, "unit")
    finally:
        ct.TraceWriter.write = real_write
    checker.check("write() returned None: the reference is incomplete although the agent's record is complete",
                  row["context_trace"]["status"] == "incomplete" and row["context_trace"]["persisted"] is False
                  and row["context_trace"]["record_status"] == "complete" and row["findings_position"] == 0 and "found" in row)

    def boom(*a, **k):
        raise RuntimeError("agent detail " + SECRET_QUERY)

    rrs.agent.run_agent = boom
    row = rrs.run_one(job, "legacy", "metadata", writer, "unit")
    checker.check("the agent failed: the functional error row as before, plus agent_status failed in the reference",
                  row["error"].startswith("RuntimeError") and row["context_trace"]["agent_status"] == "failed"
                  and row["context_trace"]["persisted"])
    checker.check("the trace has the error type only, never the message", SECRET_QUERY not in writer.path.read_text())
    rrs.agent.run_agent = lambda text, symptoms, prompt_mode="legacy", **kw: fake_state()
    row_off = rrs.run_one(job, "legacy", "off", None, "")
    checker.check("capture off: no capture field in the row", "context_trace" not in row_off)
    checker.check("call_details: the historical format of this runner is unchanged (arguments as they were)",
                  rrs.call_details(fake_state())[0]["tool_calls"] == calls()[0]["tool_calls"])
    hashed = rrs.call_details(fake_state(), "metadata")[0]
    checker.check("call_details with capture rules (integrated runner): tool arguments as hash and size",
                  SECRET_QUERY not in json.dumps(hashed) and hashed["tool_calls"][0]["name"] == "find_similar_incidents"
                  and hashed["tool_calls"][0]["args"]["sha256"] and hashed["invalid"][0]["args"]["chars"])
    rrs.agent.run_agent = real_run_agent

    # ------------------------------------------------------------ integrated runner, end to end with fakes
    print("\nrun_diagnosis_cases.py, offline (fake Research agent, real Diagnosis agent with a fake client)")
    answer = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-020"], "matches": "m", "differs": "d",
                                         "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes",
                                         "confidence": "high"}], "gaps": [], "search_request": "", "questions_for_analyst": []})
    diagnosis.chat = lambda messages, **kw: {"role": "assistant", "content": answer}
    rdc.research.run_agent = lambda description, symptoms, request="", previous=None, prompt_mode="legacy", trace_config=None: \
        fake_state(trace_config)

    def results_of(kind):
        return sorted((TMP / "results").glob(f"diagnosis_cases_*{kind}"))

    message = run_main(rdc, ["--cases", "DAN-211,DAN-999"])
    checker.check("an unknown case is refused before anything runs", message and "DAN-999" in message and results_of(".json") == [])

    run_main(rdc, ["--cases", " DAN-211 , DAN-211"])
    off_files = results_of(".json")
    off_rows = json.loads(off_files[0].read_text())
    # Since 2026-12-02 the defaults are the RAG baseline D (10 + 10, dynamic findings text), and a run that is not the historical
    # configuration A carries its configuration in the name (run_diagnosis_cases.config_tag): _extras10_dynamic.
    checker.check("capture off: minute-precision name with the configuration suffix, one row (duplicate case dropped), no capture fields",
                  len(off_files) == 1 and re.fullmatch(r"diagnosis_cases_\d{4}-\d\d-\d\d_\d{4}_extras10_dynamic\.json", off_files[0].name)
                  and len(off_rows) == 1 and "context_trace" not in json.dumps(off_rows)
                  and not list((TMP / "context_traces").glob("diagnosis_cases_*")))
    checker.check("capture off: the new per-call telemetry has the model's arguments as hash and size only",
                  SECRET_QUERY not in off_files[0].read_text())
    off_files[0].unlink()
    try:  # the historical configuration A, selected explicitly, keeps the historical name (no suffix)
        run_main(rdc, ["--cases", "DAN-211", "--extras", "5", "--findings-budget", "legacy"])
        a_files = results_of(".json")
    finally:
        rdc.apply_rag_config(10, "dynamic")  # the CLI sets the two parameters for its process: back to the baseline defaults
    checker.check("capture off, historical configuration A (--extras 5 --findings-budget legacy): the historical name, minute precision, no suffix",
                  len(a_files) == 1 and re.fullmatch(r"diagnosis_cases_\d{4}-\d\d-\d\d_\d{4}\.json", a_files[0].name)
                  and not list((TMP / "context_traces").glob("diagnosis_cases_*")))
    for extra_file in a_files:
        extra_file.unlink()

    def failing_diagnosis_write(self, record):  # a real write failure of the diagnosis record (as an OSError would)
        if record.get("agent") == "diagnosis":
            self.write_failures.append({"stage": "write", "error_type": "OSError"})
            return None
        return real_write(self, record)

    ct.TraceWriter.write = failing_diagnosis_write
    try:
        run_main(rdc, ["--cases", "DAN-211", "--context-trace", "metadata"])
    finally:
        ct.TraceWriter.write = real_write
    on_files = results_of(".json")
    rows = json.loads(on_files[0].read_text())
    ref = rows[0]["context_trace"]
    trace_dir = TMP / "context_traces" / on_files[0].stem
    checker.check("capture on: name with seconds, traces in their own new directory",
                  re.fullmatch(r"diagnosis_cases_\d{4}-\d\d-\d\d_\d{6}_extras10_dynamic\.json", on_files[0].name)
                  and (trace_dir / f"{on_files[0].stem}.jsonl").is_file())
    checker.check("research written: complete; diagnosis write failed: incomplete, persisted false, record complete",
                  ref["research"]["status"] == "complete" and ref["diagnosis"]["status"] == "incomplete"
                  and ref["diagnosis"]["persisted"] is False and ref["diagnosis"]["record_status"] == "complete")
    checker.check("the functional result is kept", rows[0]["diagnosis"]["hypotheses"][0]["based_on"] == ["DAN-020"])
    summary = json.loads((trace_dir / f"{on_files[0].stem}.summary.json").read_text())
    checker.check("the final summary is saved next to the trace (1 record, incomplete: one write failed)",
                  summary["lines"] == 1 and summary["sha256"] and summary["complete"] is False
                  and summary["write_failures"] == [{"stage": "write", "error_type": "OSError"}])
    checker.check("no model text in the results or the trace (metadata)",
                  SECRET_QUERY not in on_files[0].read_text() and SECRET_QUERY not in (trace_dir / f"{on_files[0].stem}.jsonl").read_text())

    print("\nText mode: the model's arguments only in the protected JSONL")
    for f in results_of(".json"):
        f.unlink()
    for d in (TMP / "context_traces").glob("diagnosis_cases_*"):
        shutil.rmtree(d)
    run_main(rdc, ["--cases", "DAN-211", "--context-trace", "text"])
    text_file = results_of(".json")[-1]
    text_rows = json.loads(text_file.read_text())
    text_trace = (TMP / "context_traces" / text_file.stem / f"{text_file.stem}.jsonl").read_text()
    details = text_rows[0]["research_llm_call_details"][0]
    checker.check("text mode: research_llm_call_details in the results has the arguments as hash and size only",
                  SECRET_QUERY not in text_file.read_text() and set(details["tool_calls"][0]["args"]) == {"sha256", "chars"}
                  and set(details["invalid"][0]["args"]) == {"sha256", "chars"})
    checker.check("text mode: the historical fields of the row are kept",
                  all(k in text_rows[0] for k in ("case", "description", "triage", "real_root_cause", "findings", "diagnosis",
                                                   "research_usage_total", "context_trace")))
    checker.check("text mode: the full (redacted) text is in the protected JSONL of the TraceWriter",
                  SECRET_QUERY in text_trace and text_rows[0]["context_trace"]["research"]["status"] == "complete")
    for f in results_of(".json"):
        f.unlink()
    for d in (TMP / "context_traces").glob("diagnosis_cases_*"):
        shutil.rmtree(d)

    def research_fails(*a, **k):
        raise RuntimeError("research detail " + SECRET_QUERY)

    rdc.research.run_agent = research_fails
    message = run_main(rdc, ["--cases", "DAN-211", "--context-trace", "metadata"])
    if message:  # same second as the run above: the name is refused (the protection itself); start clean
        for f in results_of(".json"):
            f.unlink()
        for d in (TMP / "context_traces").glob("diagnosis_cases_*"):
            shutil.rmtree(d)
        message = run_main(rdc, ["--cases", "DAN-211", "--context-trace", "metadata"])
    failed = json.loads(results_of(".json")[-1].read_text())[0]
    checker.check("the Research agent failed: functional error row as before, and the reference says which agent failed",
                  failed["error"].startswith("RuntimeError") and failed["error_context_trace"]["research"]["agent_status"] == "failed"
                  and failed["error_context_trace"]["research"]["agent_error_type"] == "RuntimeError")
finally:
    rrs.HERE = rdc.HERE = REAL_HERE
    shutil.rmtree(TMP, ignore_errors=True)

checker.finish()
