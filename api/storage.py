"""Where the incidents are saved: one JSON file (data/incidents.json).

This is the only file that knows how the incidents are saved. The rest of the API only calls
get_incident, list_incidents, save_incident and delete_incident. When the project gets a real database, only this file changes.

The file is one JSON object. Each key is an incident_id and each value is one incident:

    {
      "INC-1a2b3c4d": {
        "incident_id": "INC-1a2b3c4d",
        "title": "Our database lost about six hours of data...",
        "created_at": "2026-12-01T14:30:00+00:00",
        "updated_at": "2026-12-01T14:35:10+00:00",
        "messages": [
          {"role": "user", "content": "..."},
          {"role": "assistant", "content": "...", "report": {...}, "seconds": 73.5}
        ]
      }
    }
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

# The repository root is one folder above api/. The tests change this path to use a temporary file.
INCIDENTS_FILE = Path(__file__).resolve().parents[1] / "data" / "incidents.json"

TITLE_LENGTH = 70

# FastAPI runs each request in its own thread. The lock makes sure two requests never write the file at the same time.
_lock = threading.Lock()


def get_incident(incident_id: str) -> dict | None:
    """One incident with all its messages, or None if there is no incident with this id."""
    with _lock:
        return _read_all().get(incident_id)


def list_incidents() -> list[dict]:
    """All incidents, the most recently updated first."""
    with _lock:
        incidents = list(_read_all().values())
    incidents.sort(key=lambda incident: incident["updated_at"], reverse=True)
    return incidents


def save_incident(incident_id: str, messages: list[dict]) -> None:
    """Saves the whole conversation of an incident. Creates the incident if it does not exist yet."""
    now = datetime.now(timezone.utc).isoformat()

    with _lock:
        incidents = _read_all()

        # An incident that already exists keeps its creation date.
        old = incidents.get(incident_id)
        created_at = old["created_at"] if old else now

        incidents[incident_id] = {
            "incident_id": incident_id,
            "title": _title_from(messages),
            "created_at": created_at,
            "updated_at": now,
            "messages": messages,
        }
        _write_all(incidents)


def delete_incident(incident_id: str) -> bool:
    """Removes an incident. Returns False if there was no incident with this id."""
    with _lock:
        incidents = _read_all()
        if incident_id not in incidents:
            return False
        del incidents[incident_id]
        _write_all(incidents)
        return True


def _title_from(messages: list[dict]) -> str:
    """The title of the incident is the start of the first message of the user."""
    for message in messages:
        if message["role"] == "user":
            text = " ".join(message["content"].split())  # one line, single spaces
            if len(text) > TITLE_LENGTH:
                return text[:TITLE_LENGTH].rstrip() + "..."
            return text
    return "(sem título)"


def _read_all() -> dict:
    """The whole file as a dict. If the file does not exist yet, there are no incidents."""
    if not INCIDENTS_FILE.exists():
        return {}
    return json.loads(INCIDENTS_FILE.read_text(encoding="utf-8"))


def _write_all(incidents: dict) -> None:
    """Writes the whole file. First to a temporary file, so a crash never leaves a half-written file."""
    INCIDENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary_file = INCIDENTS_FILE.with_suffix(".tmp")
    temporary_file.write_text(json.dumps(incidents, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_file.replace(INCIDENTS_FILE)
