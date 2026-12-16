"""HTTP routes for incidents. Only input/output: the work is done in api/services."""
from fastapi import APIRouter, BackgroundTasks, HTTPException

from api.schemas.incident import (AlertAccepted, AlertRequest, IncidentDetail, IncidentResponse, IncidentSummary, MessageRequest,
                                  RenameRequest)
from api.services import incident_service
from api.services.alert_text import alert_to_message

router = APIRouter(prefix="/incidents", tags=["incidents"])


# POST /incidents  (the first message of a conversation)
@router.post("", response_model=IncidentResponse, status_code=201,
             summary="Creates an incident with its first message and investigates it")
def create_incident(request: MessageRequest) -> IncidentResponse:
    result = incident_service.investigate_new_incident(request.message)
    return result

# POST /incidents/alert  (a structured alert instead of free text). It must stay above /{incident_id}.
@router.post("/alert", response_model=AlertAccepted, status_code=202,
             summary="Receives a structured alert and investigates it in the background")
def create_incident_from_alert(alert: AlertRequest, background: BackgroundTasks) -> AlertAccepted:
    accepted = incident_service.receive_alert(alert)
    if not accepted.grouped:
        background.add_task(incident_service.investigate_alert, accepted.incident_id, alert_to_message(alert))
    return accepted


# POST /incidents/{incident_id}  (the next messages of the same conversation)
@router.post("/{incident_id}", response_model=IncidentResponse,
             summary="Sends a new message to an incident and investigates it again")
def add_message(incident_id: str, request: MessageRequest) -> IncidentResponse:
    if incident_service.get_incident(incident_id)["status"] == "investigating":
        raise HTTPException(409, "This incident is still being investigated")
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
