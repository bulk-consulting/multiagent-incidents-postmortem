"""Turns a structured alert into the text of a message, so the agents read it like any other message.

The graph and the agents do not change: an alert is only another way to write the first message.

Example: title="Uploads fail with 401", severity="P1", service="object storage" gives

    🚨 Uploads fail with 401

    Severity: P1
    Service: object storage
"""
from agents.reporting.related import analyst_language
from api.schemas.incident import AlertRequest

# The start of every alert message. The screen looks for it to say that the message came from an alert
# (ALERT_MARK in frontend/react/src/components/Message.jsx), and the list of incidents shows it in the title.
ALERT_MARK = "🚨 "

# The name of each field, in the language of the alert: the agents answer in the language of the message.
LABELS = {
    "en": {"severity": "Severity", "service": "Service", "source": "Alert source", "started_at": "Started at"},
    "pt": {"severity": "Severidade", "service": "Serviço", "source": "Origem do alerta", "started_at": "Início"},
}


def alert_to_message(alert: AlertRequest) -> str:
    """The title first (it becomes the title of the incident in the list), then the fields, then the description."""
    # 1. The language of what was written freely (the field names must not decide it).
    free_text = f"{alert.title} {alert.description or ''}"
    labels = LABELS[analyst_language(free_text)]

    # 2. One line for each field that came filled.
    field_lines = []
    for field, label in labels.items():
        value = getattr(alert, field)
        if value:
            field_lines.append(f"{label}: {value}")

    # 3. The parts of the message, separated by an empty line.
    parts = [ALERT_MARK + alert.title]
    if field_lines:
        parts.append("\n".join(field_lines))
    if alert.description:
        parts.append(alert.description)
    return "\n\n".join(parts)
