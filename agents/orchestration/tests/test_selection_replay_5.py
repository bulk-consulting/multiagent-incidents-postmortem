"""Test: the level 5 selection replay runner (agents/orchestration/experiments/run_selection_replay_5.py). No LLM: the
agent's client is replaced by a fake; the agent's own retry and argument filling run. Needs the local text traces
(they are not versioned); without them only the label check runs.

Run from the repository root:
    python -m agents.orchestration.tests.test_selection_replay_5
"""
import json
import re
import tempfile
from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage

from agents.orchestration.experiments import run_selection_replay_5 as rs
from agents.research import agent, tools
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000  # the fake client needs no pacing

print("The instruction has no labels")
checker.check("no incident ID, provider, product or case detail in the B instruction",
              not re.search(r"DAN-\d+|azure|kinesis|cosmos|aws|amazon|microsoft|google|partition|container|consul", rs.COMPARISON_INSTRUCTION, re.I))

traces_ok = all((rs.TRACES / c["trace"]).exists() for c in rs.CONTEXTS)
if not traces_ok:
    print("\n(the local text traces are not present: replay checks skipped)")
    checker.finish()
    raise SystemExit

contexts = [rs.load_context(spec) for spec in rs.CONTEXTS]

print("\nFrozen histories")
checker.check("6 contexts rebuilt; every message and tool-call argument matches the captured hash (checked in load_context)",
              len(contexts) == 6 and all(c["messages_sha256"] for c in contexts))
hard_849 = next(c for c in contexts if c["context"] == "DAN-197_t2_083849")
checker.check("the 2nd hard capture keeps the two earlier searches and the system reminder (7 messages)",
              len(hard_849["history"]) == 7 and hard_849["reminder_in_history"] and hard_849["llm_call"] == 3)
checker.check("the history ends with the tool result, before the selection (the later answer is not in it)",
              all(type(c["history"][-1]).__name__ in ("ToolMessage", "HumanMessage") for c in contexts))
checker.check("deterministic control: the first three distinct IDs in the presented order",
              all(c["deterministic_control"] == list(dict.fromkeys(c["presented_order"]))[:3] for c in contexts))

print("\nA and B differ only in the system message of the evaluated call")
ok = True
for c in contexts:
    a, b = rs.variant_history(c, "A"), rs.variant_history(c, "B")
    ok &= len(a) == len(b) and all(x is y for x, y in zip(a[1:], b[1:])) and a[0].content == c["history"][0].content \
        and b[0].content == a[0].content + "\n\n" + rs.COMPARISON_INSTRUCTION and isinstance(b[0], SystemMessage)
checker.check("same candidates, order, representation and history; B = A system prompt + the instruction", ok)


class FakeLLM:
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def invoke(self, history, **kw):
        self.seen.append(list(history))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def answer(calls, tokens=100):
    return AIMessage("", tool_calls=[{**c, "id": f"x{k}", "type": "tool_call"} for k, c in enumerate(calls)],
                     usage_metadata={"input_tokens": tokens, "output_tokens": 5, "total_tokens": tokens + 5})


def deepen(*ids):
    return {"name": "search_inside_incidents", "args": {"searches": [{"post_mortem_id": i, "query": "q", "why": "w"} for i in ids]}}


ctx = contexts[0]
job = {"job_id": f"{ctx['context']}|B|rep1", "order": 1, "context": ctx["context"], "group": ctx["group"], "case": ctx["case"],
       "variant": "B", "repetition": 1, "history_sha256": "h"}
saved = (agent.llm_with_tools, tools.search_post_mortems, tools.search_in_post_mortem)


def forbidden(*a, **k):
    raise AssertionError("a tool or search was executed")


tools.search_post_mortems = tools.search_in_post_mortem = forbidden
try:
    print("\nThe evaluation goes through the agent's path and executes nothing")
    known = ctx["known_ids"]
    fake = FakeLLM([answer([deepen("dan-197 ", "DAN-999", known[0], known[1], known[2])])])
    agent.llm_with_tools = lambda: fake
    s, p = rs.run_job(ctx, job)
    checker.check("the client received exactly the B history (production path: agent._call_with_retry)",
                  len(fake.seen) == 1 and fake.seen[0][0].content.endswith(rs.COMPARISON_INSTRUCTION) and fake.seen[0][1:] == ctx["history"][1:])
    checker.check("production semantics: the limit is applied first; DAN-999 (unknown) uses up the 2nd place; only 2 accepted",
                  s["ids_requested"][0] == "DAN-197" and s["ids_rejected"] == ["DAN-999"] and s["ids_valid"] == ["DAN-197", known[0]]
                  and s["ids_excess"] == [known[1], known[2]] and s["expected_selected"] and s["expected_rank"] == 1)
    checker.check("tokens taken from the answer; no text in the structured record (why and query only as hashes)",
                  s["tokens_total"] == 105 and "why" not in json.dumps({k: v for k, v in s.items() if k != "why_sha256"})
                  and p["requests"][0]["why"] == "w")
    fake = FakeLLM([answer([{"name": "find_similar_incidents", "args": {"queries": ["another search"]}}])])
    agent.llm_with_tools = lambda: fake
    s, _ = rs.run_job(ctx, job)
    checker.check("a new search request is recorded as such, not as a selection", s["new_search_requested"] and s["ids_valid"] == [] and s["status"] == "completed")
    fake = FakeLLM([AIMessage(""), answer([deepen(known[0])])])
    agent.llm_with_tools = lambda: fake
    s, _ = rs.run_job(ctx, job)
    checker.check("an empty answer gets the agent's single retry (2 attempts)", s["attempts"] == 2 and s["ids_valid"] == [known[0]])
    fake = FakeLLM([ConnectionError("down")])
    agent.llm_with_tools = lambda: fake
    s, p = rs.run_job(ctx, job)
    checker.check("an execution error is recorded (type only), never as a selection", s["status"] == "execution_error"
                  and s["error_type"] == "ConnectionError" and s["ids_valid"] == [] and "down" not in json.dumps(s))

    print("\nValidation equivalent to production (search_inside_incidents + ToolNode schema check)")
    K = ["DAN-001", "DAN-002", "DAN-003", "DAN-004"]
    v = rs.validate_selection([deepen("DAN-999", "DAN-001", "DAN-002", "DAN-003")], K)
    checker.check("an unknown ID before the limit: rejected, and DAN-003 (4th) is excess, not promoted",
                  v["rejected"] == ["DAN-999"] and v["accepted"] == ["DAN-001", "DAN-002"] and v["excess"] == ["DAN-003"])
    v = rs.validate_selection([deepen("DAN-001", "dan-001", "DAN-002", "DAN-003")], K)
    checker.check("duplicates use up places: DAN-001 accepted twice (as the tool does), unique once for the metrics; DAN-003 excess",
                  v["accepted"] == ["DAN-001", "DAN-001", "DAN-002"] and v["accepted_unique"] == ["DAN-001", "DAN-002"] and v["excess"] == ["DAN-003"])
    v = rs.validate_selection([deepen("DAN-001", "DAN-002", "DAN-004", "DAN-003")], K)
    checker.check("the expected ID after the limit is excess, never accepted", "DAN-003" not in v["accepted"] and v["excess"] == ["DAN-003"])
    v = rs.validate_selection([deepen("DAN-001", "DAN-002"), deepen("DAN-003", "DAN-999", "DAN-004", "DAN-002")], K)
    checker.check("several search_inside_incidents calls: each one has its own limit",
                  [c["accepted"] for c in v["per_call"]] == [["DAN-001", "DAN-002"], ["DAN-003", "DAN-004"]]
                  and v["per_call"][1]["rejected"] == ["DAN-999"] and v["per_call"][1]["excess"] == ["DAN-002"]
                  and v["accepted_unique"] == ["DAN-001", "DAN-002", "DAN-003", "DAN-004"])
    bad = {"name": "search_inside_incidents", "args": {"searches": [{"post_mortem_id": "DAN-001", "query": "q"}]}, "id": "b"}
    v = rs.validate_selection([bad, deepen("DAN-002")], K)
    checker.check("arguments that fail the tool schema (missing why): that call is rejected as a whole, the other one counts",
                  v["invalid_calls"] == 1 and v["per_call"][0]["schema_valid"] is False and v["accepted"] == ["DAN-002"])
    fake = FakeLLM([answer([{"name": "search_inside_incidents", "args": {"searches": "not a list"}}])])
    agent.llm_with_tools = lambda: fake
    s, _ = rs.run_job(ctx, job)
    checker.check("invalid arguments are recorded without stopping the benchmark", s["status"] == "completed"
                  and s["invalid_argument_calls"] == 1 and s["ids_valid"] == [])
    production_order = "for search in searches[:MAX_POST_MORTEMS_PER_CALL]:" in __import__("inspect").getsource(tools.search_inside_incidents.func)
    checker.check("the production tool still applies the limit before checking the IDs (the semantics reproduced)", production_order)

    print("\nPlan and resume")
    jobs = rs.plan_jobs(contexts)
    pairs = [(jobs[i], jobs[i + 1]) for i in range(0, len(jobs), 2)]
    checker.check("36 jobs: 6 contexts x 2 variants x 3 repetitions, A/B side by side, the first one alternating, deterministic",
                  len(jobs) == 36 and all(a["context"] == b["context"] and {a["variant"], b["variant"]} == {"A", "B"} for a, b in pairs)
                  and len({a["variant"] for a, _ in pairs}) == 2 and rs.plan_jobs(contexts) == jobs)
    agent.llm_with_tools = lambda: type("F", (), {"invoke": lambda self, h, **k: answer([deepen(h and known[0])])})()
    tmp = Path(tempfile.mkdtemp())
    (tmp / "r").mkdir()
    first = rs.run(contexts, jobs, "run_t", results_dir=tmp / "r", traces_dir=tmp / "t", limit=5)
    second = rs.run(contexts, jobs, "run_t", results_dir=tmp / "r", traces_dir=tmp / "t")
    ids = [json.loads(line)["job_id"] for line in (tmp / "r" / "run_t.jsonl").read_text().splitlines()]
    checker.check("resume: 5 jobs, then the 31 missing ones, none repeated", first["ran"] == 5 and second["ran"] == 31 and len(set(ids)) == 36 == len(ids))
    try:
        rs.run(contexts[:2], rs.plan_jobs(contexts[:2]), "run_t", results_dir=tmp / "r", traces_dir=tmp / "t")
        refused = False
    except ValueError:
        refused = True
    checker.check("another plan under the same run id is refused", refused)
    saved_temperature = agent.TEMPERATURE
    agent.TEMPERATURE = 0.5
    try:
        rs.run(contexts, jobs, "run_t", results_dir=tmp / "r", traces_dir=tmp / "t")
        refused = False
    except ValueError:
        refused = True
    finally:
        agent.TEMPERATURE = saved_temperature
    checker.check("a resume with changed model settings (temperature) is refused", refused)
    import copy
    changed = copy.deepcopy(contexts)
    ai = next(m for m in changed[1]["history"] if getattr(m, "tool_calls", None))
    ai.tool_calls[0]["args"] = {"queries": ["a different frozen query"]}
    try:
        rs.run(changed, jobs, "run_t", results_dir=tmp / "r", traces_dir=tmp / "t")
        refused = False
    except ValueError:
        refused = True
    checker.check("a resume with changed frozen tool-call arguments (message contents unchanged) is refused",
                  refused and all(a.content == b.content for a, b in zip(changed[1]["history"], contexts[1]["history"])))
    man_text = (tmp / "r" / "run_t.manifest.json").read_text()
    contents = [m.content for c in contexts for m in c["history"] if len(m.content) > 80]
    checker.check("the manifest has no message text (only IDs, hashes and settings)",
                  rs.COMPARISON_INSTRUCTION not in man_text and not any(t[:80] in man_text for t in contents))
finally:
    agent.llm_with_tools, tools.search_post_mortems, tools.search_in_post_mortem = saved

checker.finish()
