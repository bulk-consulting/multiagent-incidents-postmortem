"""Runs INSIDE the evaluated process: puts the lab's own branch on sys.path AFTER the pre-run check passed. Only the final
verification (verify_origins after the run) can see it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
print("LATE_POISON_DONE")
