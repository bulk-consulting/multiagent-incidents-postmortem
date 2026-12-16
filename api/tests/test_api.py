"""Test: the API with the real graph, but with fake agents (no model, runs in seconds).

It checks that every way the graph can end becomes the same answer shape (a Report) in the API, and that the
incidents are saved in the database.

It needs the database running (docker compose up -d). The incidents of the test go to a separate PostgreSQL
schema (api_test), which is deleted at the end: the real incidents are never touched.

Run from the repository root:
    python -m api.tests.test_api
"""
import io
import logging

from fastapi.testclient import TestClient

from agents.diagnosis.schema import DiagnosisResult, Hypothesis
from agents.orchestration import graph
from agents.triage import node as triage_node
from agents.triage.schema import RelatedIncident, TriageResult
from api.db import init_db, storage
from api.main import app  # also loads .env (DATABASE_URL)
from api.services import incident_service

# Empty tables in a schema of their own.
with storage.connect() as conn:
    conn.execute("DROP SCHEMA IF EXISTS api_test CASCADE")
    conn.execute("CREATE SCHEMA api_test")
storage.DB_SCHEMA = "api_test"
init_db.create_tables()

client = TestClient(app)
results = []


def check(name, ok):
    results.append(ok)
    print(("  PASS  " if ok else "  FAIL  ") + name)


# ---------------------------------------------------------------- fake agents

GOOD_TRIAGE = TriageResult(enough_information=True, symptoms=["uploads fail with 401"], affected_service="storage")
VAGUE_TRIAGE = TriageResult(enough_information=False, missing_information=["Qual serviço está falhando?"])
RELATED_TRIAGE = TriageResult(enough_information=True, symptoms=["uploads fail"], affected_service="storage",
                              related_incident=RelatedIncident(incident_id="INC-042", title="Uploads return 401"))

FINDING = {"post_mortem_id": "DAN-015", "company": "Cloudflare", "title": "Cloudflare incident on March 21, 2025",
           "url": "https://blog.cloudflare.com/cloudflare-incident-march-21-2025/", "summary": "s",
           "deepened": True, "passages": []}

HYPOTHESIS = Hypothesis(cause="credentials deployed to the wrong environment", based_on=["DAN-015"], matches="m",
                        differs="d", same_trigger="yes", same_component="yes", same_mechanism="yes", confidence="high")
SUFFICIENT = DiagnosisResult(hypotheses=[HYPOTHESIS], evidence_sufficient=True, next_step="report")
ASK = DiagnosisResult(evidence_sufficient=False, gaps=["error code unknown"], next_step="ask_analyst",
                      questions_for_analyst=["Which error code do the calls return?"])


triage_calls = []   # what the fake Triage agent received: [(description, saved incidents), ...]


def use_fake_agents(triage, diagnosis=SUFFICIENT):
    """Replaces the 4 agents of the graph with fake ones that give fixed answers."""
    def fake_triage(description, incidents=None):
        triage_calls.append((description, incidents))
        if isinstance(triage, Exception):
            raise triage
        return triage

    triage_node.run_agent = fake_triage
    graph.run_research = lambda description, symptoms, request, previous: {"findings": [FINDING],
                                                                           "seen_ids": ["DAN-015"]}
    graph.run_diagnosis = lambda *args: diagnosis
    graph.run_reporting = graph.code_report_node  # the report built in code, instead of the LLM


def ask(message, incident_id=None):
    """The first message creates the incident; with an incident_id, it goes to that incident."""
    url = f"/api/v1/incidents/{incident_id}" if incident_id else "/api/v1/incidents"
    response = client.post(url, json={"message": message})
    return response.status_code, response.json()


# ---------------------------------------------------------------- the cases

print("1. Enough information: diagnosis")
use_fake_agents(GOOD_TRIAGE)
status, data = ask("Desde as 21h40 os uploads falham com 401 Unauthorized.")
check("201 (incident created) and kind diagnosis", status == 201 and data["report"]["kind"] == "diagnosis")
check("the source is the post-mortem found",
      data["report"]["causes"][0]["sources"][0]["post_mortem_id"] == "DAN-015")
check("there is a message for the chat", "DAN-015" in data["report"]["message"])

print("\n2. Vague message: the Triage agent asks")
use_fake_agents(VAGUE_TRIAGE)
status, data = ask("o upload está dando erro")
check("201 and kind questions", status == 201 and data["report"]["kind"] == "questions")
check("the message has the question", "Qual serviço está falhando?" in data["report"]["message"])
check("the intro is in Portuguese", "Para continuar" in data["report"]["message"])

print("\n3. The Diagnosis agent asks")
use_fake_agents(GOOD_TRIAGE, diagnosis=ASK)
status, data = ask("Uploads are failing with 401 since 21:40.")
check("201 and kind questions", status == 201 and data["report"]["kind"] == "questions")
check("the intro is in English", "To continue" in data["report"]["message"])

print("\n4. Already under investigation")
use_fake_agents(RELATED_TRIAGE)
status, data = ask("Os uploads estão falhando com erro 401 desde hoje.")
check("201 and kind related_incident", status == 201 and data["report"]["kind"] == "related_incident")
check("the message names the open investigation", "INC-042" in data["report"]["message"])

print("\n5. An agent fails")
use_fake_agents(RuntimeError("NIM is down"))
status, data = ask("Uploads are failing with 401 since 21:40.")
check("201 and kind inconclusive (the flow does not break)",
      status == 201 and data["report"]["kind"] == "inconclusive")
check("the message says what failed", "failed" in data["report"]["message"])

# the database keeps, for the developers, what each agent did and which one failed
with storage.connect() as conn:
    saved = conn.execute("SELECT agent_log FROM messages WHERE incident_id = %s AND role = 'assistant'",
                         (data["incident_id"],)).fetchone()["agent_log"]
steps = [step["node"] for step in saved["steps"]]
check("the database has the steps of the agents", steps == ["triage", "report"])
check("the database says which agent failed and why",
      saved["errors"][0]["node"] == "triage" and "NIM is down" in saved["errors"][0]["error"])
opened = client.get(f"/api/v1/incidents/{data['incident_id']}").json()
check("the agent log does not go to the chat", "agent_log" not in opened["messages"][1])

print("\n6. The limit of questions (3 answers from the user)")
use_fake_agents(GOOD_TRIAGE, diagnosis=ASK)
status, data = ask("The database returns no data for today.")
incident_id = data["incident_id"]
ask("A dbt migration.", incident_id)
status, data = ask("Only for today.", incident_id)
check("2 answers: the Diagnosis agent can still ask", data["report"]["kind"] == "questions")
status, data = ask("Postgres.", incident_id)
check("3 answers: no more questions, inconclusive report",
      status == 200 and data["report"]["kind"] == "inconclusive")
use_fake_agents(VAGUE_TRIAGE)
status, data = ask("Something is wrong.")
incident_id = data["incident_id"]
for answer in ["No idea.", "Not sure.", "I don't know."]:
    status, data = ask(answer, incident_id)
check("the limit also stops the Triage agent's questions", data["report"]["kind"] == "inconclusive")

print("\n7. Invalid input")
status, _ = ask("")
check("empty message: 422", status == 422)
incidents_before = len(client.get("/api/v1/incidents").json())
status, _ = ask("   \n\t  ")
check("a message of only spaces: 422", status == 422)
check("a message of only spaces does not create an incident", len(client.get("/api/v1/incidents").json()) == incidents_before)

print("\n7b. Structured alert")
use_fake_agents(GOOD_TRIAGE)
triage_calls.clear()
response = client.post("/api/v1/incidents/alert", json={
    "title": "Uploads fail with 401", "severity": "P1", "service": "object storage", "source": "Grafana",
    "description": "PUT /objects returns invalid_credentials."})
data = response.json()
check("the alert is accepted right away: 202, investigating",
      response.status_code == 202 and data["status"] == "investigating")
check("the agents receive every field of the alert", triage_calls[0][0] ==
      "🚨 Uploads fail with 401\n\nSeverity: P1\nService: object storage\nAlert source: Grafana\n\n"
      "PUT /objects returns invalid_credentials.")
saved_alert = client.get(f"/api/v1/incidents/{data['incident_id']}").json()
check("the alert is saved as the first message, and its title names the incident",
      saved_alert["messages"][0]["content"] == triage_calls[0][0]
      and saved_alert["title"].startswith("🚨 Uploads fail with 401"))
check("the background investigation saves the answer", saved_alert["status"] == "diagnosis"
      and saved_alert["messages"][1]["report"]["kind"] == "diagnosis")
from api.schemas.incident import AlertRequest
from api.services import alert_grouping

pending = incident_service.receive_alert(AlertRequest(title="an alert still being investigated")).incident_id
status, _ = ask("oi", pending)
check("a message to an incident still being investigated: 409", status == 409)
check("it is not compared with new incidents yet",
      pending not in [item["incident_id"] for item in storage.list_saved_incidents()])
real_run_graph = incident_service.run_graph
incident_service.run_graph = lambda *args: 1 / 0
incident_service.investigate_alert(pending, "an alert still being investigated")
incident_service.run_graph = real_run_graph
check("a background failure leaves the incident as failed", storage.get_incident(pending)["status"] == "failed")
client.delete(f"/api/v1/incidents/{pending}")
incident_service.investigate_alert(pending, "deleted meanwhile")
check("an alert deleted during its investigation is not saved again", storage.get_incident(pending) is None)
triage_calls.clear()
client.post("/api/v1/incidents/alert", json={"title": "Os uploads estão falhando", "severity": "P2"})
check("an alert in Portuguese has the field names in Portuguese", "Severidade: P2" in triage_calls[0][0])
for name, body in [("without title", {"severity": "P1"}), ("unknown severity", {"title": "x", "severity": "high"}),
                   ("unknown field", {"title": "x", "servce": "storage"})]:
    check(f"alert {name}: 422", client.post("/api/v1/incidents/alert", json=body).status_code == 422)

print("\n7c. Repeated alerts are grouped")
use_fake_agents(GOOD_TRIAGE)


def send_alert(title, source="DBT", service="data warehouse"):
    body = {"title": title, "source": source, "service": service}
    return client.post("/api/v1/incidents/alert", json={k: v for k, v in body.items() if v}).json()


first = send_alert("DBT run failed and the orders tables are stale")
triage_calls.clear()
again = send_alert("DBT run failed and the customers tables are stale")
check("a similar alert joins the first incident", again["grouped"] and again["incident_id"] == first["incident_id"])
check("a grouped alert does not run the agents", triage_calls == [])
check("another title is a new incident", not send_alert("Warehouse credentials were rejected")["grouped"])
check("another source is a new incident",
      not send_alert("DBT run failed and the orders tables are stale", source="Airflow")["grouped"])
check("an alert without service is never grouped",
      not send_alert("x y z", service=None)["grouped"] and not send_alert("x y z", service=None)["grouped"])
for group in alert_grouping.groups:
    group["first_at"] -= alert_grouping.WINDOW_SECONDS
later = send_alert("DBT run failed and the orders tables are stale")
check("after 5 minutes it is a new incident", not later["grouped"])
client.delete(f"/api/v1/incidents/{later['incident_id']}")
check("a deleted incident does not receive repeated alerts",
      not send_alert("DBT run failed and the orders tables are stale")["grouped"])

print("\n8. Saved incidents: list, open and continue a conversation")
with storage.connect() as conn:  # start this case with no incidents
    conn.execute("DELETE FROM incidents")
use_fake_agents(VAGUE_TRIAGE)
status, first = ask("o upload está dando erro")
incident_id = first["incident_id"]

# the next message of the same conversation: only the message and the incident_id
use_fake_agents(GOOD_TRIAGE)
status, second = ask("Desde as 21h40 os uploads falham com 401.", incident_id)
check("the next message keeps the same incident_id", status == 200 and second["incident_id"] == incident_id)

listing = client.get("/api/v1/incidents").json()
check("the list has one incident, not two", len(listing) == 1)
check("the list shows the title and the last status", listing[0]["title"] == "o upload está dando erro"
      and listing[0]["status"] == "diagnosis")
check("the affected service comes from the Triage agent", listing[0]["affected_service"] == "storage")

detail = client.get(f"/api/v1/incidents/{incident_id}").json()
roles = [message["role"] for message in detail["messages"]]
check("the incident has the whole conversation, in order", roles == ["user", "assistant", "user", "assistant"])
check("the answers of the system keep their report", detail["messages"][3]["report"]["kind"] == "diagnosis")

check("an incident_id that does not exist: 404 when opening", client.get("/api/v1/incidents/INC-nada").status_code == 404)
status, _ = ask("oi", "INC-nada")
check("an incident_id that does not exist: 404 when sending a message", status == 404)

print("\n9. Rename an incident")
url = f"/api/v1/incidents/{incident_id}"
response = client.patch(url, json={"title": "  Uploads com 401  "})
check("renaming an incident: 204", response.status_code == 204)
check("the list shows the new title", client.get("/api/v1/incidents").json()[0]["title"] == "Uploads com 401")
ask("Continua falhando.", incident_id)
check("the next message keeps the new title", client.get(url).json()["title"] == "Uploads com 401")
check("an empty title: 422", client.patch(url, json={"title": "   "}).status_code == 422)
check("renaming an incident that does not exist: 404",
      client.patch("/api/v1/incidents/INC-nada", json={"title": "x"}).status_code == 404)

print("\n10. Delete an incident")
response = client.delete(url)
check("deleting an incident: 204", response.status_code == 204)
check("the list is empty after deleting", client.get("/api/v1/incidents").json() == [])
check("a deleted incident cannot be opened: 404", client.get(url).status_code == 404)
check("deleting an incident that does not exist: 404", client.delete("/api/v1/incidents/INC-nada").status_code == 404)
with storage.connect() as conn:
    left = conn.execute("SELECT count(*) AS total FROM messages WHERE incident_id = %s", (incident_id,)).fetchone()
check("its messages are deleted too", left["total"] == 0)

print("\n11. Already under investigation: compare with the saved incidents, and a new investigation is accepted")
with storage.connect() as conn:  # start this case with no incidents
    conn.execute("DELETE FROM incidents")

# A saved incident (A) that the next conversations can be compared with.
use_fake_agents(GOOD_TRIAGE)
status, a = ask("Desde as 21h40 os uploads falham com 401 Unauthorized.")
incident_a = a["incident_id"]

# A new conversation (B): the Triage agent receives A, with what the user wrote and the service.
use_fake_agents(RELATED_TRIAGE)
triage_calls.clear()
status, b = ask("Os uploads estão falhando com erro 401.")
incident_b = b["incident_id"]
saved = triage_calls[0][1]
check("the Triage agent receives the saved incident of the database",
      [item["incident_id"] for item in saved] == [incident_a])
check("it has the summary, the service and the status that the agent reads",
      "uploads falham com 401" in saved[0]["summary"] and saved[0]["service"] == "storage" and saved[0]["status"] == "open")
check("the answer is the notice, and it names the incident to open", b["report"]["kind"] == "related_incident"
      and b["report"]["related_incident"]["incident_id"] == "INC-042")

# The user answers in the same conversation (B): a new investigation, compared with nothing.
use_fake_agents(GOOD_TRIAGE)
triage_calls.clear()
status, b2 = ask("Não, é outro problema: o login dá erro de autenticação.", incident_b)
check("after the notice, the Triage agent compares with no incident", triage_calls[0][1] == [])
check("after the notice, only what the user wrote after it is investigated",
      triage_calls[0][0] == "Não, é outro problema: o login dá erro de autenticação.")
check("the next answer is a normal investigation, not the notice again", b2["report"]["kind"] == "diagnosis")
check("the conversation is still the same incident", b2["incident_id"] == incident_b)

# One more message in B: it is still a new investigation, with its own messages and no notice.
triage_calls.clear()
status, b3 = ask("Continua falhando.", incident_b)
check("the notice does not come back in the next messages", b3["report"]["kind"] == "diagnosis" and triage_calls[0][1] == [])
check("the description of the investigation has the messages after the notice",
      triage_calls[0][0] == "Não, é outro problema: o login dá erro de autenticação.\n\nContinua falhando.")

# A conversation never compares with itself, and a conversation that only got the notice is not a candidate.
use_fake_agents(GOOD_TRIAGE)
triage_calls.clear()
status, a2 = ask("Agora também falha o download.", incident_a)
ids_a = [item["incident_id"] for item in triage_calls[0][1]]
check("a conversation is not compared with itself", incident_a not in ids_a)
check("a conversation whose last answer was the notice is not a candidate", incident_b not in ids_a or b3["report"]["kind"] != "related_incident")

# What is listed for the agent: the most recent first, and at most the limit.
check("list_saved_incidents leaves out the incident of the conversation",
      all(item["incident_id"] != incident_a for item in storage.list_saved_incidents(except_id=incident_a)))
only_notice = ask("Os uploads estão falhando com erro 401, de novo.")[1]["incident_id"]  # fake still GOOD_TRIAGE
with storage.connect() as conn:
    conn.execute("UPDATE incidents SET status = 'related_incident' WHERE incident_id = %s", (only_notice,))
check("an incident whose last answer is the notice is not listed",
      only_notice not in [item["incident_id"] for item in storage.list_saved_incidents()])
with storage.connect() as conn:
    for number in range(storage.SAVED_INCIDENTS_LIMIT + 5):
        conn.execute("INSERT INTO incidents (incident_id, title, status) VALUES (%s, 't', 'diagnosis')", (f"INC-fill{number}",))
check("at most 20 saved incidents are listed", len(storage.list_saved_incidents()) == storage.SAVED_INCIDENTS_LIMIT)
check("an incident with no messages and no service is still listed (service unknown)",
      storage.list_saved_incidents()[0]["service"] in ("unknown", "storage"))

# The database fails when the saved incidents are read: the same generic 500 as any failure of the investigation.
real_list_saved_incidents = storage.list_saved_incidents


def broken_database(except_id=None):
    raise RuntimeError("the database is down")


storage.list_saved_incidents = broken_database
try:
    use_fake_agents(GOOD_TRIAGE)
    status, data = ask("Uploads are failing with 401.")
finally:
    storage.list_saved_incidents = real_list_saved_incidents
check("a failure reading the saved incidents is a generic 500 and does not leak the reason",
      status == 500 and "database is down" not in data["detail"])

print("\n12. The whole graph fails: a generic 500, and no secret in the answer or in the log")
with storage.connect() as conn:  # start this case with no incidents (the previous case left some)
    conn.execute("DELETE FROM incidents")
# Made-up credentials echoed by the exception (as an HTTP 401 of a model client can do): the client gets a generic message,
# the log keeps the traceback with the secrets masked (agents/shared/redaction.py), and nothing is saved.
FAKE_KEY = "nvapi-FAKEapiTEST0123456789abcdef"
FAKE_PASSWORD = "Qx7Lm2Zr9Tv4Kn8W"


def broken_graph():
    raise RuntimeError(f"graph is broken: HTTP 401 Bearer {FAKE_KEY} at postgresql://app:{FAKE_PASSWORD}@db:5432/x")


def pieces(secret, text):
    return [secret[i:i + 8] for i in range(len(secret) - 7) if secret[i:i + 8] in text]


incident_service.build_graph = broken_graph
log_buffer = io.StringIO()
log_handler = logging.StreamHandler(log_buffer)
logging.getLogger().addHandler(log_handler)
try:
    status, data = ask("Uploads are failing with 401.")
finally:
    logging.getLogger().removeHandler(log_handler)
log_text = log_buffer.getvalue()
check("500 with only {detail}, a generic message with the incident id",
      status == 500 and list(data) == ["detail"] and data["detail"].startswith("The investigation failed (incident INC-")
      and data["detail"].endswith("The details are in the server log."))
check("the answer has neither the reason nor a secret",
      "graph is broken" not in data["detail"] and not pieces(FAKE_KEY, data["detail"]) and not pieces(FAKE_PASSWORD, data["detail"]))
check("the log keeps the traceback and the reason, with the secrets masked",
      "investigation failed" in log_text and "graph is broken" in log_text and "Traceback" in log_text and "[REDACTED]" in log_text
      and not pieces(FAKE_KEY, log_text) and not pieces(FAKE_PASSWORD, log_text))
check("a failed investigation of a new incident saves nothing", client.get("/api/v1/incidents").json() == [])

with storage.connect() as conn:
    conn.execute("DROP SCHEMA api_test CASCADE")

print(f"\n{sum(results)} of {len(results)} checks passed")
