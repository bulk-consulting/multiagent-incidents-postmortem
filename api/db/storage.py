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

# What the Triage agent sees of the saved incidents: the 20 most recent, with the first 200 characters of what the user wrote.
SAVED_INCIDENTS_LIMIT = 20
SUMMARY_LENGTH = 200


def connect() -> psycopg.Connection:
    """A new connection. Used with "with": it commits at the end (or undoes everything on error) and closes."""
    return psycopg.connect(os.environ["DATABASE_URL"], options=f"-c search_path={DB_SCHEMA}", row_factory=dict_row)


def save_exchange(incident_id: str, user_message: str, answer: str, report: dict, seconds: float,
                  affected_service: str | None, agent_log: dict) -> None:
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
        #    agent_log is for the developers: get_incident does not read it, so it never goes to the chat.
        conn.execute(
            """
            INSERT INTO messages (incident_id, role, content, report, seconds, agent_log)
            VALUES (%s, 'assistant', %s, %s, %s, %s)
            """,
            (incident_id, answer, Jsonb(report), seconds, Jsonb(agent_log)),
        )


def save_received(incident_id: str, user_message: str) -> None:
    """Saves a new incident before it is investigated (an alert): the chat shows it right away, as "investigating"."""
    with connect() as conn:
        conn.execute(
            "INSERT INTO incidents (incident_id, title, status) VALUES (%s, %s, 'investigating')",
            (incident_id, _title_from(user_message)),
        )
        conn.execute(
            "INSERT INTO messages (incident_id, role, content) VALUES (%s, 'user', %s)",
            (incident_id, user_message),
        )


def save_answer(incident_id: str, status: str, answer: str, report: dict | None, seconds: float | None,
                affected_service: str | None, agent_log: dict | None) -> None:
    """Saves the answer of an incident saved with save_received. Does nothing if the user deleted it meanwhile."""
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE incidents SET status = %s, affected_service = %s, updated_at = now() WHERE incident_id = %s",
            (status, affected_service, incident_id),
        )
        if cursor.rowcount == 0:
            return
        conn.execute(
            """
            INSERT INTO messages (incident_id, role, content, report, seconds, agent_log)
            VALUES (%s, 'assistant', %s, %s, %s, %s)
            """,
            (incident_id, answer, Jsonb(report) if report else None, seconds,
             Jsonb(agent_log) if agent_log else None),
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


def list_saved_incidents(except_id: str | None = None) -> list[dict]:
    """The saved incidents, in the shape the Triage agent reads (the same as agents/triage/data/investigations.json).

    The Triage agent uses them to see if the problem of the user is already being investigated.
    Example of one item:
        {"incident_id": "INC-1a2b3c4d", "summary": "uploads fail with 401 since 21:40", "service": "storage",
         "status": "open", "opened_at": "2026-12-15"}

    - `except_id`: the incident of the conversation that is asking (it must not be compared with itself).
    - The incidents whose last answer was "already under investigation" are left out: nothing was investigated there.
      The alerts still being investigated, and the ones that failed, are left out too.
    - "status" is always "open": it is the value the Triage agent looks for.
    """
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT i.incident_id, i.affected_service, i.created_at,
                   (SELECT string_agg(m.content, ' ' ORDER BY m.message_id)
                      FROM messages m WHERE m.incident_id = i.incident_id AND m.role = 'user') AS user_text
            FROM incidents i
            WHERE i.incident_id IS DISTINCT FROM %s
              AND i.status NOT IN ('related_incident', 'investigating', 'failed')
            ORDER BY i.updated_at DESC
            LIMIT %s
            """,
            (except_id, SAVED_INCIDENTS_LIMIT),
        ).fetchall()

    incidents = []
    for row in rows:
        incidents.append({
            "incident_id": row["incident_id"],
            "summary": _short(row["user_text"] or "", SUMMARY_LENGTH),   # what the user wrote, in one line
            "service": row["affected_service"] or "unknown",
            "status": "open",
            "opened_at": row["created_at"].date().isoformat(),
        })
    return incidents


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
    return _short(message, TITLE_LENGTH)


def _short(message: str, length: int) -> str:
    """The message in one line, cut to `length` characters (with "..." when it was longer)."""
    text = " ".join(message.split())  # one line, single spaces
    if len(text) > length:
        return text[:length].rstrip() + "..."
    return text


def _with_text_dates(incident: dict) -> dict:
    """The dates as text (2026-12-02T14:30:00+00:00), which is what the API answers."""
    incident["created_at"] = incident["created_at"].isoformat()
    incident["updated_at"] = incident["updated_at"].isoformat()
    return incident
