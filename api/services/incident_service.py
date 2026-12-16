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
import threading
import time
import traceback
import uuid

from agents.orchestration.graph import build_graph
from agents.reporting.related import analyst_language
from agents.reporting.schema import Report
from agents.shared.redaction import redact
from api.db import storage
from api.services import alert_grouping
from api.services.alert_text import alert_to_message
from api.errors import IncidentNotFound, InvestigationFailed
from api.schemas.incident import AlertAccepted, AlertRequest, ChatReport, IncidentResponse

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


# Two alerts that arrive together must not both find "no group".
alert_lock = threading.Lock()


def receive_alert(alert: AlertRequest) -> AlertAccepted:
    """Opens the incident of an alert, or says which recent one it repeats. The investigation is done later
    (investigate_alert), and only for a new incident (grouped = False)."""
    with alert_lock:
        # 1. A recent alert that this one repeats, if its incident is still there and did not fail.
        incident_id = alert_grouping.find_group(alert)
        if incident_id is not None:
            incident = storage.get_incident(incident_id)
            if incident is not None and incident["status"] != "failed":
                log.info("%s: repeated alert grouped, no new investigation: %r", incident_id, redact(alert.title)[0])
                return AlertAccepted(incident_id=incident_id, status=incident["status"], grouped=True)
            alert_grouping.forget(incident_id)

        # 2. A new incident.
        incident_id = f"INC-{uuid.uuid4().hex[:8]}"
        storage.save_received(incident_id, alert_to_message(alert))
        alert_grouping.remember(alert, incident_id)
        return AlertAccepted(incident_id=incident_id)


def investigate_alert(incident_id: str, message: str) -> None:
    """Investigates an alert in the background and saves the answer. Nobody is waiting, so a failure is saved too."""
    try:
        response, triage_service, agent_log = run_investigation(incident_id, message, earlier_messages=[])
    except InvestigationFailed as error:  # the details are already in the log
        storage.save_answer(incident_id, "failed", str(error), None, None, None, None)
        return
    report = response.report
    storage.save_answer(incident_id, report.kind, report.message, report.model_dump(mode="json"), response.seconds,
                        triage_service, agent_log)


def investigate(incident_id: str, message: str, earlier_messages: list[dict]) -> IncidentResponse:
    """What both cases of the chat share: one message comes in, is investigated and saved with its answer."""
    response, affected_service, agent_log = run_investigation(incident_id, message, earlier_messages)
    storage.save_exchange(
        incident_id,
        user_message=message,
        answer=response.report.message,
        report=response.report.model_dump(mode="json"),
        seconds=response.seconds,
        affected_service=affected_service,
        agent_log=agent_log,
    )
    return response


def run_investigation(incident_id: str, message: str,
                      earlier_messages: list[dict]) -> tuple[IncidentResponse, str | None, dict]:
    """Runs the agents for one message. Returns the answer, the affected service and the log. It saves nothing."""
    # 1. Everything the user wrote so far (for this investigation).
    messages_of_user = user_messages(earlier_messages, message)

    # 2. Run the graph
    start = time.perf_counter()
    try:
        # The saved incidents the Triage agent compares with, to see if the problem is already being investigated
        saved_incidents = saved_incidents_to_compare(incident_id, earlier_messages)

        # Run the graph
        final_state = run_graph(incident_id, messages_of_user, saved_incidents)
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

    # 4. What is saved besides the message and the answer.
    triage = final_state.get("triage_result")
    #    What each agent did and what failed, so the developers can see later where an investigation went wrong.
    #    The agents already mask the secrets in these two lists.
    agent_log = {"steps": final_state.get("trace", []), "errors": final_state.get("errors", [])}

    # Terminal Logs: total time and kind of answer.
    log.info("%s: done in %.2fs (kind=%s)", incident_id, seconds, report.kind)
    response = IncidentResponse(incident_id=incident_id, seconds=seconds, report=report)
    return response, triage.affected_service if triage else None, agent_log


def user_messages(earlier_messages: list[dict], new_message: str) -> list[str]:
    """Everything the user wrote in this investigation, in order. The answers of the system are left out.

    Example: earlier = [user: "uploads fail", assistant: "Which service?"], new = "the storage service"
    gives ["uploads fail", "the storage service"].

    After an "already under investigation" answer, the list starts again: what the user wrote before it was
    the report of the problem that already has an investigation, and what comes after is a new investigation.
    Example: earlier = [user: "login returns 500", assistant: "already under investigation", user: "no, it is the
    payments API"] gives ["no, it is the payments API", <the new message>].
    """
    messages = []
    for message in earlier_messages:
        if is_related_notice(message):
            messages = []
        elif message["role"] == "user":
            messages.append(message["content"])
    messages.append(new_message)
    return messages


def is_related_notice(message: dict) -> bool:
    """True if this message is the answer "this problem is already under investigation"."""
    if message["role"] != "assistant":
        return False
    report = message.get("report") or {}
    return report.get("kind") == "related_incident"


def saved_incidents_to_compare(incident_id: str, earlier_messages: list[dict]) -> list[dict]:
    """The saved incidents that the Triage agent compares with the problem of the user.

    If this conversation already got the "already under investigation" answer, the user decided that this is a new
    investigation: we compare with nothing, so the notice does not come again.
    """
    for message in earlier_messages:
        if is_related_notice(message):
            return []
    return storage.list_saved_incidents(except_id=incident_id)


def run_graph(incident_id: str, messages_of_user: list[str], saved_incidents: list[dict] | None = None) -> dict:
    """Runs the 4 agents and returns the final state of the graph (everything they wrote)."""
    # 1. What the agents receive. "description" is all the messages of the user in one text.
    #    "analyst_answers" are the messages after the first one: with 3, the agents stop asking.
    #    "saved_incidents" are what the Triage agent compares with to see if the problem is already being investigated
    #    (None: the 4 example investigations of the Triage agent).
    graph_input = {
        "incident_id": incident_id,
        "description": "\n\n".join(messages_of_user),
        "analyst_answers": messages_of_user[1:],
        "saved_incidents": saved_incidents,
    }

    # 2. Run the graph from start to end.
    graph = build_graph()
    final_state = graph.invoke(graph_input)

    # Terminal Logs: one line for each agent that ran.
    for step in final_state.get("trace", []):
        log.info("%s: [%s] %ss %s", incident_id, step["node"], step["seconds"], step["summary"])

    return final_state


def build_questions_for_user(incident_id: str, messages_of_user: list[str], questions: list[str]) -> ChatReport:
    """The questions of the agents, in the same shape as a report, in the language of the user."""
    intro = QUESTIONS_INTRO[analyst_language("\n\n".join(messages_of_user))]
    lines = [intro, ""]
    for question in questions:
        lines.append(f"- {question}")

    return ChatReport(incident_id=incident_id, kind="questions", summary=intro, message="\n".join(lines), gaps=questions)


def to_report(raw_report) -> ChatReport:
    """The Reporting agent gives a Report object; the reports built in code are dicts with the same fields.
    Both become a ChatReport, which also has `related_incident` (only the answer "already under investigation")."""
    if isinstance(raw_report, Report):
        raw_report = raw_report.model_dump()
    return ChatReport.model_validate(raw_report)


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
