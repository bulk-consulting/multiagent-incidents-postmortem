"""Run the agent with ONE message and show its result and the next step. Good for studying.

It calls the model 2 or 3 times, so it takes a few minutes.

Run from the repository root:
    .venv/Scripts/python.exe -m agents.triage.tests.test_agent_loop
    .venv/Scripts/python.exe -m agents.triage.tests.test_agent_loop "your own message here"
"""
import sys
import time

from rich.console import Console
from rich.markup import escape

from agents.triage.agent import run_agent
from agents.triage.routing import next_step

# The Windows console cannot print some characters the model writes (like special hyphens).
sys.stdout.reconfigure(encoding="utf-8")

# Force ANSI colors: on Windows rich falls back to the old console mode and Git Bash shows no colors.
console = Console(force_terminal=True, color_system="truecolor", legacy_windows=False, highlight=False)

DEFAULT_MESSAGE ="Since the deploy this afternoon the login page is returning error 500."
message = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MESSAGE

console.print(f"[bold green]analyst:[/] {escape(message)}")
console.print("[dim]running the agent (a few minutes)...[/]")
start = time.time()
result = run_agent(message)
console.print(f"[dim]done in {time.time() - start:.0f}s[/]")

# 1) The validated answer.
console.rule("[bold cyan]triage result")
console.print_json(result.model_dump_json())

# 2) What the code decides to do next.
console.print(f"\n[bold]next step (decided in code):[/] [bold black on green] {next_step(result)} [/]")
