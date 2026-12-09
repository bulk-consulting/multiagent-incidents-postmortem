"""Test: the Research agent's skills (agents/research/skills) and the system prompt built from them.

The prompt (BASE_HEAD + the three skills, in order + BASE_TAIL) must be identical, byte for byte, to the baseline of 2026-12-01
(the hash below). With a fake model and a fake corpus, the agent sends that prompt in the first round and in a refinement, and it
builds the prompt once each time its node runs: the retry of the node by the graph reads the three skills again, the second try
inside the node (empty or malformed answer) reuses the prompt. No cache, no LLM, no network, no database.

Run from the repository root:
    python -m agents.research.tests.test_skills
"""
import hashlib
import inspect
import tempfile
from pathlib import Path

from langchain_core.messages import AIMessage, SystemMessage

from agents.research import agent, prompts, tools
from agents.shared import skill_loader
from agents.shared.skill_loader import SkillError, load_skills
from agents.triage.tests.checks import Checker
from rag import limite_llm

checker = Checker()
limite_llm.LLM_RPM = 10_000  # the fake model answers at once: no waiting for the calls-per-minute limit

# The prompt of 2026-12-01 (the baseline of phase 0A). If the instructions are changed on purpose, update this hash and the
# skills/base blocks together; this check exists so that it never changes by accident.
PROMPT_SHA256 = "2f098a6b7400e86af5cff44a2ff0daf9339636e66a7cd5fb1520b2b2fe2e0b87"
PROMPT_CHARS = 1968

print("The skills in agents/research/skills")
skills = load_skills(prompts.SKILLS_DIR)
checker.check("the three skills load and validate", list(skills) == sorted(prompts.SKILL_ORDER))
checker.check("each one says it belongs to the research agent", all(s.metadata.get("agent") == "research" for s in skills.values()))
checker.check("incident-search: step 1 (the queries)", skills["incident-search"].body.startswith("1. Write queries")
              and "2." not in skills["incident-search"].body)
checker.check("incident-selection: steps 2 to 4 (compare, deepen, or search again)",
              skills["incident-selection"].body.startswith("2. Read the summaries")
              and "4. If none looks similar" in skills["incident-selection"].body)
checker.check("research-refinement: step 5 (the REQUEST)", skills["research-refinement"].body == "5. If there is a REQUEST, follow it.\n")

print("\nThe system prompt is unchanged")
text = prompts.system_prompt()
checker.check(f"system_prompt(): {PROMPT_CHARS} characters and the hash of the baseline (no other copy of the text exists)",
              len(text) == PROMPT_CHARS and hashlib.sha256(text.encode("utf-8")).hexdigest() == PROMPT_SHA256)
checker.check("the blocks cover the whole prompt, in order: head | step 1 | steps 2-4 | step 5 | tail",
              text == prompts.BASE_HEAD + "".join(skills[n].body for n in prompts.SKILL_ORDER) + prompts.BASE_TAIL
              and prompts.BASE_HEAD.endswith("How to work:\n") and prompts.BASE_TAIL.startswith("\nRules:\n"))
checker.check("another order of the skills gives another prompt (the order matters)",
              prompts.BASE_HEAD + "".join(skills[n].body for n in reversed(prompts.SKILL_ORDER)) + prompts.BASE_TAIL != text)
checker.check("one way to build the prompt: no legacy prompt, no prompt modes, no selection of skills, no stages, no procedural folder",
              not any(hasattr(prompts, name) for name in ("SYSTEM_PROMPT", "PROMPT_MODES", "DEFAULT_PROMPT_MODE", "STAGES", "select_skills",
                                                          "modular_system_prompt", "PROCEDURAL_SKILLS_DIR"))
              and inspect.signature(prompts.system_prompt).parameters == {} and not hasattr(agent, "_has_candidates"))
checker.check("the run has no prompt mode and no stage: not in run_agent, not in the state",
              list(inspect.signature(agent.run_agent).parameters) == ["description", "symptoms", "request", "previous"]
              and not {"prompt_mode", "stage"} & set(agent.ResearchState.__annotations__))

# ---------------------------------------------------------------- the agent, with a fake model and a fake corpus

SKILL_READS = []
ORIGINAL_LOAD_SKILL = skill_loader.load_skill


def counting_load_skill(root, name):
    SKILL_READS.append(name)
    return ORIGINAL_LOAD_SKILL(root, name)


def incident(n):
    i = f"DAN-{n:03d}"
    return {"post_mortem_id": i, "company": f"Company {n}", "title": f"Outage {n}", "url": None,
            "summary": f"Summary of incident {n}: a storage cluster failed after a change. " * 3,
            "similarity": 0.9 - n / 100, "best_chunk": {"type": "text", "section": "", "content": ""},
            "passages": [{"section": "What happened", "content": f"{i} similar passage. " + "x" * 250, "similarity": 0.8}]}


CORPUS = [incident(n) for n in range(1, 41)]


def fake_search_post_mortems(query, n_docs, n_passages, exclude=None):
    found = [r for r in CORPUS if r["post_mortem_id"] not in set(exclude or [])]
    return [{**r, "passages": [dict(d) for d in r["passages"]]} for r in found[:n_docs]]


def fake_search_in_post_mortem(post_mortem_id, query, n):
    return [{"section": "Root cause", "content": f"{post_mortem_id} cause: " + "c" * 250, "similarity": 0.7}][:n]


tools.search_post_mortems = fake_search_post_mortems
tools.search_in_post_mortem = fake_search_in_post_mortem


def find(*queries):
    return {"name": "find_similar_incidents", "args": {"queries": list(queries)}}


def deepen(*ids):
    return {"name": "search_inside_incidents",
            "args": {"searches": [{"post_mortem_id": i, "query": "cause fix", "why": f"{i} looks similar"} for i in ids]}}


class FakeLLM:
    """Returns the scripted answers in order: a tool call (dict), an AIMessage, an Exception (raised) or a text. Records every history."""

    def __init__(self, answers):
        self.answers, self.histories = list(answers), []

    def invoke(self, history, **kw):
        self.histories.append(list(history))
        answer = self.answers.pop(0) if self.answers else "Done."
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, AIMessage):
            return answer
        if isinstance(answer, dict):
            return AIMessage("", tool_calls=[{**answer, "id": f"call-{len(self.histories)}", "type": "tool_call"}])
        return AIMessage(answer)


def run(answers, **kwargs):
    """Runs the agent with a script. Returns (state, the fake model, the skills read during the run)."""
    fake = FakeLLM(answers)
    agent.llm_with_tools = lambda: fake
    skill_loader.load_skill = counting_load_skill
    SKILL_READS.clear()
    try:
        state = agent.run_agent("Storage incident: reads fail.", ["reads fail"], **kwargs)
    finally:
        skill_loader.load_skill = ORIGINAL_LOAD_SKILL
    return state, fake, list(SKILL_READS)


def systems(fake):
    """The system prompt of each call the model received (and how many system messages each history had)."""
    return [(history[0].content, sum(isinstance(m, SystemMessage) for m in history)) for history in fake.histories]


THREE = list(prompts.SKILL_ORDER)

print("\nThe agent: the same prompt in every call, in a first round and in a refinement")
state, fake, reads = run([find("storage outage"), deepen("DAN-012", "DAN-003")])
checker.check("first round, 2 calls (search, then deepen): every history starts with the baseline prompt (the only system message)",
              len(fake.histories) == 2 and systems(fake) == [(text, 1)] * 2)
checker.check("the prompt is built once per run of the node: 2 runs of the node, 6 skill reads (the three skills, in order, each time)",
              reads == THREE * 2)
first_state = state
state, fake, reads = run([deepen("DAN-021")], request="REQ metadata", previous=first_state)
checker.check("refinement (new incidents from refinement_search): the same baseline prompt, the three skills",
              systems(fake)[0] == (text, 1) and all(s == (text, 1) for s in systems(fake)) and reads == THREE * len(fake.histories))
state, fake, reads = run(["No new incidents."], request="nothing new", previous={"findings": [], "seen_ids": [x["post_mortem_id"] for x in CORPUS]})
checker.check("refinement without new incidents: still the three skills and the baseline prompt (there is no selection)",
              systems(fake) == [(text, 1)] and reads == THREE)

print("\nFrequency of the assembly: the retry of the node by the graph builds the prompt again, the second try inside the node does not")


def run_graph(answers):
    """Runs the compiled graph (with its RetryPolicy, without waiting) with a script. Returns (the fake model, the skills read)."""
    fake = FakeLLM(answers)
    agent.llm_with_tools = lambda: fake
    skill_loader.load_skill = counting_load_skill
    SKILL_READS.clear()
    try:
        agent.build_graph(first_retry_wait=0.0).invoke({"description": "Storage incident: reads fail.", "symptoms": [], "search_request": ""},
                                                       {"recursion_limit": 20})
    finally:
        skill_loader.load_skill = ORIGINAL_LOAD_SKILL
    return fake, list(SKILL_READS)


fake, reads = run_graph([RuntimeError("provider unavailable"), "Done searching."])
checker.check("a failed call: the graph runs the node again, and each run reads the three skills (2 runs, 6 reads)",
              len(fake.histories) == 2 and reads == THREE * 2)
checker.check("both runs sent the baseline prompt (the second one built it again)", systems(fake) == [(text, 1)] * 2)

fake, reads = run_graph([AIMessage(""), "Done searching."])
checker.check("an empty answer: the second try inside the node reuses the prompt (2 model calls, 1 run of the node, 3 reads)",
              len(fake.histories) == 2 and reads == THREE and fake.histories[0][0] is fake.histories[1][0])
bad_call = AIMessage("", invalid_tool_calls=[{"name": "find_similar_incidents", "args": "{not json", "id": "bad-1", "error": "invalid JSON",
                                             "type": "invalid_tool_call"}])
fake, reads = run_graph([bad_call, "Done searching."])
checker.check("a malformed tool call: the same (2 model calls, 3 reads, the same system message, and the notice only after it)",
              len(fake.histories) == 2 and reads == THREE and fake.histories[0][0] is fake.histories[1][0]
              and "malformed" in fake.histories[1][-1].content)
fake, reads = run_graph([AIMessage(""), RuntimeError("provider unavailable"), AIMessage(""), "Done searching."])
checker.check("an empty answer, then a failed call: the node runs twice, the prompt is built twice (6 reads) and reused inside each run",
              len(fake.histories) == 4 and reads == THREE * 2 and fake.histories[0][0] is fake.histories[1][0]
              and fake.histories[2][0] is fake.histories[3][0] and fake.histories[0][0] is not fake.histories[2][0])

print("\nA skill that cannot be read is an error before any model call (no fallback to a built-in text)")
fake = FakeLLM(["Done."])
agent.llm_with_tools = lambda: fake
saved_dir = prompts.SKILLS_DIR
try:
    with tempfile.TemporaryDirectory() as empty:
        prompts.SKILLS_DIR = Path(empty)
        try:
            agent.run_agent("Storage incident: reads fail.", ["reads fail"])
            error = None
        except SkillError as exc:
            error = exc
finally:
    prompts.SKILLS_DIR = saved_dir
checker.check("run_agent raises SkillError at once (the graph does not retry it) and the model is never called",
              error is not None and fake.histories == [])

checker.finish()
