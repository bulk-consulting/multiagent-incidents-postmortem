"""HTTP routes for incidents. Only input/output: the work is done in api/services."""
import logging

from fastapi import APIRouter, HTTPException

from api.schemas.incident import IncidentDetail, IncidentRequest, IncidentResponse, IncidentSummary
from api.services import incident_service

log = logging.getLogger(__name__)
router = APIRouter(prefix="/incidents", tags=["incidents"])


# POST /incidents
@router.post("", response_model=IncidentResponse, summary="Investiga um incidente e devolve o relatório")
def create_incident(request: IncidentRequest) -> IncidentResponse:
    try:
        return incident_service.investigate(request)
    except incident_service.IncidentNotFound as exc:  # the incident_id of the request does not exist
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # the graph failed: the frontend shows the message
        log.exception("investigation failed")
        raise HTTPException(status_code=500, detail=f"A investigação falhou: {exc}") from exc


# GET /incidents
@router.get("", response_model=list[IncidentSummary], summary="Lista os incidentes salvos, os mais recentes primeiro")
def list_incidents() -> list[IncidentSummary]:
    return incident_service.list_incidents()


# GET /incidents/{incident_id}
@router.get("/{incident_id}", response_model=IncidentDetail, summary="Devolve um incidente com toda a conversa")
def get_incident(incident_id: str) -> IncidentDetail:
    try:
        return incident_service.get_incident(incident_id)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# DELETE /incidents/{incident_id}
@router.delete("/{incident_id}", status_code=204, summary="Apaga um incidente salvo")
def delete_incident(incident_id: str) -> None:
    try:
        incident_service.delete_incident(incident_id)
    except incident_service.IncidentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
