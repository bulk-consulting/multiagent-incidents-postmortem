"""Files the E7 refactor (refactor/core-cleanup) must not change, frozen at the baseline commit 53b4c2d (tag
e7-pre-refactor): their SHA-256 in fixtures/baseline_artifacts_53b4c2d.json.

    historical_artifacts  results, datasets and post-mortems of the experiments, the E4 results, the visual replays: they stay
                          at the same paths with the same bytes (the runners that produced them are reproduced from the tag)
    out_of_scope          API, frontend, RAG (rag/, also E3), database compose file, versioned datasets and the Triage data:
                          outside the refactor's scope
    frozen_core           files both plans keep byte for byte (the Diagnosis rules and schema)

A file that is changed or removed fails the check. Files ADDED to these folders are not checked here.
Also checked: git still ignores the folder of the experiments' context traces (they may hold full texts and are never
versioned; the trace writer that also protected them left in step 6 of the E7 refactor, the .gitignore rule stays).
The manifest was generated once, on the baseline (the files tracked by git there, grouped as above); this suite only
verifies it and has no mode that writes it.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.orchestration.tests.test_baseline_artifacts
"""
import hashlib
import json
import subprocess
from pathlib import Path

from agents.triage.tests.checks import Checker

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = Path(__file__).resolve().parent / "fixtures" / "baseline_artifacts_53b4c2d.json"
BASELINE = "53b4c2de5c625d24d35f382745e67e5557f86ef8"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


checker = Checker()
manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
checker.check(f"the manifest is the one of the baseline {BASELINE[:7]}", manifest["baseline"] == BASELINE)
for group, files in manifest["groups"].items():
    missing = [f for f in files if not (ROOT / f).is_file()]
    changed = [f for f in files if f not in missing and sha256(ROOT / f) != files[f]]
    checker.check(f"{group}: {len(files)} files present and unchanged", not missing and not changed,
                  f"missing {missing[:5]} (+{max(0, len(missing) - 5)}); changed {changed[:5]} (+{max(0, len(changed) - 5)})")
TRACES = "agents/orchestration/experiments/context_traces/"
ignored = [subprocess.run(["git", "check-ignore", "-q", "--no-index", f"{TRACES}{name}"], cwd=ROOT, capture_output=True)
           for name in ("any_trace.jsonl", "run/x.jsonl")]
checker.check(f"git ignores the context traces of the experiments ({TRACES})", all(r.returncode == 0 for r in ignored),
              str(ignored))
checker.finish()
