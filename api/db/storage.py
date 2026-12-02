"""Where the incidents are saved: the PostgreSQL of the project (DATABASE_URL in .env).

This is the only file of the API with SQL. The tables are in schema.sql, next to this file.
"""
import os

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# The PostgreSQL schema where the tables are. The tests change it, so they never touch the real incidents.
DB_SCHEMA = "public"

TITLE_LENGTH = 70


def connect() -> psycopg.Connection:
    """A new connection. Used with "with": it commits at the end (or undoes everything on error) and closes."""
    return psycopg.connect(os.environ["DATABASE_URL"], options=f"-c search_path={DB_SCHEMA}", row_factory=dict_row)


def save_exchange(incident_id: str, user_message: str, answer: str, report: dict, seconds: float,
                  affected_service: str | None) -> None:
    """Saves one message of the user and the answer of the system. Creates the incident on the first one."""
    with connect() as conn:
        # 1. The incident. If it already exists, the title and the creation date stay as they are.
        #    COALESCE: if this time no service was found, keep the one found before.
        conn.execute(
            """
            INSERT INTO incidents (incident_id, title, status, affected_service)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (incident_id) DO UPDATE SET
                status = EXCLUDED.status,
                affected_service = COALESCE(EXCLUDED.affected_service, incidents.affected_service),
                updated_at = now()
            """,
            (incident_id, _title_from(user_message), report["kind"], affected_service),
        )

        # 2. The two new bubbles of the chat.
        conn.execute(
            "INSERT INTO messages (incident_id, role, content) VALUES (%s, 'user', %s)",
            (incident_id, user_message),
        )
        conn.execute(
            "INSERT INTO messages (incident_id, role, content, report, seconds) VALUES (%s, 'assistant', %s, %s, %s)",
            (incident_id, answer, Jsonb(report), seconds),
        )


def get_incident(incident_id: str) -> dict | None:
    """One incident with all its messages, or None if there is no incident with this id."""
    with connect() as conn:
        incident = conn.execute("SELECT * FROM incidents WHERE incident_id = %s", (incident_id,)).fetchone()
        if incident is None:
            return None
        incident["messages"] = conn.execute(
            "SELECT role, content, report, seconds FROM messages WHERE incident_id = %s ORDER BY message_id",
            (incident_id,),
        ).fetchall()
    return _with_text_dates(incident)


def list_incidents() -> list[dict]:
    """All incidents (without their messages), the most recently updated first."""
    with connect() as conn:
        incidents = conn.execute("SELECT * FROM incidents ORDER BY updated_at DESC").fetchall()
    return [_with_text_dates(incident) for incident in incidents]


def rename_incident(incident_id: str, title: str) -> bool:
    """Changes the title. Returns False if there is no incident with this id.

    "updated_at" does not change, so renaming does not move the incident in the list.
    """
    with connect() as conn:
        cursor = conn.execute("UPDATE incidents SET title = %s WHERE incident_id = %s", (title, incident_id))
        return cursor.rowcount == 1


def delete_incident(incident_id: str) -> bool:
    """Removes an incident, the database also removes its messages. Returns False if it does not exist."""
    with connect() as conn:
        cursor = conn.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
        return cursor.rowcount == 1


def _title_from(message: str) -> str:
    """The title of a new incident is the start of its first message."""
    text = " ".join(message.split())  # one line, single spaces
    if len(text) > TITLE_LENGTH:
        return text[:TITLE_LENGTH].rstrip() + "..."
    return text


def _with_text_dates(incident: dict) -> dict:
    """The dates as text (2026-12-02T14:30:00+00:00), which is what the API answers."""
    incident["created_at"] = incident["created_at"].isoformat()
    incident["updated_at"] = incident["updated_at"].isoformat()
    return incident
