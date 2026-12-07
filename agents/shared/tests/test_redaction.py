"""Test: agents/shared/redaction.py, the removal of known secrets from what is shown or logged. No LLM, no database.
The redaction of the errors along the graph is checked in agents/orchestration/tests/test_error_redaction.py.

Until step 6 of the E7 refactor these checks were in agents/shared/tests/test_context_trace.py, on the copies of the
experimental context capture (removed in that step); here they run on redaction.redact itself.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_redaction
"""
from agents.shared import redaction
from agents.triage.tests.checks import Checker

checker = Checker()

print("Known secret shapes")
original = "key nvapi-ABCDEFGHIJKL1234 and postgres://andre:s3cretpw@localhost:5432/db and Bearer abcdefghijklmnop"
masked, changed = redaction.redact(original)
checker.check("the NVIDIA key, the database password and the bearer token are removed, and the change is reported",
              "nvapi-" not in masked and "s3cretpw" not in masked and "abcdefghijklmnop" not in masked and changed, masked)
checker.check("the URL keeps the user and scheme, loses the password", "postgres://andre:[REDACTED]@localhost" in masked, masked)

print("\nSecrets from the .env and the process environment")
saved = redaction._secret_values
try:
    redaction._secret_values = ["value-from-env-123"]  # a secret loaded from one of the allowed .env keys
    checker.check("a secret value from the allowed .env keys is removed",
                  "value-from-env-123" not in redaction.redact("x value-from-env-123 y")[0])
finally:
    redaction._secret_values = saved
checker.check("only the listed .env keys are used (not every variable)", "LLM_MODEL" not in redaction._SECRET_ENV_KEYS
              and "DATABASE_URL" not in redaction._SECRET_ENV_KEYS)

checker.finish()
