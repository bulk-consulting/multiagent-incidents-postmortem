"""The 2 rules the code checks in the final answer of the Triage agent.

The model writes the answer, but the code does not trust it blindly. If a rule is broken, the function
raises ValueError with a message for the model, and the agent asks the model to fix the answer.

  Rule 1 (check_tool_was_used): if there is enough information, the model must have looked at the open
          investigations before answering. Without this rule the model sometimes answers directly and
          misses that the problem is already being investigated.

  Rule 2 (check_related_incident): if the model says "this is already being investigated by INC-123",
          INC-123 must be an open investigation that the tool really returned. This stops the model from
          inventing an id.
"""
import json

from agents.triage.schema import TriageResult


def check_tool_was_used(result: TriageResult, messages: list) -> None:
    """Rule 1. Raises ValueError if the answer says "enough information" but the tool was never called."""
    tool_was_used = False
    for message in messages:
        if message["role"] == "tool":
            tool_was_used = True

    if result.enough_information and not tool_was_used:
        raise ValueError(
            "enough_information is true, so you must first call list_investigations "
            "to check whether the problem is already being investigated."
        )


def check_related_incident(result: TriageResult, messages: list) -> None:
    """Rule 2. Raises ValueError if the related incident is not an open investigation returned by the tool."""
    # Most answers have no related incident: nothing to check.
    if result.related_incident is None:
        return

    allowed_ids = open_investigation_ids(messages)
    if result.related_incident.incident_id not in allowed_ids:
        raise ValueError(
            f"related_incident must be one of the open investigations returned by "
            f"the tool: {allowed_ids}. If none of them is the same problem, use null."
        )


def open_investigation_ids(messages: list) -> list:  # list of ids, like ["INC-042"]
    """The ids of the OPEN investigations that the tool returned during this run.

    The tool results are saved in the messages history as text (JSON). Example of one tool message:
        {"role": "tool", "content": '{"investigations": [{"incident_id": "INC-042", "status": "open", ...}]}'}
    From it, this function returns ["INC-042"].
    """
    ids = []
    for message in messages:
        # 1. We only look at the tool results.
        if message["role"] != "tool":
            continue

        # 2. The text becomes a dict again. An error result ({"error": ...}) has no "investigations".
        tool_result = json.loads(message["content"])
        investigations = tool_result.get("investigations", [])

        # 3. We keep the ids of the investigations that are still open.
        for investigation in investigations:
            # (the tool can be called more than once, so the same id can come again: we keep it only once)
            if investigation["status"] == "open" and investigation["incident_id"] not in ids:
                ids.append(investigation["incident_id"])
    return ids
