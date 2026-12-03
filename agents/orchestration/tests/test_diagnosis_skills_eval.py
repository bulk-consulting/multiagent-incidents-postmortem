"""Test: the layer 2 runner of the Diagnosis skills (agents/orchestration/experiments/run_diagnosis_skills_eval.py), offline.
No LLM, no database, no network: synthetic frozen rounds and a fake client; the real agents.diagnosis.agent.run_agent runs.

Run from the repository root:
    python -m agents.orchestration.tests.test_diagnosis_skills_eval
"""
import json
import tempfile
from pathlib import Path

from agents.diagnosis import agent as diagnosis
from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import causal_format_4b1 as fb
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as rx
from agents.orchestration.experiments import run_diagnosis_skills_eval as ev
from agents.triage.tests.checks import Checker
from rag import limite_llm

limite_llm.LLM_RPM = 10_000  # the fake client still goes through the rate limiter of production

checker = Checker()
ORIGINAL = (diagnosis.user_message, diagnosis.chat, diagnosis.run_agent)


def finding(pm, deepened=True):
    return {"post_mortem_id": pm, "company": "Co", "title": "T", "summary": "S.", "deepened": deepened,
            **({"why": "W.", "passages": [{"section": "s", "content": "word " * 300, "query_source": "llm"}]} if deepened else {})}


def synthetic_round(case, rnd=1):
    findings = [finding(case), finding("DAN-901"), finding("DAN-902", deepened=False)]
    args = ("Current incident text.", {"affected_service": "db", "symptoms": ["slow"]}, findings, rnd, 3, [])
    text_a, shown = fb.render(findings)
    n = fb.presented_count(findings, shown, text_a)
    limits, _ = fb.distribute_c(findings, n)
    text_c, _ = fb.render(findings, limits, presented=n)
    prefix = dp.user_message(*args)[:len(dp.user_message(*args)) - len(text_a)]
    contexts = {v: {"findings_text": t, "user": prefix + t, "findings_text_sha256": rx.sha(t), "user_sha256": rx.sha(prefix + t),
                    "findings_text_chars": len(t), "user_chars": len(prefix + t)} for v, t in (("A", text_a), ("C", text_c))}
    return {"case": case, "research_round": rnd, "source_run": "synthetic", "variation": "v", "args": args, "prefix_sha256": rx.sha(prefix),
            "system_sha256": rx.sha(dp.SYSTEM_PROMPT), "contexts": contexts, "finding_ids": [f["post_mortem_id"] for f in findings],
            "deepened_ids": [f["post_mortem_id"] for f in findings if f.get("deepened")], "presented_ids": [f["post_mortem_id"] for f in findings[:n]]}


def answer(based_on):
    return json.dumps({"hypotheses": [{"cause": "c", "based_on": list(based_on), "matches": "m", "differs": "d", "same_trigger": "yes",
                                       "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}],
                       "gaps": [], "search_request": "x", "questions_for_analyst": []})


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, messages, **kwargs):
        self.calls.append([dict(m) for m in messages])
        return {"role": "assistant", "content": self.replies.pop(0)}


rounds = [synthetic_round(f"DAN-90{k}", rnd) for k, rnd in ((3, 1), (4, 1), (5, 2))]

print("The plan")
jobs = ev.plan_jobs(rounds)
checker.check("3 rounds x 2 arms x 2 repetitions = 12 jobs (the real plan: 10 rounds -> 40)", len(jobs) == 12)
checker.check("each round has both arms in each repetition, once each", all(
    sorted(j["arm"] for j in jobs if (j["case"], j["research_round"], j["repetition"]) == key) == sorted(ev.ARMS)
    for key in {(j["case"], j["research_round"], j["repetition"]) for j in jobs}))
keys = list(dict.fromkeys((j["case"], j["research_round"], j["repetition"]) for j in jobs))
firsts = [next(j["arm"] for j in jobs if (j["case"], j["research_round"], j["repetition"]) == key) for key in keys]
checker.check("the order of the arms alternates (neither arm is always first)", set(firsts) == set(ev.ARMS))
checker.check("job ids are unique and the orders are 1..N", len({j["job_id"] for j in jobs}) == 12 and [j["order"] for j in jobs] == list(range(1, 13)))
checker.check("the planned system hash of each arm is that of its prompt; the user message is the same in both arms",
              all(j["system_sha256"] == rx.sha(dp.system_prompt(j["arm"])[0]) for j in jobs)
              and len({(j["case"], j["user_sha256"]) for j in jobs}) == 3 and len({j["system_sha256"] for j in jobs}) == 2)
checker.check("the legacy arm is the production prompt", rx.sha(dp.SYSTEM_PROMPT) == next(j for j in jobs if j["arm"] == "legacy")["system_sha256"])

print("\nOne job per arm")
out = {}
for arm in ev.ARMS:
    client = FakeClient([answer(["DAN-903"])])
    job = next(j for j in jobs if j["arm"] == arm and j["case"] == "DAN-903")
    out[arm] = (ev.run_job(rounds[0], job, client), client)
(sl, pl), cl = out["legacy"][0], out["legacy"][1]
(sp, pp), cp = out["procedural"][0], out["procedural"][1]
checker.check("legacy sends SYSTEM_PROMPT; procedural sends the procedural prompt; the user message is the same",
              cl.calls[0][0]["content"] == dp.SYSTEM_PROMPT and cp.calls[0][0]["content"] == dp.system_prompt("procedural")[0]
              != dp.SYSTEM_PROMPT and cl.calls[0][1] == cp.calls[0][1])
checker.check("both records say the arm and the mode, with the hashes verified and the same frozen findings",
              (sl["arm"], sl["prompt_mode"], sp["arm"], sp["prompt_mode"]) == ("legacy", "legacy", "procedural", "procedural")
              and sl["messages_verified"] and sp["messages_verified"] and sl["findings_text_sha256"] == sp["findings_text_sha256"]
              and sl["context"] == sp["context"] == "C" and pl["variant"] == "legacy" and pp["variant"] == "procedural")
checker.check("the same answer gives the same result in both arms (the rules of code are the same)",
              sl["hypotheses"] == sp["hypotheses"] and sl["next_step"] == sp["next_step"] == "report" and sl["evidence_sufficient"] and sp["evidence_sufficient"])
checker.check("no token is invented for a client without metadata", sl["tokens"] is None and sp["tokens"] is None)
checker.check("the production functions are restored", (diagnosis.user_message, diagnosis.chat, diagnosis.run_agent) == ORIGINAL)

print("\nRun, resume, metrics, blind material")
with tempfile.TemporaryDirectory() as tmp:
    results, traces = Path(tmp) / "results", Path(tmp) / "traces"
    results.mkdir()
    traces.mkdir()
    # legacy, repetition 2: another incident is cited; every other job cites the expected one
    replies = [answer(["DAN-901"] if j["arm"] == "legacy" and j["repetition"] == 2 else [j["case"]]) for j in jobs]
    first = ev.run(rounds, jobs, "t1", client=FakeClient(replies[:5]), results_dir=results, traces_dir=traces, limit=5)
    second = ev.run(rounds, jobs, "t1", client=FakeClient(replies[5:]), results_dir=results, traces_dir=traces)
    lines = [json.loads(line) for line in (results / "t1.jsonl").read_text().splitlines()]
    checker.check("the run stops at the limit and the resume runs only the jobs not done (no job twice)",
                  (first["ran"], second["done_before"], second["ran"]) == (5, 5, 7) and len(lines) == 12
                  and len({r["job_id"] for r in lines}) == 12)
    manifest_saved = json.loads((results / "t1.manifest.json").read_text())
    checker.check("the manifest has the plan, the system hash of each arm and the sha256 of every skill file",
                  manifest_saved["jobs_planned"] == 12 and set(manifest_saved["arms"]) == set(ev.ARMS)
                  and any(k.startswith("skills_procedural/") for k in manifest_saved["skill_files_sha256"])
                  and any(k.startswith("skills/") for k in manifest_saved["skill_files_sha256"]))
    manifest_saved["skill_files_sha256"]["skills_procedural/causal-diagnosis/SKILL.md"] = "changed"
    (results / "t1.manifest.json").write_text(json.dumps(manifest_saved))
    try:
        ev.run(rounds, jobs, "t1", client=FakeClient([]), results_dir=results, traces_dir=traces)
        refused_resume = False
    except ValueError:
        refused_resume = True
    checker.check("a resume with another skill text is refused", refused_resume)
    m = ev.metrics("t1", results)
    checker.check("metrics: 6 jobs per arm, all valid on the first try, no config problem",
                  all(m["arms"][a]["jobs"] == 6 and m["arms"][a]["valid"] == 6 and m["arms"][a]["first_try"] == 6
                      and m["arms"][a]["config_problems"] == [] for a in ev.ARMS))
    checker.check("metrics: expected incident first - procedural 6 of 6, legacy 3 of 6 (its repetition 2 cites another incident)",
                  m["arms"]["procedural"]["expected_first"] == 6 and m["arms"]["legacy"]["expected_first"] == 3)
    checker.check("metrics per round: one cell per round with both arms, the difference and the stability",
                  len(m["rounds"]) == 3 and all(set(c) == {"legacy", "procedural", "difference"} for c in m["rounds"].values())
                  and all(c["difference"]["expected_first"] == 1 and c["legacy"]["stable_top_cites"] is False
                          and c["procedural"]["stable_top_cites"] for c in m["rounds"].values()))
    checker.check("tokens and cost stay unknown (None), never zero, without provider metadata",
                  m["arms"]["legacy"]["mean_total_tokens"] is None and m["arms"]["legacy"]["total_cost"] is None)

print("\nGuards")
try:
    ev.check_provider()
    refused = False
except SystemExit:
    refused = True
checker.check("a real run is refused unless the provider is DeepInfra (here it is not configured)", refused or ev.llm.PROVIDER == "deepinfra")
checker.check("the rubric asks about causal correctness and support, not only about the expected incident",
              {"cause_plausible", "mechanism_supported", "same_answers_honest", "contradictions_and_unknowns", "unsupported_claims"} <= set(ev.RUBRIC))

checker.finish()
