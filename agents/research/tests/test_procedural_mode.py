"""Test: configuration D of the Research agent (prompt mode "conditional_procedural") and the preservation of A, B and C.

D uses the same selection of skills as C (prompts.select_skills); only the text of the skills changes (skills_procedural/).
These checks cover how the prompt is built and sent, not whether the new instructions make the model better: that
needs the experiments with the model.

The model AND the database are replaced by fakes (as in test_prompt_modes.py). Run from the repository root:
    python -m agents.research.tests.test_procedural_mode
"""
import hashlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import AIMessage

from agents.research import agent, prompts, tools
from agents.shared.skill_loader import load_skills
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000

SEARCH, SELECTION, REFINEMENT = prompts.SKILL_ORDER
ORIGINAL = load_skills(prompts.SKILLS_DIR)
PROCEDURAL = load_skills(prompts.PROCEDURAL_SKILLS_DIR)
STATES = [(stage, cands) for stage in prompts.STAGES for cands in (False, True)]

# The prompts of A, B and C (2026-12-01, commits be41669 and c13ff4b). They must not change with D.
KNOWN = {"legacy": "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87",
         ("first_round", False): "58cef6315caf10210f1672d0767c4b54e93a0776cdb3364e66bb74b112a9b67c",
         ("first_round", True): "db18b4632d3a09bae126587087faf99ea47d4ee6267be6987a4e5021df3d1b6c",
         ("refinement", False): "c53643450d9699c304b69a5ca6466e72939ba9e37288f4ed7696af3cac2fce90",
         ("refinement", True): "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87"}
# Companies of the 12 experimental cases (agents/orchestration/experiments/postmortems): the skills must not name them.
CASE_COMPANIES = ["Amazon", "AppNexus", "BBC", "Buildkite", "CircleCI", "Cloudflare", "Discord", "Fastly", "Gitlab",
                  "GitLab", "Metrist", "Roblox"]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def procedural_prompt(*names):
    return prompts.BASE_HEAD + "".join(PROCEDURAL[name].body for name in names) + prompts.BASE_TAIL


print("A, B and C are unchanged")
checker.check("legacy: the hash of the baseline", sha(prompts.system_prompt("legacy", "first_round", False)[0]) == KNOWN["legacy"])
checker.check("modular_all: still identical to legacy", all(sha(prompts.system_prompt("modular_all", s, c)[0]) == KNOWN["legacy"]
                                                           for s, c in STATES))
checker.check("conditional: the same 4 hashes as before D", all(sha(prompts.system_prompt("conditional", s, c)[0]) == KNOWN[(s, c)]
                                                               for s, c in STATES))
checker.check("the original skills folder still has the original skills (version 1)",
              all(skill.metadata.get("version") == "1" for skill in ORIGINAL.values()))

print("\nD: the same selection, other text")
checker.check("the 3 procedural skills load and validate, with the same names", list(PROCEDURAL) == list(ORIGINAL))
checker.check("they are the procedural versions (metadata) and come from skills_procedural/",
              all(s.metadata.get("variant") == "procedural" and s.path.parent.parent == prompts.PROCEDURAL_SKILLS_DIR.resolve()
                  for s in PROCEDURAL.values()))
checker.check("in the 4 states, D activates exactly the skills of C",
              all(prompts.system_prompt("conditional_procedural", s, c)[1] == prompts.system_prompt("conditional", s, c)[1]
                  == prompts.select_skills(s, c) for s, c in STATES))
checker.check("D = the same head and tail + the procedural bodies of the chosen skills",
              all(prompts.system_prompt("conditional_procedural", s, c)[0] == procedural_prompt(*prompts.select_skills(s, c))
                  for s, c in STATES))
checker.check("D differs from C in every state", all(prompts.system_prompt("conditional_procedural", s, c)[0]
                                                     != prompts.system_prompt("conditional", s, c)[0] for s, c in STATES))
checker.check("the legacy prompt and the shared blocks are inside D unchanged",
              all(prompts.system_prompt("conditional_procedural", s, c)[0].startswith(prompts.BASE_HEAD)
                  and prompts.system_prompt("conditional_procedural", s, c)[0].endswith(prompts.BASE_TAIL) for s, c in STATES))

print("\nThe procedural skills read well alone and do not depend on the cases")
for name, skill in PROCEDURAL.items():
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", skill.body, re.M)]
    checker.check(f"{name}: steps numbered 1..n with no gap", numbers == list(range(1, len(numbers) + 1)) and numbers)
checker.check("no reference to a step by number (e.g. 'step 5', 'point 4') that could be missing",
              not any(re.search(r"\b(step|point|item)s? \d", s.body, re.I) for s in PROCEDURAL.values()))
checker.check("each skill starts with its own heading line", all(s.body.lstrip("\n").split("\n")[0].endswith(":")
                                                                 for s in PROCEDURAL.values()))
checker.check("no incident IDs (DAN-...) in the skills", not any(re.search(r"DAN-\d", s.body + s.description)
                                                              for s in PROCEDURAL.values()))
checker.check("no company names of the experimental cases",
              not any(c.lower() in (s.body + s.description).lower() for c in CASE_COMPANIES for s in PROCEDURAL.values()))
checker.check("the skills use only the agent's real tools",
              set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", "".join(s.body for s in PROCEDURAL.values())))
              <= {"find_similar_incidents", "search_inside_incidents"})
checker.check("the limits they mention are the code's (2 queries, 3 incidents)",
              tools.MAX_QUERIES_PER_CALL == 2 and "up to 2 queries" in PROCEDURAL[SEARCH].body
              and tools.MAX_POST_MORTEMS_PER_CALL == 3 and "up to 3 incidents" in PROCEDURAL[SELECTION].body)

# ---------------------------------------------------------------- the flow, with a fake model and a fake corpus

def incident(n):
    i = f"DAN-{n:03d}"
    return {"post_mortem_id": i, "company": f"Company {n}", "title": f"Outage {n}", "url": None,
            "summary": f"Summary of incident {n}: a storage cluster failed after a change. " * 3,
            "similarity": 0.9 - n / 100, "best_chunk": {"type": "text", "section": "", "content": ""},
            "passages": [{"section": "What happened", "content": f"{i} similar passage. " + "x" * 250, "similarity": 0.8}]}


CORPUS = [incident(n) for n in range(1, 41)]


def fake_search_post_mortems(query, n_docs, n_passages, exclude=None):
    if "nothing" in query.lower():
        return []
    start = 0 if "incident" in query.lower() or query.startswith("REQ") else 10
    found = [r for r in CORPUS[start:] if r["post_mortem_id"] not in set(exclude or [])]
    return [{**r, "passages": [dict(d) for d in r["passages"]]} for r in found[:n_docs]]


def fake_search_in_post_mortem(post_mortem_id, query, n):
    return [{"section": "Root cause", "content": f"{post_mortem_id} cause: " + "c" * 250, "similarity": 0.7}][:n]


tools.search_post_mortems = fake_search_post_mortems
tools.search_in_post_mortem = fake_search_in_post_mortem


def find(*queries):
    return {"name": "find_similar_incidents", "args": {"queries": list(queries)}}


def deepen(*ids):
    return {"name": "search_inside_incidents",
            "args": {"searches": [{"post_mortem_id": i, "query": "trigger detail", "why": "same component"} for i in ids]}}


class FakeLLM:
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


def run(token, answers, mode="conditional_procedural", request="", previous=None, description="Storage incident: reads fail."):
    FAKE.script(token, answers)
    kwargs = {} if mode is None else {"prompt_mode": mode}
    state = agent.run_agent(f"[{token}] {description}", ["reads fail"], request=request, previous=previous, **kwargs)
    return state, [history[0].content for history in FAKE.sent[token]]


def logged(state, field):
    return [call.get(field) for call in state["llm_calls"]]


print("\nD in the flow: the skills follow the state, with the procedural text")
state, systems = run("d-first", [find("a"), deepen("DAN-012")])
checker.check("1st call: procedural incident-search only; 2nd: + procedural incident-selection",
              systems == [procedural_prompt(SEARCH), procedural_prompt(SEARCH, SELECTION)])
checker.check("logged per call: mode, skills, hash and size of the prompt really sent",
              logged(state, "prompt_mode") == ["conditional_procedural"] * 2
              and logged(state, "skills") == [[SEARCH], [SEARCH, SELECTION]]
              and logged(state, "system_prompt_sha256") == [sha(s) for s in systems]
              and logged(state, "system_prompt_chars") == [len(s) for s in systems])
checker.check("the Phase 0A metrics are still logged", all(k in state["llm_calls"][0] for k in
              ("seconds", "model_seconds", "usage", "finish_reason", "messages_chars", "tool_calls", "invalid", "fields_filled")))
state, systems = run("d-empty", [find("nothing a"), find("b"), deepen("DAN-011")], description="NOTHING matches here")
checker.check("an empty search is not a candidate; selection comes in after a search with incidents",
              logged(state, "skills") == [[SEARCH], [SEARCH], [SEARCH, SELECTION]] and systems[2] == procedural_prompt(SEARCH, SELECTION))

print("\nD in a refinement")
first_state, _ = run("d-round1", [find("a"), deepen("DAN-012", "DAN-003")])
state, systems = run("d-ref-cands", [deepen("DAN-021")], request="REQ metadata", previous=first_state)
checker.check("with new candidates: the three procedural skills", systems == [procedural_prompt(SEARCH, SELECTION, REFINEMENT)])
state, systems = run("d-ref-none", [find("b"), deepen("DAN-011")], request="nothing req", previous=first_state,
                     description="NOTHING matches here")
checker.check("without new candidates: search + refinement, then selection after a search with incidents",
              systems == [procedural_prompt(SEARCH, REFINEMENT), procedural_prompt(SEARCH, SELECTION, REFINEMENT)])
state, _ = run("d-ref-empty", [find("b"), deepen("DAN-011")], request="REQ x", previous={"findings": [], "seen_ids": []})
checker.check("a refinement whose earlier round found nothing is still a refinement",
              logged(state, "skills")[0] == [SEARCH, REFINEMENT])

print("\nD and C send the same messages; only the system prompt differs")
c_state, c_systems = run("cmp-c", [find("a"), find("b"), deepen("DAN-012")], mode="conditional")
d_state, d_systems = run("cmp-d", [find("a"), find("b"), deepen("DAN-012")])
checker.check("same skills per call", logged(c_state, "skills") == logged(d_state, "skills"))
checker.check("same non-system messages (the reminder included)",
              [[m.content.replace("cmp-c", "x") for m in h[1:]] for h in FAKE.sent["cmp-c"]]
              == [[m.content.replace("cmp-d", "x") for m in h[1:]] for h in FAKE.sent["cmp-d"]])
checker.check("different system prompts", all(c != d for c, d in zip(c_systems, d_systems)))

print("\nDefault behavior and the scripts")
state, systems = run("d-default", [find("a"), deepen("DAN-012")], mode=None)
checker.check("without prompt_mode: modular_all (production), the same text as legacy, with the three skills",
              systems == [prompts.SYSTEM_PROMPT] * 2 and logged(state, "skills") == [list(prompts.SKILL_ORDER)] * 2)
from agents.orchestration.experiments import run_research_scenarios as scenarios  # noqa: E402

job = {"case": "DAN-012", "round": 1, "symptoms": ["reads fail"], "trigger": None, "input": "concat",
       "text": "[scen-d] Storage incident: reads fail."}
FAKE.script("scen-d", [find("a"), deepen("DAN-012")])
row = scenarios.run_one(job, "conditional_procedural")
checker.check("run_research_scenarios.run_one accepts D and records it",
              row["prompt_mode"] == "conditional_procedural"
              and [d["skills"] for d in row["llm_call_details"]] == [[SEARCH], [SEARCH, SELECTION]])

print("\nRuns with the 4 modes in parallel do not mix")
modes = ["legacy", "modular_all", "conditional", "conditional_procedural"] * 3
plan = [(f"par-{k}-{mode}", mode) for k, mode in enumerate(modes)]
with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(lambda job: (job, run(job[0], [find("a"), deepen("DAN-012")], mode=job[1])), plan))
expected = {"legacy": [prompts.SYSTEM_PROMPT] * 2, "modular_all": [prompts.SYSTEM_PROMPT] * 2,
            "conditional": [prompts.system_prompt("conditional", "first_round", c)[0] for c in (False, True)],
            "conditional_procedural": [procedural_prompt(SEARCH), procedural_prompt(SEARCH, SELECTION)]}
checker.check("12 runs in 4 threads: each one sent the prompts of its own mode",
              all(systems == expected[mode] and logged(state, "prompt_mode") == [mode] * 2
                  for (_, mode), (state, systems) in results))

checker.finish()
