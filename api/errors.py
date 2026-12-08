"""The errors of the API and the HTTP answer of each one.

The service raises them and nobody has to catch them: FastAPI calls the matching function below, so the
endpoints need no "try".
"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class IncidentNotFound(Exception):
    """There is no saved incident with the incident_id that was asked for. Answered with 404."""

    def __init__(self, incident_id: str):
        super().__init__(f"Incident not found: {incident_id}")


class InvestigationFailed(Exception):
    """The graph of the agents stopped with an error. Answered with 500.

    The message is generic on purpose: the cause (an exception of a model client, a database or a library) can echo a
    credential, so it never goes to the client. It stays in the server log, with the secrets masked (incident_service).
    """

    def __init__(self, incident_id: str):
        super().__init__(f"The investigation failed (incident {incident_id}). The details are in the server log.")


def register_error_handlers(app: FastAPI) -> None:
    """Tells FastAPI which function answers each error."""
    app.add_exception_handler(IncidentNotFound, answer_not_found)
    app.add_exception_handler(InvestigationFailed, answer_investigation_failed)


# The frontend shows the text of "detail" to the user.
def answer_not_found(request: Request, error: IncidentNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(error)})


def answer_investigation_failed(request: Request, error: InvestigationFailed) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": str(error)})
