"""The lines every node of the main graph writes in the state: "trace" (what it did) and "errors" (what failed).

They are in their own file so that the agents' nodes (for example agents/triage/node.py) and the graph
(graph.py) can use them without importing each other.

Example of one trace line:
    {"node": "triage", "seconds": 12.3, "summary": "enough information: True; symptoms: 2"}
"""
import time

from agents.shared.redaction import redact


def trace_step(node: str, start: float, summary: str) -> dict:
    """The trace line of a node that finished. start is time.time() when the node started."""
    seconds = round(time.time() - start, 1)
    return {"trace": [{"node": node, "seconds": seconds, "summary": summary}]}


def trace_error(node: str, start: float, error: Exception) -> dict:
    """The error of a node that failed, plus its trace line. The message can echo what the provider received (a Research
    error is raised unchanged, for the retries): the known secrets are removed from the WHOLE message before it is cut,
    so a secret is never left half cut and unrecognized; the trace summary is cut from that redacted text (the API logs it)."""
    text = f"{type(error).__name__}: {redact(str(error))[0][:300]}"
    return {"errors": [{"node": node, "error": text}], **trace_step(node, start, f"error: {text[:120]}")}
