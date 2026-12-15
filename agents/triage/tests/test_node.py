"""Test: does the Triage node write the right keys in the state of the main graph?

The agent is replaced with a fake one, so there is no model call and it runs in a second. What we check:
  - the node writes "triage_result" and "symptoms"
  - when information is missing, it also writes "pending_questions" (the questions for the analyst)
  - every run writes one line for the logs ("trace")
  - if the agent fails, the node does not break the graph: triage_result is None and the error is saved

Where the graph goes after the node is tested in agents/orchestration/tests/test_graph.py.

Run from the repository root:
    .venv/Scripts/python.exe -m agents.triage.tests.test_node
"""
import agents.triage.node as node
from agents.triage.schema import RelatedIncident, TriageResult
from agents.triage.tests.checks import Checker

# Fake answers of the agent, one per analyst message.
FAKE_RESULTS = {
    "vague message": TriageResult(enough_information=False, missing_information=["Which service fails?"]),
    "login error": TriageResult(
        enough_information=True,
        symptoms=["login page returns error 500"],
        affected_service="login",
        related_incident=RelatedIncident(incident_id="INC-042", title="Login page returns HTTP 500"),
    ),
    "new problem": TriageResult(enough_information=True, symptoms=["empty lists"], affected_service="recommendations"),
}


def fake_run_agent(message: str, incidents=None) -> TriageResult:
    if message == "model is down":
        raise RuntimeError("NIM is down")
    return FAKE_RESULTS[message]


node.run_agent = fake_run_agent  # the node uses the fake agent in this test
checker = Checker()

update = node.triage_node({"description": "vague message"})
checker.check("vague message: the result is saved", update["triage_result"].enough_information is False)
checker.check("vague message: no symptoms are passed on", update["symptoms"] == [])
checker.check("vague message: the questions are saved for the pause", update["pending_questions"] == ["Which service fails?"])
checker.check("there is one line for the logs", update["trace"][0]["node"] == "triage")

update = node.triage_node({"description": "login error"})
checker.check("related incident: the result keeps the incident_id", update["triage_result"].related_incident.incident_id == "INC-042")
checker.check("related incident: no questions for the analyst", "pending_questions" not in update)

update = node.triage_node({"description": "new problem"})
checker.check("new problem: the symptoms are ready for the Research agent", update["symptoms"] == ["empty lists"])

update = node.triage_node({"description": "model is down"})
checker.check("the agent fails: triage_result is None", update["triage_result"] is None)
checker.check("the agent fails: the error is saved", "NIM is down" in update["errors"][0]["error"])

checker.finish()
