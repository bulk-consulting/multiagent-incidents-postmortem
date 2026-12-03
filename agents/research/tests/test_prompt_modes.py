"""Test: the prompt modes of the Research agent (legacy, modular_all, conditional) and the selection of skills by
the state of the run (configuration C of the skills plan, phase 2).

The model AND the database are replaced by fakes, as in test_agent_flow.py: it runs in a few seconds, without NIM or
Postgres. What the fake model receives is exactly what ChatNVIDIA would send to the provider.

Run from the repository root:
    python -m agents.research.tests.test_prompt_modes
"""
import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from agents.research import agent, prompts, tools
from agents.shared.skill_loader import load_skills
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000  # the fake model answers at once

SEARCH, SELECTION, REFINEMENT = prompts.SKILL_ORDER
SKILLS = load_skills(prompts.SKILLS_DIR)


def expected_prompt(*names):
    return prompts.BASE_HEAD + "".join(SKILLS[name].body for name in names) + prompts.BASE_TAIL


# ---------------------------------------------------------------- fake corpus: "nothing" finds nothing

def incident(n):
    i = f"DAN-{n:03d}"
    return {"post_mortem_id": i, "company": f"Company {n}", "title": f"Outage {n}", "url": None,
            "summary": f"Summary of incident {n}: a storage cluster failed after a change. " * 3,
            "similarity": 0.9 - n / 100, "best_chunk": {"type": "text", "section": "", "content": ""},
            "passages": [{"section": "What happened", "content": f"{i} similar passage. " + "x" * 250,
                          "similarity": 0.8}]}


CORPUS = [incident(n) for n in range(1, 41)]


def fake_search_post_mortems(query, n_docs, n_passages, exclude=None):
    if "nothing" in query.lower():
        return []
    start = 0 if "incident" in query.lower() or query.startswith("REQ") else 10
    found = [r for r in CORPUS[start:] if r["post_mortem_id"] not in set(exclude or [])]
    return [{**r, "passages": [dict(d) for d in r["passages"]]} for r in found[:n_docs]]


def fake_search_in_post_mortem(post_mortem_id, query, n):
    return [{"section": "Root cause", "content": f"{post_mortem_id} cause: " + "c" * 250, "similarity": 0.7},
            {"section": "Remediation", "content": f"{post_mortem_id} fix: " + "f" * 250, "similarity": 0.4}][:n]


tools.search_post_mortems = fake_search_post_mortems
tools.search_in_post_mortem = fake_search_in_post_mortem


# ---------------------------------------------------------------- fake model, safe for runs in parallel

def find(*queries):
    return {"name": "find_similar_incidents", "args": {"queries": list(queries)}}


def deepen(*ids):
    return {"name": "search_inside_incidents",
            "args": {"searches": [{"post_mortem_id": i, "query": "cause fix", "why": f"{i} looks similar"} for i in ids]}}


class FakeLLM:
    """One script of answers per run, chosen by a token written in the run's description. Records what each run sent."""

    def __init__(self):
        self.scripts, self.sent, self.lock = {}, {}, threading.Lock()

    def script(self, token, answers):
        with self.lock:
            self.scripts[token], self.sent[token] = list(answers), []

    def invoke(self, history, **kw):
        token = next(t for t in self.scripts if t in history[1].content)
        with self.lock:
            self.sent[token].append(list(history))
            answer = self.scripts[token].pop(0) if self.scripts[token] else "Done."
        if isinstance(answer, dict):
            return AIMessage("", tool_calls=[{**answer, "id": f"{token}-{len(self.sent[token])}", "type": "tool_call"}])
        return AIMessage(answer)


FAKE = FakeLLM()
agent.llm_with_tools = lambda: FAKE


def run(token, answers, mode=None, request="", previous=None, description="Storage incident: reads fail."):
    """Runs the agent with a script; returns (state, the system prompt of each call, as sent)."""
    FAKE.script(token, answers)
    kwargs = {} if mode is None else {"prompt_mode": mode}
    state = agent.run_agent(f"[{token}] {description}", ["reads fail"], request=request, previous=previous, **kwargs)
    systems = []
    for history in FAKE.sent[token]:
        checker_ok = isinstance(history[0], SystemMessage) and sum(isinstance(m, SystemMessage) for m in history) == 1
        systems.append(history[0].content if checker_ok else None)
    return state, systems


def logged(state, field):
    return [call.get(field) for call in state["llm_calls"]]


# ---------------------------------------------------------------- the selection, alone

print("The selection matrix (prompts.select_skills)")
checker.check("first round, no incidents yet: incident-search", prompts.select_skills("first_round", False) == (SEARCH,))
checker.check("first round, incidents to evaluate: + incident-selection",
              prompts.select_skills("first_round", True) == (SEARCH, SELECTION))
checker.check("refinement, no incidents: incident-search + research-refinement",
              prompts.select_skills("refinement", False) == (SEARCH, REFINEMENT))
checker.check("refinement, incidents: the three, in the order of the legacy prompt",
              prompts.select_skills("refinement", True) == (SEARCH, SELECTION, REFINEMENT))
checker.check("never the same skill twice", all(len(set(prompts.select_skills(s, c))) == len(prompts.select_skills(s, c))
                                                for s in prompts.STAGES for c in (False, True)))
try:
    prompts.select_skills("unknown", True)
    ok = False
except ValueError:
    ok = True
checker.check("an unknown stage is an error", ok)

print("\nThe prompt of each mode (prompts.system_prompt)")
checker.check("legacy: SYSTEM_PROMPT, no skills", prompts.system_prompt("legacy", "refinement", True) == (prompts.SYSTEM_PROMPT, ()))
checker.check("modular_all: identical to SYSTEM_PROMPT, with the three skills, whatever the state",
              all(prompts.system_prompt("modular_all", s, c) == (prompts.SYSTEM_PROMPT, prompts.SKILL_ORDER)
                  for s in prompts.STAGES for c in (False, True)))
checker.check("conditional: head + the chosen skills + tail",
              all(prompts.system_prompt("conditional", s, c)[0] == expected_prompt(*prompts.select_skills(s, c))
                  for s in prompts.STAGES for c in (False, True)))
text, _ = prompts.system_prompt("conditional", "refinement", False)
checker.check("known difference: the steps keep their numbers (here 1 and 5, without 2-4)",
              "\n1. Write queries" in text and "\n5. If there is a REQUEST" in text and "\n2. " not in text)
try:
    prompts.system_prompt("other", "first_round", False)
    ok = False
except ValueError:
    ok = True
checker.check("an unknown mode is an error", ok)

# ---------------------------------------------------------------- the selection follows the run

print("\nFirst round, conditional: the skills follow the state before each call")
state, systems = run("first", [find("a"), deepen("DAN-012")], mode="conditional")
checker.check("1st call (nothing found yet): only incident-search", systems[0] == expected_prompt(SEARCH))
checker.check("2nd call (after a search that found incidents): + incident-selection",
              systems[1] == expected_prompt(SEARCH, SELECTION))
checker.check("research-refinement never, in a first round", all("5. If there is a REQUEST" not in s for s in systems))
checker.check("logged per call: mode, skills and the hash of the prompt really sent",
              logged(state, "prompt_mode") == ["conditional"] * 2
              and logged(state, "skills") == [[SEARCH], [SEARCH, SELECTION]]
              and logged(state, "system_prompt_sha256") == [hashlib.sha256(s.encode()).hexdigest() for s in systems]
              and logged(state, "system_prompt_chars") == [len(s) for s in systems])
checker.check("the Phase 0A metrics are still logged", all(k in state["llm_calls"][0] for k in
              ("seconds", "model_seconds", "usage", "finish_reason", "messages_chars", "tool_calls", "invalid", "fields_filled")))
checker.check("the findings are built as before", state["findings"][0]["post_mortem_id"] == "DAN-012")

print("\nAn empty search result is not a candidate")
state, systems = run("empty", [find("nothing a"), find("nothing b"), "No incident fits."], mode="conditional",
                     description="NOTHING matches here")
empty_results = [m for m in state["messages"] if isinstance(m, ToolMessage) and m.name == "find_similar_incidents"]
checker.check("the searches really came back empty", empty_results and all(not m.artifact["post_mortems"] for m in empty_results))
checker.check("so incident-selection never comes in", logged(state, "skills") == [[SEARCH]] * 3)
state, systems = run("transition", [find("nothing a"), find("b"), deepen("DAN-011")], mode="conditional",
                     description="NOTHING matches here")
checker.check("an empty search, then one with incidents: selection comes in only after the second",
              logged(state, "skills") == [[SEARCH], [SEARCH], [SEARCH, SELECTION]])

print("\nRefinement: the stage comes from run_agent (previous round), not from the candidates")
first_state, _ = run("round1", [find("a"), deepen("DAN-012", "DAN-003")], mode="conditional")
state, systems = run("refine-cands", [deepen("DAN-021")], mode="conditional", request="REQ metadata", previous=first_state)
checker.check("with new candidates from refinement_search: the three skills from the 1st call",
              logged(state, "skills") == [[SEARCH, SELECTION, REFINEMENT]]
              and systems[0] == expected_prompt(SEARCH, SELECTION, REFINEMENT))
state, systems = run("refine-none", [find("b"), deepen("DAN-011")], mode="conditional", request="nothing req",
                     previous=first_state, description="NOTHING matches here")
checker.check("previous findings, but refinement_search finds nothing new: search + refinement, then selection after "
              "a search with incidents", not state.get("refinement_candidates")
              and logged(state, "skills") == [[SEARCH, REFINEMENT], [SEARCH, SELECTION, REFINEMENT]])
state, systems = run("refine-empty", [find("b"), deepen("DAN-011")], mode="conditional", request="REQ x",
                     previous={"findings": [], "seen_ids": []})
checker.check("a refinement whose earlier round found nothing is still a refinement",
              state["stage"] == "refinement" and logged(state, "skills")[0] == [SEARCH, REFINEMENT])

# ---------------------------------------------------------------- legacy and modular_all

print("\nlegacy and modular_all send the same text")
legacy_state, legacy_systems = run("mode-legacy", [find("a"), find("b"), deepen("DAN-012")], mode="legacy")
all_state, all_systems = run("mode-all", [find("a"), find("b"), deepen("DAN-012")], mode="modular_all")
checker.check("legacy: SYSTEM_PROMPT in every call", legacy_systems == [prompts.SYSTEM_PROMPT] * 3)
checker.check("modular_all: the same text in every call", all_systems == legacy_systems)
checker.check("the same hash logged; the skills say how it was built",
              logged(all_state, "system_prompt_sha256") == logged(legacy_state, "system_prompt_sha256")
              and logged(legacy_state, "skills") == [[]] * 3 and logged(all_state, "skills") == [list(prompts.SKILL_ORDER)] * 3)
checker.check("the rest of the messages is the same too (the reminder included)",
              [[m.content for m in h[1:]] for h in FAKE.sent["mode-all"]]
              == [[m.content.replace("mode-legacy", "mode-all") for m in h[1:]] for h in FAKE.sent["mode-legacy"]])

print("\nDefault behavior")
state, systems = run("default", [find("a"), deepen("DAN-012")])
checker.check("without prompt_mode: modular_all (production), the SYSTEM_PROMPT text, the three skills",
              logged(state, "prompt_mode") == ["modular_all"] * 2 and systems == [prompts.SYSTEM_PROMPT] * 2
              and logged(state, "skills") == [list(prompts.SKILL_ORDER)] * 2)
try:
    agent.run_agent("x", [], prompt_mode="skills")
    ok = False
except ValueError as error:
    ok = "unknown prompt mode" in str(error)
checker.check("an unknown mode is refused before running", ok)

print("\nRuns with different modes in parallel do not mix")
plan = [("par-legacy", "legacy"), ("par-cond", "conditional"), ("par-all", "modular_all"), ("par-cond2", "conditional")] * 3
plan = [(f"{token}-{k}", mode) for k, (token, mode) in enumerate(plan)]
with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(lambda job: (job, run(job[0], [find("a"), deepen("DAN-012")], mode=job[1])), plan))
expected = {"legacy": [prompts.SYSTEM_PROMPT] * 2, "modular_all": [prompts.SYSTEM_PROMPT] * 2,
            "conditional": [expected_prompt(SEARCH), expected_prompt(SEARCH, SELECTION)]}
checker.check("12 runs in 4 threads: each one sent the prompts of its own mode",
              all(systems == expected[mode] and logged(state, "prompt_mode") == [mode] * 2
                  for (token, mode), (state, systems) in results))

print("\nrun_research_scenarios.py")
from agents.orchestration.experiments import run_research_scenarios as scenarios  # noqa: E402

job = {"case": "DAN-012", "round": 1, "symptoms": ["reads fail"], "trigger": None, "input": "concat",
       "text": "[scen-cond] Storage incident: reads fail."}
FAKE.script("scen-cond", [find("a"), deepen("DAN-012")])
row = scenarios.run_one(job, "conditional")
checker.check("run_one passes the mode, and the row says it", row["prompt_mode"] == "conditional" and row["deepened"])
checker.check("each call detail has the mode, the skills and the hash",
              [d["skills"] for d in row["llm_call_details"]] == [[SEARCH], [SEARCH, SELECTION]]
              and all(d["prompt_mode"] == "conditional" and len(d["system_prompt_sha256"]) == 64 for d in row["llm_call_details"]))
FAKE.script("scen-cond", [find("a"), deepen("DAN-012")])
row = scenarios.run_one(job)
checker.check("run_one without a mode: legacy, as in the baseline",
              row["prompt_mode"] == "legacy" and all(d["skills"] == [] for d in row["llm_call_details"]))

checker.finish()
