"""Test: the Research skills evaluation of run_integrated_rag_eval.py (--skills): the plan (32 jobs, RAG D, two prompt modes),
the prompt table (modular_all = legacy), the manifest and its resume rules (nothing of an earlier run is overwritten, the skill
texts are part of the settings), the prompt mode reaching the Research agent and the records, the control read from the
finished run (read only), and the comparisons. The Research agent is a fake; the Diagnosis agent is the real one with a fake
client. Everything goes to a temporary folder. No LLM, no search.

Run from the repository root:
    python -m agents.orchestration.tests.test_skills_eval
"""
import json
import shutil
import tempfile
from pathlib import Path

from agents.diagnosis import agent as diagnosis
from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import run_diagnosis_cases as rdc
from agents.orchestration.experiments import run_integrated_rag_eval as rie
from agents.orchestration.experiments import run_research_scenarios as rrs
from agents.research import agent as research
from agents.research import prompts as rp
from agents.research import tools
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000
TMP = Path(tempfile.mkdtemp(prefix="skills_eval_test_"))
(TMP / "results").mkdir()
SEEN = []


def fake_research(description, symptoms, request="", previous=None, prompt_mode="legacy", trace_config=None):
    case = trace_config.ids["case"] if trace_config else "?"
    SEEN.append((case, prompt_mode, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET))
    findings = [{"post_mortem_id": pm, "company": "Co", "title": "T", "summary": "s", "deepened": True,
                 "passages": [{"section": "Root cause", "content": "cause " * 50, "origin": "deep_search", "query": "q",
                               "query_source": "cause", "similarity": 0.5}] } for pm in dict.fromkeys([case, "DAN-211"])]
    state = {"findings": findings, "plan": {"warnings": []}, "messages": [], "search_log": [],
             "llm_calls": [{"seconds": 1, "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
                            "tool_calls": [], "invalid": [], "prompt_mode": prompt_mode, "skills": []}]}
    if trace_config:
        state["context_trace"] = {"status": "complete", "failures": [], "ids": dict(trace_config.ids), "mode": trace_config.mode}
    return state


ANSWER = json.dumps({"hypotheses": [{"cause": "c", "based_on": ["DAN-211"], "matches": "m", "differs": "d",
                                     "same_trigger": "yes", "same_component": "yes", "same_mechanism": "yes",
                                     "confidence": "high"}], "gaps": [], "search_request": "", "questions_for_analyst": []})
saved = (research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET)
rdc.research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE = fake_research, lambda m, **k: {"role": "assistant", "content": ANSWER}, TMP, TMP

try:
    print("Plan")
    jobs = rie.plan_skills_jobs()
    cells = {(j["case"], j["prompt_mode"], j["repetition"]) for j in jobs}
    checker.check("32 jobs: 8 incidents x 2 modes x 2 repetitions, each once, deterministic; 16 per mode",
                  len(jobs) == 32 == len(cells) and rie.plan_skills_jobs() == jobs
                  and [sum(j["prompt_mode"] == m for j in jobs) for m in rie.SKILL_MODES] == [16, 16]
                  and sorted({j["case"] for j in jobs}) == sorted(rie.CASES))
    checker.check("the RAG is D in every job and the config label is the mode",
                  all((j["extras"], j["findings_budget"]) == (10, "dynamic") and j["config"] == j["prompt_mode"] for j in jobs))
    checker.check("no legacy and no modular_all job (the control is the finished run; modular_all is offline only)",
                  {j["prompt_mode"] for j in jobs} == set(rie.SKILL_MODES))
    firsts = [rie.SKILL_MODES.count(j["prompt_mode"]) and j["prompt_mode"] for j in jobs[::2]]
    checker.check("the modes of a case run together; each mode goes first in half of the cases",
                  all(jobs[i]["case"] == jobs[i + 1]["case"] and jobs[i]["prompt_mode"] != jobs[i + 1]["prompt_mode"] for i in range(0, 32, 2))
                  and firsts.count("conditional") == 8 and firsts.count("conditional_procedural") == 8)
    one = rie.plan_skills_jobs(("conditional_procedural",))
    checker.check("one mode alone is possible (the two hypotheses are not tied): 16 jobs", len(one) == 16)

    print("\nPrompts (offline)")
    table = rie.prompt_table()
    checker.check("modular_all reproduces the legacy prompt exactly", table["modular_all_equals_legacy"] is True
                  and table["modes"]["modular_all"]["first_round|candidates=False"]["sha256"] == table["modes"]["legacy"]["first_round|candidates=False"]["sha256"])
    cond, proc = table["modes"]["conditional"], table["modes"]["conditional_procedural"]
    checker.check("conditional and conditional_procedural select the same skills in every state; only the text differs",
                  all(cond[k]["skills"] == proc[k]["skills"] and cond[k]["sha256"] != proc[k]["sha256"] for k in cond))
    checker.check("the legacy mode has no skills", all(v["skills"] == [] for v in table["modes"]["legacy"].values()))
    hashes = rie.skills_hashes(rie.SKILL_MODES)
    checker.check("the skill files of both folders are hashed (3 skills each)",
                  all(any(k.startswith(n) for k in files) for files in hashes.values() for n in rp.SKILL_ORDER))

    print("\nManifest and resume")
    res_dir, tr_dir = TMP / "results", TMP / "ctx"
    rid = "integrated_rag_eval_skills_t"
    man = rie.skills_manifest(jobs, results_dir=res_dir)
    checker.check("the manifest is of kind skills, with the RAG, the prompts, the skill hashes and no secret",
                  man["kind"] == "skills" and man["rag"] == {"extras": 10, "findings_budget": "dynamic"}
                  and man["settings"]["skills_sha256"] and man["settings"]["research"]["prompt_mode"] == list(rie.SKILL_MODES)
                  and "api_key" not in json.dumps(man).lower() and "nvapi" not in json.dumps(man).lower())
    checker.check("the control is declared not interleaved", man["control"]["interleaved_with_the_new_jobs"] is False)
    legacy_settings = rie.settings()
    checker.check("the settings of the original evaluation are unchanged by this work (prompt mode legacy, no skills fields)",
                  legacy_settings["research"]["prompt_mode"] == "legacy" and "skills_sha256" not in legacy_settings
                  and legacy_settings["run_args"]["prompt_mode"] == "legacy")
    first = rie.run(jobs, rid, res_dir, tr_dir, limit=5, man=man)
    seen_after_first = list(SEEN)
    second = rie.run(jobs, rid, res_dir, tr_dir, man=man)
    results = rie.read_results(res_dir / f"{rid}.jsonl")
    done = rie.latest_completed(results)
    by_job = {j["job_id"]: j for j in jobs}
    checker.check("resume: 5 jobs, then the 27 others; 32 completed, none repeated, the first 5 lines untouched",
                  (first["ran"], second["ran"], second["done_before"]) == (5, 27, 5) and len(done) == 32 == len(results))
    checker.check("the Research agent saw the job's prompt mode, with the RAG D, job after job",
                  [(s[1], s[2], s[3]) for s in SEEN] == [(j["prompt_mode"], 10, "dynamic") for j in jobs]
                  and [s[1] for s in seen_after_first] == [j["prompt_mode"] for j in jobs[:5]])
    checker.check("each record carries its prompt mode and a configuration check",
                  all(r["prompt_mode"] == by_job[r["job_id"]]["prompt_mode"] and r["config_ok"] for r in results))
    checker.check("the trace envelope of the run records the prompt mode of each job",
                  all(r["row"]["prompt_mode"] == by_job[r["job_id"]]["prompt_mode"] for r in results))
    checker.check("the defaults of the process are restored after the run (D)", rdc.rag_config() == {"extras": 10, "findings_budget": "dynamic"})
    lines_before = (res_dir / f"{rid}.jsonl").read_text()
    for label, call in (("another plan", lambda: rie.run(rie.plan_skills_jobs(rie.SKILL_MODES[:1]), rid, res_dir, tr_dir,
                                                         man=rie.skills_manifest(rie.plan_skills_jobs(rie.SKILL_MODES[:1]), rie.SKILL_MODES[:1], res_dir))),
                        ("the control run id", lambda: rie.run(jobs, rie.CONTROL_RUN, res_dir, tr_dir, man=man)),
                        ("a non-prefixed id", lambda: rie.run(jobs, "diagnosis_cases_x", res_dir, tr_dir, man=man))):
        try:
            call()
            refused = False
        except ValueError:
            refused = True
        checker.check(f"{label} is refused", refused)
    saved_hashes = rie.skills_hashes
    rie.skills_hashes = lambda modes: {m: {"incident-search/SKILL.md": "changed"} for m in modes}
    try:
        rie.run(jobs, rid, res_dir, tr_dir, man=rie.skills_manifest(jobs, results_dir=res_dir))
        refused = False
    except ValueError:
        refused = True
    finally:
        rie.skills_hashes = saved_hashes
    checker.check("a changed skill text is refused on resume (the texts stay intact for the whole comparison)", refused)
    checker.check("nothing of the earlier results was overwritten by the refusals", (res_dir / f"{rid}.jsonl").read_text() == lines_before)

    print("\nControl and comparisons")
    try:
        rie.control_jobs(res_dir, tr_dir)
        missing = False
    except ValueError:
        missing = True
    checker.check("without the local files of the control run, the metrics stop with a clear error (not an empty control)", missing)
    with (res_dir / f"{rie.CONTROL_RUN}.jsonl").open("w") as f:
        for n, (cfg, case) in enumerate((("A", "DAN-211"), ("D", "DAN-211"), ("D", "DAN-164")), 1):
            f.write(json.dumps({"job_id": f"{case}|{cfg}|rep1", "order": n, "case": case, "config": cfg, "repetition": 1,
                                "attempt": 1, "variation": "v", "config_ok": True, "status": "completed", "row": {}}) + "\n")
    before = (res_dir / f"{rie.CONTROL_RUN}.jsonl").read_text()
    ctl = rie.control_jobs(res_dir, tr_dir)
    checker.check("the control is the D jobs only, relabelled legacy; the control file is not touched",
                  [(r["job_id"], r["config"], r["prompt_mode"]) for r, _ in ctl] == [("DAN-211|legacy|rep1", "legacy", "legacy"), ("DAN-164|legacy|rep1", "legacy", "legacy")]
                  and (res_dir / f"{rie.CONTROL_RUN}.jsonl").read_text() == before)
    checker.check("the budget expected of every label of the skills evaluation (and of the control) is dynamic",
                  all(rie.expected_budget(c) == "dynamic" for c in ("legacy", "conditional", "conditional_procedural")))

    def m(case, config, rep, deepened, tokens):
        return {"job_id": f"{case}|{config}|rep{rep}", "case": case, "config": config, "repetition": rep, "config_ok": True,
                "research": {"expected_deepened": deepened, "tokens_total": tokens}, "context": {"last_round": {}},
                "diagnosis": {"next_step": "report", "expected_cited_top": deepened}}
    synthetic = [m("X", c, r, d, t) for c, d, t in (("legacy", True, 100), ("conditional", True, 90), ("conditional_procedural", False, 150))
                 for r in (1, 2)]
    pairs = rie.compare(rie.aggregate(synthetic), ["X"], rie.SKILL_COMPARISONS)
    checker.check("the comparisons are legacy x conditional, legacy x conditional_procedural and the descriptive one",
                  [c["pair"] for c in pairs] == ["legacy x conditional", "legacy x conditional_procedural", "conditional x conditional_procedural"])
    lc, lp = pairs[0]["metrics"], pairs[1]["metrics"]
    checker.check("by direction: C saves tokens (better), D loses the deepened incident (worse) and costs tokens (worse)",
                  lc["research_tokens"]["better"] == 1 and lp["expected_deepened"]["worse"] == 1 and lp["research_tokens"]["worse"] == 1)
finally:
    research.run_agent, diagnosis.chat, rdc.HERE, rrs.HERE, tools.EXTRA_FROM_LLM, dp.FINDINGS_BUDGET = saved
    shutil.rmtree(TMP, ignore_errors=True)

checker.finish()
