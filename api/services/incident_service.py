"""What the API does with an incident. The endpoints (api/endpoints) only call this file.

For every message of the chat:
  1. read the conversation saved in the database;
  2. run the graph of the 4 agents (Triage -> Research -> Diagnosis -> Report) from the start,
     with everything the user wrote so far;
  3. save the new message and the answer.

The graph keeps nothing between messages: the conversation saved in the database is the only memory.
"""
from __future__ import annotations

import logging
import time
import uuid
from functools import lru_cache

from agents.orchestration.graph import build_graph
from agents.reporting.related import analyst_language
from agents.reporting.schema import Report
from api.db import storage
from api.schemas.incident import IncidentResponse

log = logging.getLogger(__name__)

# The text before the questions, in the user's language.
QUESTIONS_INTRO = {
    "pt": "Para continuar a investigação, preciso de mais algumas informações:",
    "en": "To continue the investigation, I need some more information:",
}


class IncidentNotFound(Exception):
    """There is no saved incident with the incident_id that was asked for."""

    def __init__(self, incident_id: str):
        super().__init__(f"Incident not found: {incident_id}")


# ---------------------------------------------------------------- investigate one message

def investigate(message: str, incident_id: str | None = None) -> IncidentResponse:
    """The main function: one message of the chat comes in, the answer of the system goes out.

    incident_id is None for the first message of a conversation.
    """
    # 1. Which incident is this, and what did the user write before?
    if incident_id:
        earlier_messages = get_incident(incident_id)["messages"]
    else:
        incident_id = f"INC-{uuid.uuid4().hex[:8]}"  # a new incident
        earlier_messages = []

    # 2. Run the graph.
    messages_of_user = user_messages(earlier_messages, message)
    start = time.perf_counter()
    final_state = run_graph(incident_id, messages_of_user)
    seconds = round(time.perf_counter() - start, 2)

    # 3. The answer: the questions of the agents, or the report.
    #    "__interrupt__" means the graph stopped because it needs information from the user.
    if "__interrupt__" in final_state:
        report = questions_report(incident_id, messages_of_user, final_state["pending_questions"])
    else:
        report = to_report(final_state["report"])

    # 4. Save the message and the answer.
    triage = final_state.get("triage_result")  # empty when the Triage agent failed
    storage.save_exchange(
        incident_id,
        user_message=message,
        answer=report.message,
        report=report.model_dump(mode="json"),
        seconds=seconds,
        affected_service=triage.affected_service if triage else None,
    )

    log.info("%s: done in %.2fs (kind=%s)", incident_id, seconds, report.kind)
    return IncidentResponse(incident_id=incident_id, seconds=seconds, report=report)


def user_messages(earlier_messages: list[dict], new_message: str) -> list[str]:
    """Everything the user wrote in this conversation, in order. The answers of the system are left out.

    Example: earlier = [user: "uploads fail", assistant: "Which service?"], new = "the storage service"
    gives ["uploads fail", "the storage service"].
    """
    messages = []
    for message in earlier_messages:
        if message["role"] == "user":
            messages.append(message["content"])
    messages.append(new_message)
    return messages


@lru_cache(maxsize=1)
def get_graph():
    """Builds the graph once and reuses it in every request."""
    return build_graph()


def run_graph(incident_id: str, messages_of_user: list[str]) -> dict:
    """Runs the graph, writes one log line per agent and returns the final state of the graph."""
    graph_input = {
        "incident_id": incident_id,
        # The agents read one text: all the messages of the user, with a blank line between them.
        "description": "\n\n".join(messages_of_user),
        # Every message after the first one answers a question. The graph uses this count to stop
        # asking after 3 answers (MAX_ANALYST_ROUNDS); without it, it could ask forever.
        "analyst_answers": messages_of_user[1:],
    }
    log.info("%s: start (%d messages from the user)", incident_id, len(messages_of_user))

    final_state = {}
    # The graph sends two kinds of news while it runs:
    #   "updates": what one agent has just written (we log it);
    #   "values":  the whole state so far (the last one is the final state).
    for kind, data in get_graph().stream(graph_input, stream_mode=["updates", "values"]):
        if kind == "values":
            final_state = data
            continue
        for node_name, update in data.items():
            if node_name == "__interrupt__":
                continue
            for line in (update or {}).get("trace", []):
                log.info("%s: [%s] %ss %s", incident_id, line["node"], line["seconds"], line["summary"])
    return final_state


def questions_report(incident_id: str, messages_of_user: list[str], questions: list[str]) -> Report:
    """The questions of the agents, in the same shape as a report, in the language of the user."""
    intro = QUESTIONS_INTRO[analyst_language("\n\n".join(messages_of_user))]
    lines = [intro, ""]
    for question in questions:
        lines.append(f"- {question}")

    return Report(incident_id=incident_id, kind="questions", summary=intro, message="\n".join(lines), gaps=questions)


def to_report(raw_report) -> Report:
    """The Reporting agent gives a Report object; the reports built in code are dicts with the same fields."""
    if isinstance(raw_report, Report):
        return raw_report
    return Report.model_validate(raw_report)


# ---------------------------------------------------------------- the saved incidents

def list_incidents() -> list[dict]:
    """The saved incidents for the list of the frontend, the most recent first."""
    return storage.list_incidents()


def get_incident(incident_id: str) -> dict:
    """One saved incident with its whole conversation."""
    incident = storage.get_incident(incident_id)
    if incident is None:
        raise IncidentNotFound(incident_id)
    return incident


def rename_incident(incident_id: str, title: str) -> None:
    """Changes the title that the list shows."""
    # 1. Try to rename. The database says False when there is no incident with this id.
    was_renamed = storage.rename_incident(incident_id, title)

    # 2. Nothing was renamed: tell the endpoint (it answers 404).
    if not was_renamed:
        raise IncidentNotFound(incident_id)


def delete_incident(incident_id: str) -> None:
    """Removes an incident with its whole conversation."""
    # 1. Try to delete. The database says False when there is no incident with this id.
    was_deleted = storage.delete_incident(incident_id)

    # 2. Nothing was deleted: tell the endpoint (it answers 404).
    if not was_deleted:
        raise IncidentNotFound(incident_id)
