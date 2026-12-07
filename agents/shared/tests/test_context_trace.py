"""Test: agents/shared/context_trace.py and the chunk_id added to rag/busca.py. No LLM, no database.

Run from the repository root:
    python -m agents.shared.tests.test_context_trace
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agents.shared import context_trace as ct
from agents.shared import redaction
from agents.triage.tests.checks import Checker

checker = Checker()
ROOT = Path(__file__).resolve().parents[3]

print("Modes and authorization")
checker.check("the default config is off", not ct.TraceConfig().on and ct.config_from_state(None).mode == "off")
try:
    ct.experiment_config("text")
    ok = False
except ValueError:
    ok = True
checker.check("text capture needs allow_text=True (only the experiment runners pass it)", ok)
checker.check("metadata does not need it", ct.experiment_config("metadata", case="X").on)
try:
    ct.experiment_config("verbose", allow_text=True)
    ok = False
except ValueError:
    ok = True
checker.check("an unknown mode is refused", ok)

print("\nText fields: metadata has no text")
meta = ct.text_field("some query text", "metadata")
checker.check("metadata: hash and size of the original only", set(meta) == {"sha256", "chars"} and meta["chars"] == 15)
text = ct.text_field("some query text", "text")
checker.check("text: the text, flagged as not redacted", text["text"] == "some query text" and text["redacted"] is False)
checker.check("a missing text is recorded as missing (not as empty)", ct.text_field(None, "text") == {"missing": True})

print("\nRedaction works on a copy")
original = "key nvapi-ABCDEFGHIJKL1234 and postgres://andre:s3cretpw@localhost:5432/db and Bearer abcdefghijklmnop"
message = {"role": "user", "content": original}
record = ct.message_record(message, "text")
checker.check("the recorded copy is redacted", "nvapi-" not in record["content"]["text"] and "s3cretpw" not in record["content"]["text"]
              and "abcdefghijklmnop" not in record["content"]["text"] and record["content"]["redacted"])
checker.check("the URL keeps the user and scheme, loses the password", "postgres://andre:[REDACTED]@localhost" in record["content"]["text"])
checker.check("the original message is not changed", message["content"] == original)
checker.check("hash of the original and hash of the redacted copy are both kept and differ",
              record["content"]["sha256"] == ct.sha256(original) and record["content"]["redacted_sha256"] != ct.sha256(original))
redaction._secret_values = ["value-from-env-123"]  # a secret loaded from one of the allowed .env keys
checker.check("a secret value from the allowed .env keys is removed", "value-from-env-123" not in redaction.redact("x value-from-env-123 y")[0])
redaction._secret_values = None
checker.check("only the listed .env keys are used (not every variable)", "LLM_MODEL" not in redaction._SECRET_ENV_KEYS
              and "DATABASE_URL" not in redaction._SECRET_ENV_KEYS)

print("\nPassage keys do not depend on the text")
p1 = {"origin": "deep_search", "query_source": "cause", "query": "q", "similarity": 0.7123, "content": "A"}
p2 = dict(p1, content="completely different text")
checker.check("same incident, origin, query and score: same key, whatever the content",
              ct.passage_key("DAN-001", p1) == ct.passage_key("DAN-001", p2))
checker.check("another score or query gives another key", ct.passage_key("DAN-001", dict(p1, similarity=0.7124)) != ct.passage_key("DAN-001", p1)
              and ct.passage_key("DAN-001", dict(p1, query="r")) != ct.passage_key("DAN-001", p1))

print("\nChunk records: original vs normalized")
raw = {"chunk_id": "DAN-001-003", "similaridade": 0.5, "secao": "Root cause", "content": "## Root cause\nBody",
       "conteudo_original": "Company: X | Title: Y | Category: Z\n\n## Root cause\nBody  "}
rec = ct.chunk_record(raw, "metadata")
checker.check("chunk_id, the hash of the database content and of the normalized text, and the transformation",
              rec["chunk_id"] == "DAN-001-003" and rec["original"]["chars"] == len(raw["conteudo_original"])
              and rec["normalized"]["chars"] == len(raw["content"]) and rec["transform"] == {"header_removed": True, "changed": True})

print("\nMessages: tool artifacts are never recorded")
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
tm = ToolMessage("result text", tool_call_id="t1", name="find_similar_incidents", artifact={"secret": "artifact data"})
checker.check("a tool message keeps its name and id, not its artifact",
              "artifact data" not in json.dumps(ct.message_record(tm, "text")) and ct.message_record(tm, "metadata")["name"] == "find_similar_incidents")
ai = AIMessage("", tool_calls=[{"name": "find_similar_incidents", "args": {"queries": ["a"]}, "id": "c1", "type": "tool_call"}])
checker.check("tool-call arguments: hash only in metadata", "queries" not in json.dumps(ct.message_record(ai, "metadata")))

print("\nThe writer protects its directory from git, also a custom --trace-dir")
custom = ROOT / "tmp_context_trace_test_dir"
shutil.rmtree(custom, ignore_errors=True)
try:
    writer = ct.TraceWriter(custom, "run-1")
    line = writer.write({"record": {"x": 1}})
    ignored = subprocess.run(["git", "check-ignore", "-q", str(custom / "run-1.jsonl")], cwd=ROOT).returncode == 0
    checker.check("the directory gets a .gitignore with '*' and git ignores the trace file", (custom / ".gitignore").exists() and ignored)
    checker.check("records are written with the schema and redaction versions", line == 1
                  and json.loads((custom / "run-1.jsonl").read_text())["schema_version"] == ct.SCHEMA_VERSION)
finally:
    shutil.rmtree(custom, ignore_errors=True)
with tempfile.TemporaryDirectory() as tmp:
    writer = ct.TraceWriter(tmp, "run-2")
    writer.path.unlink()
    writer.path.mkdir()  # make writing impossible
    checker.check("a failed write is reported, and the capture is marked incomplete",
                  writer.write({"x": 1}) is None and writer.summary()["complete"] is False
                  and writer.summary()["write_failures"][0]["error_type"])
cap = ct.Capture(ct.experiment_config("metadata"))
checker.check("Capture.safe records a failure (stage and type only) and returns None",
              cap.safe("stage-x", lambda: 1 / 0) is None and cap.failures == [{"stage": "stage-x", "error_type": "ZeroDivisionError"}])

print("\nrag/busca.py: chunk_id added without changing results, order or columns")
from agents.shared.tests import fake_busca_db  # noqa: E402
from agents.shared.tests.fake_busca_db import CHUNKS, FakeCursor, load  # noqa: E402

reference, busca = load()
old = reference.buscar("q", 3, 2, excluir=[])
new = busca.buscar("q", 3, 2, excluir=[])


def without_new_keys(results):
    out = json.loads(json.dumps(results))
    for r in out:
        for c in [r["melhor_chunk"], *r["detalhes"]]:
            c.pop("chunk_id", None)
            c.pop("conteudo_original", None)
    return out


checker.check("buscar: same results, order and values as before (ignoring the two new keys)", without_new_keys(new) == json.loads(json.dumps(old)))
checker.check("buscar: chunk_id and the original database content are there",
              new[0]["detalhes"][0]["chunk_id"] == "DAN-001-001" and new[0]["detalhes"][0]["conteudo_original"].startswith("Company: A"))
old_in = reference.buscar_no_post_mortem("DAN-001", "q", 2)
new_in = busca.buscar_no_post_mortem("DAN-001", "q", 2)
checker.check("buscar_no_post_mortem: same passages, with chunk_id",
              [{k: v for k, v in d.items() if k not in ("chunk_id", "conteudo_original")} for d in new_in] == old_in
              and [d["chunk_id"] for d in new_in] == ["DAN-001-001", "DAN-001-002"])


def select_list(sql):
    return sql.split("FROM", 1)[0]


checker.check("ETAPA1: the first 8 columns, DISTINCT ON, WHERE and ORDER BY are unchanged (chunk_id is the 9th)",
              select_list(busca.ETAPA1).replace(", c.chunk_id", "") == select_list(reference.ETAPA1)
              and busca.ETAPA1.split("FROM", 1)[1] == reference.ETAPA1.split("FROM", 1)[1])
checker.check("ETAPA2 and NO_POST_MORTEM: only the chunk_id column was added",
              busca.ETAPA2.replace(", chunk_id FROM", " FROM").replace(" AS pos, c.chunk_id", " AS pos") == reference.ETAPA2
              and busca.NO_POST_MORTEM.replace(" AS similaridade, chunk_id", " AS similaridade") == reference.NO_POST_MORTEM)
row = FakeCursor()
row.execute(busca.ETAPA1, {"q": None, "excluir": []})
checker.check("the benchmark still reads the similarity at r[7] (chunk_id at r[8])",
              row.rows[0][7] == 0.90 and row.rows[0][8] == "DAN-001-001")
shutil.rmtree(fake_busca_db.spec_dir, ignore_errors=True)

checker.finish()
