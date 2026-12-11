"""HTTP routes for incidents. Only input/output: the work is done in api/services."""
from fastapi import APIRouter

from api.schemas.incident import IncidentDetail, IncidentResponse, IncidentSummary, MessageRequest, RenameRequest
from api.services import incident_service

router = APIRouter(prefix="/incidents", tags=["incidents"])


# POST /incidents  (the first message of a conversation)
@router.post("", response_model=IncidentResponse, status_code=201,
             summary="Creates an incident with its first message and investigates it")
def create_incident(request: MessageRequest) -> IncidentResponse:
    result = incident_service.investigate_new_incident(request.message)
    return result

# POST /incidents/{incident_id}  (the next messages of the same conversation)
@router.post("/{incident_id}", response_model=IncidentResponse,
             summary="Sends a new message to an incident and investigates it again")
def add_message(incident_id: str, request: MessageRequest) -> IncidentResponse:
    result = incident_service.investigate_existing_incident(incident_id, request.message)
    return result


# GET /incidents
@router.get("", response_model=list[IncidentSummary], summary="Lists the saved incidents, the most recent first")
def list_incidents() -> list[IncidentSummary]:
    return incident_service.list_incidents()


# GET /incidents/{incident_id}
@router.get("/{incident_id}", response_model=IncidentDetail, summary="Returns one incident with the whole conversation")
def get_incident(incident_id: str) -> IncidentDetail:
    return incident_service.get_incident(incident_id)


# PATCH /incidents/{incident_id}
@router.patch("/{incident_id}", status_code=204, summary="Changes the title of a saved incident")
def rename_incident(incident_id: str, request: RenameRequest) -> None:
    incident_service.rename_incident(incident_id, request.title)


# DELETE /incidents/{incident_id}
@router.delete("/{incident_id}", status_code=204, summary="Deletes a saved incident")
def delete_incident(incident_id: str) -> None:
    incident_service.delete_incident(incident_id)
