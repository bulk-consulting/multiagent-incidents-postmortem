"""Demo alert system: a separate small app that plays the monitoring tool and sends alerts to the Incident Copilot.

    browser (port 8100) ──► this app ──► POST /api/v1/incidents/alert (port 8000)

It is a simulation: it is not connected to PagerDuty. Run from the repository root, with the Incident Copilot API on:

    python -m uvicorn alert_system.app:app --port 8100

The Copilot answers the alert right away and investigates later, so this app asks for the status until it ends.
"""
import os
import time
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse

from alert_system.alerts import ALERTS

# Where the Incident Copilot API is.
COPILOT_URL = os.environ.get("COPILOT_URL", "http://127.0.0.1:8000")
PAGE = Path(__file__).parent / "index.html"

app = FastAPI(title="Demo alert system")

# What happened to each alert that was sent: {alert_id: {"state": ..., ...}}. In memory: restarting clears it.
sent = {}


@app.get("/")
def page() -> FileResponse:
    return FileResponse(PAGE)


@app.get("/alerts")
def list_alerts() -> list[dict]:
    """The example alerts, each one with what happened to it (state "new" if it was not sent)."""
    answer = []
    for alert_id, alert in ALERTS.items():
        answer.append({"id": alert_id, **alert, **sent.get(alert_id, {"state": "new"})})
    return answer


@app.post("/alerts/{alert_id}/send", status_code=202)
def send_alert(alert_id: str, background: BackgroundTasks) -> dict:
    if alert_id not in ALERTS:
        raise HTTPException(404, "Unknown alert")
    if sent.get(alert_id, {}).get("state") == "investigating":
        raise HTTPException(409, "This alert is already being investigated")

    sent[alert_id] = {"state": "investigating"}
    background.add_task(deliver, alert_id)
    return sent[alert_id]


def deliver(alert_id: str) -> None:
    """Sends the alert to the Incident Copilot and keeps what it answered."""
    body = {**ALERTS[alert_id], "started_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    try:
        response = httpx.post(f"{COPILOT_URL}/api/v1/incidents/alert", json=body, timeout=30)
        response.raise_for_status()
        incident_id = response.json()["incident_id"]
        sent[alert_id] = {"state": "investigating", "incident_id": incident_id}
        sent[alert_id] = wait_for_answer(incident_id)
    except httpx.HTTPError:
        sent[alert_id] = {"state": "failed"}


def wait_for_answer(incident_id: str) -> dict:
    """Asks the Copilot every few seconds until the investigation ends (at most 15 minutes)."""
    for _ in range(300):
        time.sleep(3)
        response = httpx.get(f"{COPILOT_URL}/api/v1/incidents/{incident_id}", timeout=30)
        response.raise_for_status()
        incident = response.json()
        if incident["status"] == "failed":
            break
        if incident["status"] != "investigating":
            return {"state": "done", "incident_id": incident_id, "kind": incident["status"],
                    "seconds": incident["messages"][-1]["seconds"]}
    return {"state": "failed"}
