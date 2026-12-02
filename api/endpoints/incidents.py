"""HTTP routes for incidents. Only input/output: the work is done in api/services."""
import logging

from fastapi import APIRouter, HTTPException

from api.schemas.incident import IncidentDetail, IncidentResponse, IncidentSummary, MessageRequest, RenameRequest
from api.services import incident_service

log = logging.getLogger(__name__)
router = APIRouter(prefix="/incidents", tags=["incidents"])


# POST /incidents  (the first message of a conversation)
@router.post("", response_model=IncidentResponse, status_code=201,
             summary="Creates an incident with its first message and investigates it")
def create_incident(request: MessageRequest) -> IncidentResponse:
    return _investigate(request.message)


# POST /incidents/{incident_id}  (the next messages of the same conversation)
@router.post("/{incident_id}", response_model=IncidentResponse,
             summary="Sends a new message to an incident and investigates it again")
def add_message(incident_id: str, request: MessageRequest) -> IncidentResponse:
    return _investigate(request.message, incident_id)


def _investigate(message: str, incident_id: str | None = None) -> IncidentResponse:
    """What the two routes above share: runs the investigation and turns errors into HTTP errors."""
    try:
        return incident_service.investigate(message, incident_id)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # the graph failed: the frontend shows the message
        log.exception("investigation failed")
        raise HTTPException(status_code=500, detail=f"The investigation failed: {exc}") from exc


# GET /incidents
@router.get("", response_model=list[IncidentSummary], summary="Lists the saved incidents, the most recent first")
def list_incidents() -> list[IncidentSummary]:
    return incident_service.list_incidents()


# GET /incidents/{incident_id}
@router.get("/{incident_id}", response_model=IncidentDetail, summary="Returns one incident with the whole conversation")
def get_incident(incident_id: str) -> IncidentDetail:
    try:
        return incident_service.get_incident(incident_id)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# PATCH /incidents/{incident_id}
@router.patch("/{incident_id}", status_code=204, summary="Changes the title of a saved incident")
def rename_incident(incident_id: str, request: RenameRequest) -> None:
    try:
        incident_service.rename_incident(incident_id, request.title)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# DELETE /incidents/{incident_id}
@router.delete("/{incident_id}", status_code=204, summary="Deletes a saved incident")
def delete_incident(incident_id: str) -> None:
    try:
        incident_service.delete_incident(incident_id)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
