"""Runs INSIDE the evaluated process: the four e2e cases (e2e_cases.py, same arguments), cleanly, and THEN puts the lab's own
branch on sys.path. The cases themselves are fine; the run is rejected by the final origin check. Its observations may be written
(a technical diagnosis), but no episode in them may be eligible for semantic evaluation."""
import runpy
import sys
from pathlib import Path

here = Path(__file__).resolve()
sys.argv = [str(here.parent / "e2e_cases.py"), *sys.argv[1:]]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    sys.path.insert(0, str(here.parents[3]))
