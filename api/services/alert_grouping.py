"""Groups repeated alerts, so that they do not start one investigation each. Plain code, no agents and no LLM.

An alert joins an earlier one when all of this is true:
  - same source and same service (an alert without one of them is never grouped);
  - the earlier one arrived less than 5 minutes ago;
  - the titles are similar.

Example: "DBT run failed and the orders tables are stale" and, one minute later,
"DBT run failed and the customers tables are stale" (DBT, data warehouse) become one incident.

The window starts at the first alert of the group, so a tool that keeps sending does not hold it open forever.
The groups are kept in memory: restarting the API forgets them.
"""
import time
from difflib import SequenceMatcher

from api.schemas.incident import AlertRequest

WINDOW_SECONDS = 5 * 60
# From 0 (no word in common) to 1 (the same words in the same order).
SIMILAR_TITLE = 0.6

groups = []  # [{"incident_id", "source", "service", "title", "first_at"}]


def find_group(alert: AlertRequest) -> str | None:
    """The incident_id of the recent alert that this one repeats, or None."""
    if not alert.source or not alert.service:
        return None

    # Forget the groups whose window has ended.
    now = time.monotonic()
    groups[:] = [group for group in groups if now - group["first_at"] < WINDOW_SECONDS]

    for group in groups:
        same_origin = group["source"] == alert.source.lower() and group["service"] == alert.service.lower()
        if same_origin and similarity(group["title"], alert.title) >= SIMILAR_TITLE:
            return group["incident_id"]
    return None


def remember(alert: AlertRequest, incident_id: str) -> None:
    """Starts a group with the alert that opened this incident."""
    if not alert.source or not alert.service:
        return
    groups.append({"incident_id": incident_id, "source": alert.source.lower(), "service": alert.service.lower(),
                   "title": alert.title, "first_at": time.monotonic()})


def forget(incident_id: str) -> None:
    """Removes the group of an incident that no longer serves (deleted or failed)."""
    groups[:] = [group for group in groups if group["incident_id"] != incident_id]


def similarity(first: str, second: str) -> float:
    """How similar two titles are, comparing their words."""
    return SequenceMatcher(None, first.lower().split(), second.lower().split()).ratio()
