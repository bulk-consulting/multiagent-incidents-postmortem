"""PASS / FAIL printing for the lab's tests, in the same style as the project's own Checker (agents/triage/tests/checks.py)."""
import sys


class Checker:
    def __init__(self):
        self.total = 0
        self.failed = 0

    def check(self, name, condition, detail=""):
        self.total += 1
        if condition:
            print(f"  PASS  {name}")
        else:
            self.failed += 1
            print(f"  FAIL  {name}  {detail}")

    def finish(self):
        print(f"\n{self.total - self.failed} of {self.total} checks passed")
        sys.exit(1 if self.failed else 0)
