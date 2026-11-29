"""The Triage agent as a node of the main LangGraph graph (agents/orchestration/graph.py).

The graph adds this function as it is:

    graph.add_node("triage", triage_node)

What the node reads and writes in the shared state (the names of
docs/E5_Orchestrated_Multi_Agent_System/E5_Estado_e_Formatos.md, section 3):

    description        in   the analyst message (and their answers, when the graph asked for more information)
    triage_result      out  the full TriageResult (symptoms, service, triggers, category, questions, related incident),
                            or None if the agent failed
    symptoms           out  the symptoms alone, which is the input the Research agent expects
    pending_questions  out  only when information is missing: the questions for the analyst (the graph pauses with them)
    trace / errors     out  one line for the logs (and the error, if the agent failed)

The agent's messages history stays inside the agent. It is not put in the shared state,
because the Research agent has its own "messages" key and the two would mix.

Where the graph goes next is decided by routing.next_step, which the graph calls directly.
"""
import time

from agents.orchestration.trace import trace_error, trace_step
from agents.triage.agent import run_agent


def triage_node(state: dict) -> dict:
    """Runs the Triage agent on the analyst message. Returns only the state keys it changes."""
    start = time.time()

    # 1. Run the agent. If it fails (the model is down, or no valid answer in 5 turns), the graph does not
    #    break: triage_result is None, and the graph ends with an inconclusive report.
    try:
        result = run_agent(state["description"])
    except Exception as error:
        return {"triage_result": None, **trace_error("triage", start, error)}

    # 2. Update State: What the other nodes read from the state.
    update = {"triage_result": result, "symptoms": list(result.symptoms)}
    if not result.enough_information:
        update["pending_questions"] = list(result.missing_information)

    # 3. Terminal Logs, for example "enough information: True; symptoms: 2".
    summary = f"enough information: {result.enough_information}; symptoms: {len(result.symptoms)}"
    return {**update, **trace_step("triage", start, summary)}
