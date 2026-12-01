"""Application logic: turns the analyst's conversation into the graph input, runs the graph, returns the report.

The API endpoints (api/endpoints) only call this file. The graph is the main graph of the 4 agents
(agents/orchestration/graph.py: Triage -> Research -> Diagnosis -> Report).

Every message of the chat is a new, independent run of the graph:
  - the graph receives everything the analyst wrote in the conversation (build_description);
  - when the graph needs more information it pauses (interrupt) with questions. For now we do not resume
    that pause: we send the questions to the chat, and the analyst's answer starts a new run.

The conversation of each incident is saved in a JSON file (api/storage.py). The incident_id is the same for the
whole conversation, so the frontend can list the incidents and open them again.
"""
from __future__ import annotations

import logging
import time
import uuid
from functools import lru_cache

from langgraph.checkpoint.memory import InMemorySaver

from agents.orchestration.graph import build_graph
from agents.orchestration.state import make_serializer
from agents.reporting.related import analyst_language
from agents.reporting.schema import Report
from api import storage
from api.schemas.incident import IncidentRequest, IncidentResponse

log = logging.getLogger(__name__)

# The text before the questions, in the analyst's language.
QUESTIONS_INTRO = {
    "pt": "Para continuar a investigação, preciso de mais algumas informações:",
    "en": "To continue the investigation, I need some more information:",
}


class IncidentNotFound(Exception):
    """There is no saved incident with the incident_id that was asked for."""


def investigate(request: IncidentRequest) -> IncidentResponse:
    """The main function: prepares the graph input, runs the graph, saves the conversation and returns the answer."""
    # 1. Which incident is this, and what was said before in this conversation?
    if request.incident_id:
        # A next message: the conversation is already saved.
        incident = storage.get_incident(request.incident_id)
        if incident is None:
            raise IncidentNotFound(f"Não existe o incidente {request.incident_id}")
        incident_id = request.incident_id
        history = incident["messages"]
    else:
        # The first message: a new incident. (A frontend can also send the earlier messages in "history".)
        incident_id = f"INC-{uuid.uuid4().hex[:8]}"
        history = [{"role": message.role, "content": message.content} for message in request.history]

    # 2. Run the graph with everything the analyst wrote.
    description = build_description(history, request.message)
    answers = previous_answers(history, request.message)
    log.info("%s: start (%d chars, %d answers from the analyst)", incident_id, len(description), len(answers))

    start = time.perf_counter()
    final_state, questions = run_graph(incident_id, description, answers)
    seconds = round(time.perf_counter() - start, 2)

    if questions:
        report = questions_report(incident_id, description, questions)
    else:
        report = to_report(final_state["report"])

    # 3. Save the conversation: what was said before, the new message and the answer of the system.
    messages = history + [
        {"role": "user", "content": request.message},
        {"role": "assistant", "content": report.message, "report": report.model_dump(mode="json"), "seconds": seconds},
    ]
    storage.save_incident(incident_id, messages)

    log.info("%s: done in %.2fs (kind=%s)", incident_id, seconds, report.kind)
    return IncidentResponse(incident_id=incident_id, seconds=seconds, report=report)


def list_incidents() -> list[dict]:
    """The saved incidents for the list of the frontend, the most recent first."""
    summaries = []
    for incident in storage.list_incidents():

        # The kind of the last answer of the system (diagnosis, questions...). It is None if there is no answer yet.
        kind = None
        for message in incident["messages"]:
            if message.get("report"):
                kind = message["report"]["kind"]

        summaries.append({
            "incident_id": incident["incident_id"],
            "title": incident["title"],
            "updated_at": incident["updated_at"],
            "kind": kind,
        })
    return summaries


def get_incident(incident_id: str) -> dict:
    """One saved incident with its whole conversation."""
    incident = storage.get_incident(incident_id)
    if incident is None:
        raise IncidentNotFound(f"Não existe o incidente {incident_id}")
    return incident


def delete_incident(incident_id: str) -> None:
    """Removes a saved incident with its whole conversation."""
    if not storage.delete_incident(incident_id):
        raise IncidentNotFound(f"Não existe o incidente {incident_id}")


def analyst_messages(history: list[dict], message: str) -> list[str]:
    """Everything the analyst wrote in this conversation, in order: the earlier messages and the new one.

    history is the list of earlier messages, each one {"role": "user" or "assistant", "content": ...}.
    The system's answers (role "assistant") are skipped: the agents only need what the analyst said.

    Example: history = [analyst: "uploads fail", system: "Which service?"], message = "the storage service"
    gives ["uploads fail", "the storage service"].
    """
    messages = []

    # 1. The messages the analyst wrote before.
    for old_message in history:
        if old_message["role"] == "user":
            messages.append(old_message["content"])

    # 2. The new message.
    messages.append(message)
    return messages


def build_description(history: list[dict], message: str) -> str:
    """Puts together, in one text, everything the analyst wrote in this conversation.

    Example: if the analyst first wrote "uploads are failing" and now writes "it is a 401 error",
    the graph receives both messages, so it understands the whole incident.
    """
    # One text, with a blank line between messages.
    return "\n\n".join(analyst_messages(history, message))


def previous_answers(history: list[dict], message: str) -> list[str]:
    """The answers the analyst already gave to the system's questions in this conversation.

    The graph asks the analyst at most MAX_ANALYST_ROUNDS times (3); after that it writes the report with what
    it has. The graph counts the answers in the state key "analyst_answers", but every message of our chat is a
    new run, so the graph would always count 0 and could ask forever. Here we give it the count from the chat.

    Example: "uploads fail" (first message), then "the storage service" (answer 1), then "no deploy" (answer 2).
    """
    # The first message describes the problem; every message after it answers a question.
    return analyst_messages(history, message)[1:]


@lru_cache(maxsize=1)
def get_graph():
    """Builds the graph once and reuses it in every request.

    The checkpointer keeps the state of each run in memory (no database). The graph needs one,
    because the pause for questions (interrupt) only works with a checkpointer.
    """
    checkpointer = InMemorySaver(serde=make_serializer())
    return build_graph(checkpointer=checkpointer)


def run_graph(incident_id: str, description: str, answers: list[str]) -> tuple[dict, list[str]]:
    """Runs the graph step by step and writes one log line per agent.

    Returns (final state, questions). The questions list is empty unless the graph paused to ask the analyst.
    """
    graph = get_graph()

    # Every message is a new, independent run, so every run gets its own thread_id. If we used only the incident_id,
    # the graph would load the state saved by the previous message (old findings, old rounds) and mix it with this run.
    config = {"configurable": {"thread_id": f"{incident_id}-{uuid.uuid4().hex[:6]}"}}
    graph_input = {"incident_id": incident_id, "description": description, "analyst_answers": answers}
    questions = []

    # stream(): the graph gives us what each node wrote, as soon as the node finishes.
    for step in graph.stream(graph_input, config, stream_mode="updates"):
        for node_name, update in step.items():

            # The graph paused to ask the analyst (ask_analyst node).
            if node_name == "__interrupt__":
                pause = update[0].value
                questions = list(pause.get("questions", []))
                log.info("%s: [pause] %d question(s) for the analyst", incident_id, len(questions))
                continue

            # Every node writes one line in "trace": how long it took and a summary of its result.
            for line in (update or {}).get("trace", []):
                log.info("%s: [%s] %ss %s", incident_id, line["node"], line["seconds"], line["summary"])

    final_state = graph.get_state(config).values
    return final_state, questions


def questions_report(incident_id: str, description: str, questions: list[str]) -> Report:
    """The answer when the graph paused because information is missing: the questions, in the same shape."""
    intro = QUESTIONS_INTRO[analyst_language(description)]
    lines = [intro, ""]
    for question in questions:
        lines.append(f"- {question}")

    return Report(
        incident_id=incident_id,
        kind="questions",
        summary=intro,
        message="\n".join(lines),
        gaps=questions,
    )


def to_report(raw_report) -> Report:
    """The report of the graph as a Report.

    The Reporting agent returns a Report object. The reports built in code (an agent failed, or the problem
    is already under investigation) are dicts with the same fields. Here all of them become a Report.
    """
    if isinstance(raw_report, Report):
        return raw_report
    return Report.model_validate(raw_report)
