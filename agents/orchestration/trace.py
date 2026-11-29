"""The lines every node of the main graph writes in the state: "trace" (what it did) and "errors" (what failed).

They are in their own file so that the agents' nodes (for example agents/triage/node.py) and the graph
(graph.py) can use them without importing each other.

Example of one trace line:
    {"node": "triage", "seconds": 12.3, "summary": "enough information: True; symptoms: 2"}
"""
import time


def trace_step(node: str, start: float, summary: str) -> dict:
    """The trace line of a node that finished. start is time.time() when the node started."""
    seconds = round(time.time() - start, 1)
    return {"trace": [{"node": node, "seconds": seconds, "summary": summary}]}


def trace_error(node: str, start: float, error: Exception) -> dict:
    """The error of a node that failed, plus its trace line."""
    text = f"{type(error).__name__}: {str(error)[:300]}"
    return {"errors": [{"node": node, "error": text}], **trace_step(node, start, f"error: {text[:120]}")}
