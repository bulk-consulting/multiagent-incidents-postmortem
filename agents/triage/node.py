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

Where the graph goes next is decided by the graph itself (route_after_triage in graph.py), from the fields of
the TriageResult: enough_information and related_incident.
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
        # If errors:
        triage_state_update = {"triage_result": None}
        triage_state_update.update(trace_error("triage", start, error))  # adds the "errors" and "trace" keys
        return triage_state_update

    # 2. triage_state_update: what Triage sends to the shared state. The other nodes read it from there.
    triage_state_update = {"triage_result": result, "symptoms": result.symptoms}
    if not result.enough_information:
        triage_state_update["pending_questions"] = result.missing_information

    # Terminal Logs: for example "enough information: True; symptoms: 2". 
    summary = f"enough information: {result.enough_information}; symptoms: {len(result.symptoms)}"
    triage_state_update.update(trace_step("triage", start, summary))  # adds the "trace" key
    
    # Triage returns only the values it wants to update in the shared state
    return triage_state_update
