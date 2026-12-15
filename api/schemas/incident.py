"""Input and output of the /incidents endpoints, checked with Pydantic (invalid input → 422)."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.reporting.schema import Report


class MessageRequest(BaseModel):
    """One message of the user. Which incident it belongs to is in the address (URL), not here.

    Spaces at the start and the end are removed, so a message of only spaces is empty and is rejected (422).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=5_000, examples=["The database stopped replicating and we lost data."])


class RelatedInvestigation(BaseModel):
    """The saved investigation of the same problem, which the screen opens with a button."""

    incident_id: str
    title: str


class ChatReport(Report):
    """The report of the agents plus what only the screen needs.

    related_incident is filled only when kind is "related_incident" (agents/reporting/related.py writes it).
    It lives here, and not in the Report of the agents, so the agents and their tests do not change.
    """

    related_incident: Optional[RelatedInvestigation] = None


class IncidentResponse(BaseModel):
    """What the API returns: the Reporting agent's answer and some data for the log and the screen."""

    incident_id: str
    seconds: float
    report: ChatReport


class RenameRequest(BaseModel):
    """The new title of an incident. Spaces at the start and the end are removed; it cannot be empty."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=100, examples=["Database replication is lagging"])


class StoredMessage(BaseModel):
    """One message of a saved incident. The messages of the system also keep their report and the time it took."""

    role: Literal["user", "assistant"]
    content: str
    report: Optional[ChatReport] = None
    seconds: Optional[float] = None


class IncidentSummary(BaseModel):
    """One line of the list of incidents."""

    incident_id: str
    title: str
    status: str  # the kind of the last answer: diagnosis, inconclusive, questions or related_incident
    affected_service: Optional[str] = None  # found by the Triage agent, when it could tell
    created_at: str
    updated_at: str


class IncidentDetail(IncidentSummary):
    """A saved incident with its whole conversation."""

    messages: list[StoredMessage]
