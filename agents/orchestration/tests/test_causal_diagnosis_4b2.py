"""Test: the 4B.2 runner (agents/orchestration/experiments/run_causal_diagnosis_4b2.py), offline. No LLM: the client is
a fake passed to run_job; the real agents.diagnosis.agent.run_agent runs with its rules.

Unit part: a synthetic frozen round. Integration part (local text traces + read-only database, if available): the 10
real rounds and the 60 jobs match level 4B.1, settings and prefixes.

Run from the repository root:
    python -m agents.orchestration.tests.test_causal_diagnosis_4b2
"""
import json
import tempfile
from pathlib import Path

from agents.diagnosis import agent as diagnosis
from agents.diagnosis import prompts as dp
from agents.orchestration.experiments import causal_coverage_4a as cc
from agents.orchestration.experiments import causal_format_4b1 as fb
from agents.orchestration.experiments import run_causal_diagnosis_4b2 as rx
from agents.triage.tests.checks import Checker
from rag import limite_llm

# The fake client replaces diagnosis.chat, but the real agent still sends every call through rag/limite_llm.chamar (10 calls per
# minute by default), so a suite with dozens of simulated calls would sit waiting for the production rate limiter. Same convention as
# the other offline suites that run the real Diagnosis or Research agent with a fake client; the limiter itself is untouched.
limite_llm.LLM_RPM = 10_000

checker = Checker()
ORIGINAL_UM, ORIGINAL_CHAT, ORIGINAL_RUN = diagnosis.user_message, diagnosis.chat, diagnosis.run_agent


def finding(pm, deepened=True, passage="word " * 300):
    return {"post_mortem_id": pm, "company": "Co", "title": "T", "summary": "S.", "deepened": deepened,
            **({"why": "W.", "passages": [{"section": "s", "content": passage, "query_source": "llm"}]} if deepened else {})}


def synthetic_round(case="DAN-900", rnd=1, requests=None):
    findings = [finding(case), finding("DAN-901"), finding("DAN-902", deepened=False)]
    args = ("Current incident text.", {"affected_service": "db", "symptoms": ["slow"]}, findings, rnd, 3, requests or [])
    text_a, shown_a = fb.render(findings)
    n = fb.presented_count(findings, shown_a, text_a)
    limits, _ = fb.distribute_c(findings, n)
    text_c, _ = fb.render(findings, limits, presented=n)
    user_a = dp.user_message(*args)
    prefix = user_a[:len(user_a) - len(text_a)]
    contexts = {v: {"findings_text": t, "user": prefix + t, "findings_text_sha256": rx.sha(t), "user_sha256": rx.sha(prefix + t),
                    "findings_text_chars": len(t), "user_chars": len(prefix + t)} for v, t in (("A", text_a), ("C", text_c))}
    return {"case": case, "research_round": rnd, "source_run": "synthetic", "variation": "v", "args": args,
            "prefix_sha256": rx.sha(prefix), "system_sha256": rx.sha(dp.SYSTEM_PROMPT), "contexts": contexts,
            "finding_ids": [f["post_mortem_id"] for f in findings], "deepened_ids": [f["post_mortem_id"] for f in findings if f.get("deepened")],
            "presented_ids": [f["post_mortem_id"] for f in findings[:n]]}


def answer(based_on=("DAN-900",), next_step_request="", trig="yes"):
    return json.dumps({"hypotheses": [{"cause": "c", "based_on": list(based_on), "matches": "m", "differs": "d",
                                       "same_trigger": trig, "same_component": "yes", "same_mechanism": "yes", "confidence": "high"}],
                       "gaps": ["g"], "search_request": next_step_request, "questions_for_analyst": []})


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, messages, **kwargs):
        self.calls.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"role": "assistant", "content": reply}


rnd = synthetic_round()
job = {"job_id": "DAN-900|r1|A|rep1", "order": 1, "case": "DAN-900", "research_round": 1, "variant": "A", "repetition": 1}

print("Only the findings text changes")
ca, cc_ = FakeClient([answer()]), FakeClient([answer()])
sa, _ = rx.run_job(rnd, job, ca)
sc, _ = rx.run_job(rnd, dict(job, job_id="DAN-900|r1|C|rep1", variant="C"), cc_)
ua, uc = ca.calls[0][1]["content"], cc_.calls[0][1]["content"]
prefix_len = len(ua) - len(rnd["contexts"]["A"]["findings_text"])
checker.check("the system message is the production SYSTEM_PROMPT in both variants",
              ca.calls[0][0]["content"] == cc_.calls[0][0]["content"] == dp.SYSTEM_PROMPT)
checker.check("user messages: the same prefix byte for byte, then the variant findings text, nothing else",
              ua[:prefix_len] == uc[:prefix_len] and ua[prefix_len:] == rnd["contexts"]["A"]["findings_text"]
              and uc[prefix_len:] == rnd["contexts"]["C"]["findings_text"] and ua != uc)
checker.check("the messages passed to the client are hash-verified and the settings are the production ones",
              sa["messages_verified"] and sc["messages_verified"] and sa["settings"]["temperature"] == 0
              and sa["settings"]["max_tokens"] == 4096 and sa["settings"]["options"] == {"chat_template_kwargs": {"enable_thinking": False}})
checker.check("finding_ids and deepened_ids are those of the frozen findings", sa["finding_ids"] == rnd["finding_ids"]
              and sa["deepened_ids"] == rnd["deepened_ids"])
checker.check("no tokens invented", sa["tokens"] is None and "not estimated" in sa["tokens_note"])
checker.check("the production functions are restored after the evaluation",
              diagnosis.user_message is ORIGINAL_UM and diagnosis.chat is ORIGINAL_CHAT)

print("\nThe Diagnosis rules are the production ones")
bad_then_good = FakeClient([answer(based_on=("DAN-999",)), answer()])
s, p = rx.run_job(rnd, job, bad_then_good)
checker.check("a hypothesis based on an incident not in the findings is refused (check_based_on) and corrected",
              s["status"] == "completed" and s["validation_errors"] == 1 and s["client_calls"] == 2 and len(p["corrections"]) == 1)
never = FakeClient(["not json"] * 3)
s, _ = rx.run_job(rnd, job, never)
checker.check("three invalid answers: no_valid_answer after MAX_TURNS calls, no hypotheses scored",
              s["status"] == "no_valid_answer" and s["client_calls"] == diagnosis.MAX_TURNS and "hypotheses" not in s)
rep_round = synthetic_round(requests=["look for disk full"])
repeat = FakeClient([answer(next_step_request="look for disk full", trig="unknown"), answer(next_step_request="another angle on locks", trig="unknown")])
s, _ = rx.run_job(rep_round, job, repeat)
checker.check("a repeated search request at the first turn is refused once (rules.repeats), then accepted as decided",
              s["validation_errors"] >= 1 and s["status"] == "completed")
boom = FakeClient([ConnectionError("network down")])
s, p = rx.run_job(rnd, job, boom)
checker.check("an execution error is recorded as such (type only in the structured record), never as a score",
              s["status"] == "execution_error" and s["error_type"] == "ConnectionError" and "hypotheses" not in s
              and "network down" not in json.dumps(s) and p["error_text"] == "network down")
checker.check("...and the production functions are restored after the error",
              diagnosis.user_message is ORIGINAL_UM and diagnosis.chat is ORIGINAL_CHAT)
diagnosis.run_agent = lambda *a, **k: diagnosis.user_message("other", {}, [], 1, 3, [])
try:
    rx.run_job(rnd, job, FakeClient([answer()]))
    refused = False
except AssertionError:
    refused = True
finally:
    diagnosis.run_agent = ORIGINAL_RUN
checker.check("a call with other arguments than the frozen ones is refused, and the functions are restored",
              refused and diagnosis.user_message is ORIGINAL_UM and diagnosis.chat is ORIGINAL_CHAT)
cited = FakeClient([answer(based_on=("DAN-900", "DAN-902"))])
round_hidden = synthetic_round()
round_hidden["presented_ids"] = ["DAN-900", "DAN-901"]  # DAN-902 in the findings, not presented (as with the global limit)
s, _ = rx.run_job(round_hidden, job, cited)
checker.check("citations of findings received but not presented are recorded separately (validation unchanged)",
              s["status"] == "completed" and s["cited_not_presented"] == ["DAN-902"])

print("\nNo Research call, no causal reference")
import agents.research.agent as research  # noqa: E402
from rag import busca  # noqa: E402
saved = (research.run_agent, busca.buscar, busca.buscar_no_post_mortem, cc.REFERENCE)


def forbidden(*a, **k):
    raise AssertionError("Research or search called")


research.run_agent = busca.buscar = busca.buscar_no_post_mortem = forbidden
cc.REFERENCE = Path("/nonexistent/causal_reference.json")
try:
    s, _ = rx.run_job(rnd, job, FakeClient([answer()]))
    isolated = s["status"] == "completed"
finally:
    research.run_agent, busca.buscar, busca.buscar_no_post_mortem, cc.REFERENCE = saved
checker.check("an evaluation runs with the Research agent, the searches and the reference file all unavailable", isolated)

print("\nPlan, resume and blind material")
rounds = [synthetic_round(f"DAN-{900 + k:03d}") for k in range(10)]
for r in rounds:
    r["args"][2][0]["post_mortem_id"] = r["case"]
jobs = rx.plan_jobs(rounds)
checker.check("60 jobs: 10 rounds x 2 variants x 3 repetitions", len(jobs) == 60
              and {(j["case"], j["variant"], j["repetition"]) for j in jobs} == {(r["case"], v, k) for r in rounds for v in "AC" for k in (1, 2, 3)})
pairs = [(jobs[i], jobs[i + 1]) for i in range(0, 60, 2)]
checker.check("A and C interleaved: each pair is one round with both variants, the first one alternating",
              all(a["case"] == b["case"] and {a["variant"], b["variant"]} == {"A", "C"} for a, b in pairs)
              and len({a["variant"] for a, _ in pairs}) == 2 and [j["variant"] for j in jobs[:4]] != [j["variant"] for j in jobs[20:24]])
checker.check("the plan is deterministic", rx.plan_jobs(rounds) == jobs)
tmp = Path(tempfile.mkdtemp())
res_dir, tr_dir = tmp / "results", tmp / "traces"
res_dir.mkdir()


def always_valid(messages, **kwargs):
    case = next(line.split("[")[1].split("]")[0] for line in messages[1]["content"].splitlines() if line.startswith("### 1."))
    return {"role": "assistant", "content": answer(based_on=(case,))}


rx.RESULTS_4B1 = rx.RESULTS_4B1  # unchanged; manifest only reads its hash
first = rx.run(rounds, jobs, "run_t", client=always_valid, results_dir=res_dir, traces_dir=tr_dir, limit=7)
lines = (res_dir / "run_t.jsonl").read_text().splitlines()
checker.check("a first session stops after 7 jobs (simulated interruption)", first["ran"] == 7 and len(lines) == 7)
second = rx.run(rounds, jobs, "run_t", client=always_valid, results_dir=res_dir, traces_dir=tr_dir)
ids = [json.loads(line)["job_id"] for line in (res_dir / "run_t.jsonl").read_text().splitlines()]
checker.check("resume runs only the 53 missing jobs, no evaluation repeated, all 60 done",
              second["ran"] == 53 and second["done_before"] == 7 and len(ids) == 60 and len(set(ids)) == 60)
checker.check("the structured results have no prompt or model text", all("replies" not in json.loads(line) and "cause" not in json.dumps(json.loads(line).get("hypotheses", "")).replace("cause_sha256", "").replace("cause_chars", "")
                                                                         for line in (res_dir / "run_t.jsonl").read_text().splitlines()))
other_plan = rx.plan_jobs(rounds[:5])
try:
    rx.run(rounds[:5], other_plan, "run_t", client=always_valid, results_dir=res_dir, traces_dir=tr_dir)
    refused = False
except ValueError:
    refused = True
checker.check("resuming a run id with another plan is refused", refused)
blind = rx.build_blind("run_t", rounds, results_dir=res_dir, traces_dir=tr_dir)
packet = json.loads(Path(blind["packet"]).read_text())
key = json.loads(Path(blind["key"]).read_text())
checker.check("blind packet: 60 items, no variant or job id in them; the key is a separate file",
              len(packet) == 60 and all("variant" not in item and "job_id" not in item for item in packet)
              and '"variant"' not in Path(blind["packet"]).read_text() and set(key) == {i["blind_id"] for i in packet})
checker.check("the order is shuffled (not the run order) and each item carries the context delivered in its job",
              [key[i["blind_id"]]["job_id"] for i in packet] != [j["job_id"] for j in jobs]
              and all(i["delivered_findings_text"] == next(r for r in rounds if r["case"] == i["case"])["contexts"][key[i["blind_id"]]["variant"]]["findings_text"] for i in packet))
checker.check("the rubric has the five dimensions for the main hypothesis and for the set",
              all(len(i["rubric"]["main_hypothesis"]) == 5 and len(i["rubric"]["hypothesis_set"]) == 5 for i in packet))

try:
    corpus = fb.Corpus() if sorted(fb.TRACES.glob("diagnosis_cases_*/*.jsonl")) else None
except Exception:  # noqa: BLE001
    corpus = None
if corpus is None:
    print("\n(integration skipped: no local text traces or no database)")
else:
    print("\nIntegration: the 10 real rounds (read-only database, no model call)")
    real = rx.prepare_rounds(corpus, json.loads(rx.RESULTS_4B1.read_text()))
    real_jobs = rx.plan_jobs(real)
    ref = {(r["case"], r["research_round"]): r for r in json.loads(rx.RESULTS_4B1.read_text())["rounds"]}
    checker.check("10 rounds, 60 jobs, A and C findings hashes equal to level 4B.1",
                  len(real) == 10 and len(real_jobs) == 60
                  and all(r["contexts"][v]["findings_text_sha256"] == ref[(r["case"], r["research_round"])]["variants"][v]["findings_text_sha256"]
                          for r in real for v in "AC"))
    checker.check("A user messages are the captured ones; C differs only after the same prefix",
                  all(r["contexts"]["C"]["user"].startswith(r["contexts"]["A"]["user"][:len(r["contexts"]["A"]["user"]) - len(r["contexts"]["A"]["findings_text"])])
                      for r in real))
    root_causes = {}
    for r in real:
        t = (fb.HERE / "postmortems" / f"{r['case']}_rewrite.json").read_text()
        try:
            d = json.loads(t)
        except json.JSONDecodeError:
            d = json.loads(t[t.rindex("\n{"):])
        root_causes[r["case"]] = d["discovered_later"]["root_cause"]
    checker.check("no message contains the historical reference cause of its case",
                  all(root_causes[r["case"]][:120] not in r["contexts"][v]["user"] for r in real for v in "AC"))
    checker.check("the plan of the real rounds is deterministic", rx.plan_jobs(rx.prepare_rounds(corpus, json.loads(rx.RESULTS_4B1.read_text()))) == real_jobs)

checker.finish()
