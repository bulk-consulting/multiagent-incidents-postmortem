"""Test: the E5 integrated evaluation (run_integrated_rag_eval.py) and the two flags of run_diagnosis_cases.py. The
Research agent is a fake that records the configuration in effect when it is called; the Diagnosis agent is the real
one with a fake client. Results and traces go to a temporary folder. No LLM, no search. The metrics and blind checks
reuse the local 4A text traces (not versioned; skipped without them).

Run from the repository root:
    python -m agents.orchestration.tests.test_integrated_rag_eval
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from agents.diagnosis import agent as diagnosis
from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.orchestration.experiments import run_diagnosis_cases as rdc
from agents.orchestration.experiments import run_integrated_rag_eval as rie
from agents.orchestration.experiments import run_research_scenarios as rrs
from agents.research import agent as research
from agents.research import tools
from agents.shared import context_trace as ct
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
TMP = Path(tempfile.mkdtemp(prefix="integrated_eval_test_"))
(TMP / "results").mkdir()
SEEN = []  # (case, extras at the Research call, budget at the Diagnosis call)
FAIL_ONCE = {"DAN-125"}


def fake_research(description, symptoms, request="", previous=None, prompt_mode="legacy", trace_config=None):
    case = trace_config.ids["case"] if trace_config else "?"
    SEEN.append(["research", case, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET, prompt_mode])
    if trace_config and trace_config.ids.get("variation", "").endswith("|C|rep1|a1") and case in FAIL_ONCE:
        raise ConnectionError("down")
    findings = [{"post_mortem_id": pm, "company": "Co", "title": "T", "summary": "s", "deepened": True,
                 "passages": [{"section": "Root cause", "content": "cause " * 400, "origin": "deep_search", "query": "q",
                               "query_source": "cause", "similarity": 0.5}]}
                for pm in dict.fromkeys([case, "DAN-211"])]  # the fake answer cites DAN-211: it must be a finding
    state = {"findings": findings, "plan": {"warnings": []}, "messages": [], "search_log": [],
             "llm_calls": [{"seconds": 1, "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
                            "tool_calls": [], "invalid": [], "prompt_mode": prompt_mode, "skills": []}]}
    if trace_config:
        state["context_trace"] = {"status": "complete", "failures": [], "ids": dict(trace_config.ids), "mode": trace_config.mode}
    return state


ANSWER = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-211"], "matches": "m", "differs": "d",
                                     "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes",
                                     "confidence": "high"}], "gaps": [], "search_request": "", "questions_for_analyst": []})


def fake_chat(messages, **kw):
    SEEN.append(["diagnosis", None, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET, None])
    return {"role": "assistant", "content": ANSWER}


saved = (research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET)
# results/ and context_traces/ of run_diagnosis_cases go to TMP (the results name comes from run_research_scenarios)
rdc.research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE = fake_research, fake_chat, TMP, TMP


def run_main(argv):
    old = sys.argv
    sys.argv = ["run_diagnosis_cases", *argv]
    try:
        rdc.main()
        return None
    except SystemExit as stop:
        return stop.code
    finally:
        sys.argv = old


try:
    print("run_diagnosis_cases.py: --extras and --findings-budget")
    checker.check("defaults: the development baseline D (10, dynamic); the historical control A keeps the old file names",
                  rdc.rag_config() == {"extras": 10, "findings_budget": "dynamic"}
                  and rdc.config_tag(5, "legacy") == "" and rdc.config_tag(10, "dynamic") == "_extras10_dynamic")
    checker.check("invalid values are refused by the parser before anything runs",
                  run_main(["--cases", "DAN-211", "--extras", "7"]) == 2 and run_main(["--cases", "DAN-211", "--findings-budget", "x"]) == 2
                  and not SEEN)
    try:
        rdc.apply_rag_config(7, "legacy")
        refused = False
    except ValueError:
        refused = True
    checker.check("apply_rag_config refuses values outside the four configurations", refused)
    run_main(["--cases", "DAN-211", "--extras", "10", "--findings-budget", "dynamic", "--context-trace", "metadata"])
    out = sorted((TMP / "results").glob("diagnosis_cases_*_extras10_dynamic.json"))
    row = json.loads(out[0].read_text())[0] if out else {}
    trace = [json.loads(line) for d in (TMP / "context_traces").glob("diagnosis_cases_*") for f in d.glob("*.jsonl")
             for line in f.read_text().splitlines()]
    checker.check("the values in effect reach the agents (Research sees 10, Diagnosis sees dynamic)",
                  SEEN[0][2] == 10 and SEEN[-1][3] == "dynamic")
    checker.check("recorded in the result row, the file name and every trace record",
                  row.get("rag_config") == {"extras": 10, "findings_budget": "dynamic"} and len(trace) == 2
                  and all(r["extras"] == 10 and r["findings_budget"] == "dynamic" for r in trace))
    d_rec = next(r["record"] for r in trace if r["agent"] == "diagnosis")
    checker.check("the Diagnosis capture records the budget it used and the longer passage limit",
                  d_rec["findings_text"]["limits"]["budget"] == "dynamic"
                  and max(p["limit"] for f in d_rec["findings_text"]["findings"] for p in f["parts"] if p["kind"] == "passage") > 900)
    checker.check("per-agent times recorded in each round", "research_seconds" in row and "diagnosis_seconds" in row)
    d_total = row.get("diagnosis_usage_total") or {}
    checker.check("the row names the Diagnosis client (provider, model, host) and totals its calls; a fake client without metadata "
                  "gives unknown totals (null), never zero",
                  set(row.get("diagnosis_llm") or {}) == {"provider", "model", "endpoint_host"} and d_total.get("calls", 0) >= 1
                  and d_total["calls_without_metadata"] == d_total["calls"]
                  and all(d_total[f]["total"] is None and d_total[f]["known"] is None for f in ("input_tokens", "total_tokens", "estimated_cost")))
    tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET = 10, "dynamic"  # the CLI sets them for its process; reset to the defaults for what follows
    SEEN.clear()

    print("\nPlan")
    jobs = rie.plan_jobs()
    cells = {(j["case"], j["config"], j["repetition"]) for j in jobs}
    checker.check("64 jobs: 8 reference incidents x 4 configurations x 2 repetitions, each once, deterministic",
                  len(jobs) == 64 == len(cells) and len({j["job_id"] for j in jobs}) == 64 and rie.plan_jobs() == jobs
                  and sorted({j["case"] for j in jobs}) == sorted(rie.CASES))
    checker.check("the four configurations are exactly A(5, legacy) B(10, legacy) C(5, dynamic) D(10, dynamic)",
                  all((j["extras"], j["findings_budget"]) == {"A": (5, "legacy"), "B": (10, "legacy"), "C": (5, "dynamic"),
                                                               "D": (10, "dynamic")}[j["config"]] for j in jobs))
    groups = [jobs[i:i + 4] for i in range(0, 64, 4)]
    positions = {c: [sum(g[k]["config"] == c for g in groups) for k in range(4)] for c in rie.CONFIGS}
    checker.check("interleaved: the 4 configurations of a case run together, each in every position 4 times",
                  all(len({j["case"] for j in g}) == 1 and {j["config"] for j in g} == set(rie.CONFIGS) for g in groups)
                  and all(p == [4, 4, 4, 4] for p in positions.values()))
    rie.check_cases()
    checker.check("the cases are the causal reference and the saved Triage outputs exist (round 1)", True)

    print("\nRun with fakes: isolation, records, resume")
    res_dir, tr_dir = TMP / "results", TMP / "ctx"
    first = rie.run(jobs, "integrated_rag_eval_t", res_dir, tr_dir, limit=10)
    second = rie.run(jobs, "integrated_rag_eval_t", res_dir, tr_dir)  # DAN-125|C|rep1 fails here (fake connection error)
    third = rie.run(jobs, "integrated_rag_eval_t", res_dir, tr_dir)   # only that job again
    results = rie.read_results(res_dir / "integrated_rag_eval_t.jsonl")
    done = rie.latest_completed(results)
    checker.check("resume: 10 jobs, then the 54 others (1 execution error), then only the failed one as attempt 2; 64 completed",
                  first["ran"] == 10 and second["ran"] == 54 and third["ran"] == 1 and len(done) == 64
                  and [(r["job_id"], r["attempt"], r["status"]) for r in results if r["job_id"] == "DAN-125|C|rep1"]
                  == [("DAN-125|C|rep1", 1, "execution_error"), ("DAN-125|C|rep1", 2, "completed")]
                  and len(results) == 65)
    by_job = {j["job_id"]: j for j in jobs}
    research_calls = [s for s in SEEN if s[0] == "research"]
    order = [r for r in results]
    ok_iso = all(r["config_ok"] and r["rag_config_effective"] == {"extras": by_job[r["job_id"]]["extras"],
                                                                  "findings_budget": by_job[r["job_id"]]["findings_budget"]}
                 for r in results)
    checker.check("isolation: every job ran with its own configuration (effective = planned = recorded)", ok_iso)
    pairs = list(zip([s for s in SEEN if s[0] == "research"], results))
    checker.check("the agents saw the job's values at call time, job after job (no leak from the previous job)",
                  len(research_calls) == 65 and all(s[2] == by_job[r["job_id"]]["extras"] and s[1] == r["case"] for s, r in pairs))
    diag_calls = [s for s in SEEN if s[0] == "diagnosis"]
    checker.check("the Diagnosis saw the job's budget at call time",
                  len(diag_calls) == 64 and [s[3] for s in diag_calls] == [by_job[r["job_id"]]["findings_budget"] for r in results if r["status"] == "completed"])
    checker.check("the legacy Research prompt in every job, and the defaults restored after the run",
                  all(s[4] == "legacy" for s in research_calls) and rdc.rag_config() == {"extras": 10, "findings_budget": "dynamic"})
    records = rie.load_traces("integrated_rag_eval_t", tr_dir)
    checker.check("traces: three sessions; every record carries the job's configuration and its own variation",
                  len(list((tr_dir / "integrated_rag_eval_t").glob("*_s*.jsonl"))) == 3
                  and all(r["extras"] == by_job[f"{r['case']}|{r['variation'].split('|')[1]}|{r['variation'].split('|')[2]}"]["extras"]
                          for r in records)
                  and len({r["variation"] for r in records if r["case"] == "DAN-125" and "|C|rep1|" in r["variation"]}) == 2)
    d_budgets = {(r["case"], r["variation"]): r["record"]["findings_text"]["limits"]["budget"] for r in records if r["agent"] == "diagnosis"}
    checker.check("the Diagnosis trace of each job records its budget",
                  all(b == rie.CONFIGS[v.split("|")[1]]["findings_budget"] for (c, v), b in d_budgets.items()) and len(d_budgets) == 64)
    for args, label in (((rie.plan_jobs(rie.CASES[:2]),), "another plan"),):
        try:
            rie.run(*args, "integrated_rag_eval_t", res_dir, tr_dir)
            refused = False
        except ValueError:
            refused = True
        checker.check(f"resume with {label} under the same run id is refused", refused)
    saved_t = research.TEMPERATURE
    research.TEMPERATURE = 0.3
    try:
        rie.run(jobs, "integrated_rag_eval_t", res_dir, tr_dir)
        refused = False
    except ValueError:
        refused = True
    finally:
        research.TEMPERATURE = saved_t
    checker.check("resume with changed settings (Research temperature) is refused", refused)
    try:
        rie.run(jobs, "diagnosis_cases_x", res_dir, tr_dir)
        refused = False
    except ValueError:
        refused = True
    checker.check("a run id outside the integrated_rag_eval prefix is refused (the 4B scripts read diagnosis_cases_*)", refused)
    man = json.loads((res_dir / "integrated_rag_eval_t.manifest.json").read_text())
    checker.check("the manifest records the configurations, the settings and no secret",
                  man["configs"] == rie.CONFIGS and man["settings"]["research"]["prompt_mode"] == "legacy"
                  and "nvapi" not in json.dumps(man).lower() and "api_key" not in json.dumps(man).lower())

    print("\nAggregation and comparisons (synthetic metrics)")

    def m(case, config, rep, deepened, position, chars):
        return {"job_id": f"{case}|{config}|rep{rep}", "case": case, "config": config, "repetition": rep, "config_ok": True,
                "research": {"expected_deepened": deepened, "expected_position_first_call": position},
                "context": {"last_round": {"findings_text_chars": chars}}, "diagnosis": {"next_step": "finish", "expected_cited_top": deepened}}
    synthetic = [m("X", "A", 1, False, 12, 100), m("X", "A", 2, True, 12, 100), m("X", "B", 1, True, 3, 200), m("X", "B", 2, True, 3, 200),
                 m("Y", "A", 1, True, 1, 100), m("Y", "A", 2, True, 1, 100), m("Y", "B", 1, False, 1, 100), m("Y", "B", 2, False, 1, 100)]
    cells_s = rie.aggregate(synthetic)
    checker.check("repetitions averaged per case x configuration; stability flags",
                  cells_s["X|A"]["means"]["expected_deepened"] == 0.5 and not cells_s["X|A"]["stable_expected_deepened"]
                  and cells_s["X|B"]["stable_expected_deepened"])
    ab = next(c for c in rie.compare(cells_s, ["X", "Y"]) if c["pair"] == "A x B")["metrics"]
    checker.check("per case, by direction: deepened 1 better 1 worse; position (lower is better) 1 better 1 equal",
                  (ab["expected_deepened"]["better"], ab["expected_deepened"]["worse"]) == (1, 1)
                  and (ab["expected_position_first_call"]["better"], ab["expected_position_first_call"]["equal"]) == (1, 1))
    checker.check("descriptive metrics (characters) have no better/worse", "better" not in ab["findings_text_chars"])
    checker.check("the five comparisons of the protocol", [c["pair"] for c in rie.compare(cells_s, ["X"])]
                  == ["A x B", "A x C", "B x D", "C x D", "A x D"])

    src = sorted(rie.TRACES.glob("diagnosis_cases_*_233257_loop"))
    if not src:
        print("\n(the local 4A text traces are not present: metrics and blind checks on real captures skipped)")
    else:
        print("\nMetrics and blind material on a real capture (4A run 233257, 6 incidents, as if A and D)")
        run_id = "integrated_rag_eval_real"
        (tr_dir / run_id).mkdir(parents=True)
        jsonl = next(src[0].glob("*.jsonl"))
        shutil.copy(jsonl, tr_dir / run_id / f"{run_id}_s1.jsonl")
        shutil.copy(jsonl.with_name(jsonl.name[:-6] + ".summary.json"), tr_dir / run_id / f"{run_id}_s1.summary.json")
        rows = json.loads((rie.RESULTS / f"{src[0].name}.json").read_text())
        with (res_dir / f"{run_id}.jsonl").open("w") as f:
            for n, (config, row) in enumerate(((c, r) for c in ("A", "D") for r in rows), 1):
                f.write(json.dumps({"job_id": f"{row['case']}|{config}|rep1", "order": n, "case": row["case"], "config": config,
                                    "repetition": 1, "attempt": 1, "variation": "triage_round_1", "config_ok": True,
                                    "status": "completed", "row": row}) + "\n")
        body = rie.metrics(run_id, res_dir, tr_dir)
        recs = rie.load_traces(run_id, tr_dir)
        reference = json.loads(cc.REFERENCE.read_text())
        j121 = next(x for x in body["per_job"] if x["job_id"] == "DAN-121|A|rep1")
        direct = cc.analyze(reference, cc.select_records(recs, "DAN-121", 2))
        checker.check("12 jobs measured; the 4A evaluator gives the same coverage directly (DAN-121, round 2)",
                      body["jobs_completed"] == 12 and j121["context"]["last_round"]["research_round"] == 2
                      and j121["context"]["last_round"]["elements_complete"] == sum(e["coverage"] == "complete" for e in direct["elements"])
                      and j121["diagnosis"]["research_rounds"] == 2)
        checker.check("research metrics from the capture: 15 candidates in the first call (10 + 5), position and calls",
                      all(x["research"]["candidates_first_call"] == 15 for x in body["per_job"])
                      and all(x["research"]["llm_calls"] > 0 for x in body["per_job"]))
        checker.check("same captures as A and D: every comparison A x D is a tie", all(
            v.get("worse", 0) == 0 and v.get("better", 0) == 0 for v in next(c for c in body["comparisons"] if c["pair"] == "A x D")["metrics"].values()))
        checker.check("a capture whose findings budget is not the job's is flagged (old traces have none)",
                      len(body["config_problems"]) == 12)
        checker.check("the metrics file has no corpus or model text",
                      rows[0]["description"][:60] not in (res_dir / f"{run_id}.metrics.json").read_text())
        blind = rie.build_blind(run_id, res_dir, tr_dir)
        packet = json.loads(Path(blind["packet"]).read_text())
        key = json.loads(Path(blind["key"]).read_text())
        rendered = {(r["case"], r["research_round"]): r["record"]["findings_text"]["rendered"] for r in recs if r["agent"] == "diagnosis"}
        checker.check("blind packet: 12 items, configuration hidden (only in the separate key), files readable by the owner only",
                      blind["items"] == 12 and all(set(p) == {"blind_id", "case", "research_round", "current_incident",
                                                          "delivered_findings_text", "answer", "status", "rubric"} for p in packet)
                  and not any(json.dumps(v)[:40] in json.dumps(packet) for v in key.values())
                      and {v["config"] for v in key.values()} == {"A", "D"} and oct(Path(blind["key"]).stat().st_mode)[-3:] == "600")
        checker.check("each item carries the findings text delivered in the last round (hash of the capture)",
                      all(ct.sha256(p["delivered_findings_text"]) == rendered[(p["case"], p["research_round"])]["sha256"] for p in packet))
        b2_source = Path(rie.__file__).with_name("run_causal_diagnosis_4b2.py").read_text()
        checker.check("the rubric is the 4B.2 one (same five dimensions, main hypothesis and set)",
                      all(f'"{d}"' in b2_source for d in rie.BLIND_DIMS) and set(packet[0]["rubric"]) == {"main_hypothesis", "hypothesis_set", "notes"})
finally:
    research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET = saved
    shutil.rmtree(TMP, ignore_errors=True)

checker.finish()
