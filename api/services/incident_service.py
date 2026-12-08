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
import traceback
import uuid

from agents.orchestration.graph import build_graph
from agents.reporting.related import analyst_language
from agents.reporting.schema import Report
from agents.shared.redaction import redact
from api.db import storage
from api.errors import IncidentNotFound, InvestigationFailed
from api.schemas.incident import IncidentResponse

log = logging.getLogger(__name__)

# The text before the questions, in the user's language.
QUESTIONS_INTRO = {
    "pt": "Para continuar a investigação, preciso de mais algumas informações:",
    "en": "To continue the investigation, I need some more information:",
}


# ---------------------------------------------------------------- investigate one message

def investigate_new_incident(message: str) -> IncidentResponse:
    """The first message of a conversation: there is nothing saved yet."""
    incident_id = f"INC-{uuid.uuid4().hex[:8]}"
    earlier_messages = []
    
    result = investigate(incident_id, message, earlier_messages)
    return result


def investigate_existing_incident(incident_id: str, message: str) -> IncidentResponse:
    """A next message of a saved conversation. Raises IncidentNotFound if it does not exist."""
    incident = get_incident(incident_id)
    earlier_messages = incident["messages"]
    return investigate(incident_id, message, earlier_messages)


def investigate(incident_id: str, message: str, earlier_messages: list[dict]) -> IncidentResponse:
    """What both cases share: one message of the chat comes in, the answer of the system goes out."""
    # 1. Everything the user wrote so far.
    messages_of_user = user_messages(earlier_messages, message)

    # 2. Run the graph 
    start = time.perf_counter()
    try:
        # Run the graph
        final_state = run_graph(incident_id, messages_of_user)
    except Exception as error:
        # The log keeps the whole traceback (to find the failure) with the known secrets masked; the client gets a generic
        # message. "from None": the original exception is not chained to the one that FastAPI handles.
        log.error("%s: investigation failed\n%s", incident_id, redact("".join(traceback.format_exception(error)))[0])
        raise InvestigationFailed(incident_id) from None
    seconds = round(time.perf_counter() - start, 2)

    # 3. The answer or question for the User
    #    "__interrupt__" means the graph stopped because it needs information from the user.
    if "__interrupt__" in final_state:
        report = build_questions_for_user(incident_id, messages_of_user, final_state["pending_questions"])
    else:
        report = to_report(final_state["report"])

    # 4. Save the message and the answer in the DataBase
    triage = final_state.get("triage_result")
    storage.save_exchange(
        incident_id,
        user_message=message,
        answer=report.message,
        report=report.model_dump(mode="json"),
        seconds=seconds,
        affected_service=triage.affected_service if triage else None,
    )

    # Terminal Logs: total time and kind of answer.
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


def run_graph(incident_id: str, messages_of_user: list[str]) -> dict:
    """Runs the 4 agents and returns the final state of the graph (everything they wrote)."""
    # 1. What the agents receive. "description" is all the messages of the user in one text.
    #    "analyst_answers" are the messages after the first one: with 3, the agents stop asking.
    graph_input = {
        "incident_id": incident_id,
        "description": "\n\n".join(messages_of_user),
        "analyst_answers": messages_of_user[1:],
    }

    # 2. Run the graph from start to end.
    graph = build_graph()
    final_state = graph.invoke(graph_input)

    # Terminal Logs: one line for each agent that ran.
    for step in final_state.get("trace", []):
        log.info("%s: [%s] %ss %s", incident_id, step["node"], step["seconds"], step["summary"])

    return final_state


def build_questions_for_user(incident_id: str, messages_of_user: list[str], questions: list[str]) -> Report:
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

    # 2. Nothing was renamed: the API answers 404.
    if not was_renamed:
        raise IncidentNotFound(incident_id)


def delete_incident(incident_id: str) -> None:
    """Removes an incident with its whole conversation."""
    # 1. Try to delete. The database says False when there is no incident with this id.
    was_deleted = storage.delete_incident(incident_id)

    # 2. Nothing was deleted: the API answers 404.
    if not was_deleted:
        raise IncidentNotFound(incident_id)
