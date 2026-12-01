"""Input and output of the /incidents endpoints, checked with Pydantic (invalid input → 422)."""
from typing import Literal, Optional

from pydantic import BaseModel, Field

from agents.reporting.schema import Report


class ChatMessage(BaseModel):
    """One earlier message of the conversation, as the frontend shows it."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)


class IncidentRequest(BaseModel):
    """What the analyst sends: the new message and which conversation it belongs to.

    First message of a conversation: send only "message". The API creates the incident and returns its incident_id.
    Next messages: send "message" and that "incident_id". The API already has the conversation saved.
    (A frontend that keeps the conversation itself can send "history" instead.)
    """

    message: str = Field(min_length=1, max_length=5_000, examples=["O banco de dados parou de replicar e perdemos dados."])
    incident_id: Optional[str] = Field(default=None, max_length=50, examples=["INC-1a2b3c4d"])
    history: list[ChatMessage] = Field(default_factory=list, max_length=50)


class IncidentResponse(BaseModel):
    """What the API returns: the Reporting agent's answer and some data for the log and the screen."""

    incident_id: str
    seconds: float
    report: Report


class StoredMessage(BaseModel):
    """One message of a saved incident. The messages of the system also keep their report and the time it took."""

    role: Literal["user", "assistant"]
    content: str
    report: Optional[Report] = None
    seconds: Optional[float] = None


class IncidentSummary(BaseModel):
    """One line of the list of incidents."""

    incident_id: str
    title: str
    updated_at: str
    kind: Optional[str] = None  # the kind of the last report: diagnosis, inconclusive, questions...


class IncidentDetail(BaseModel):
    """A saved incident with its whole conversation."""

    incident_id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[StoredMessage]
