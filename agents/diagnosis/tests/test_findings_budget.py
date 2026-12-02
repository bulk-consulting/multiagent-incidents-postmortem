"""Test: the candidate dynamic budget of the Diagnosis findings text (budget "dynamic", E5 benchmark 4B.1 variant C)
against the legacy text (the historical control; the default is "dynamic" since 2026-12-02). Synthetic findings, no database, no LLM.
That production reproduces variant C in the 10 frozen rounds of 4B.1 is checked by
agents/orchestration/tests/test_findings_budget_4b1_reproduction.py (local traces and database).

Run from the repository root:
    python -m agents.diagnosis.tests.test_findings_budget
"""
from agents.diagnosis import prompts
from agents.triage.tests.checks import Checker

checker = Checker()


def words(n, seed):
    return " ".join(f"w{seed}x{i}" for i in range(n))


def deepened(k, n_passages, passage_words):
    return {"post_mortem_id": f"DAN-{k:03d}", "company": f"company {k}", "title": f"title {k}", "deepened": True,
            "summary": words(150, f"s{k}"), "why": words(80, f"y{k}"),
            "passages": [{"section": "s", "query_source": "llm", "content": words(passage_words[j], f"p{k}_{j}")}
                         for j in range(n_passages)]}


def plain(k):
    return {"post_mortem_id": f"DAN-{k:03d}", "company": "c", "title": f"title {k}", "summary": words(40, f"s{k}")}


def lines(text, prefix):
    return [line for line in text.split("\n") if line.startswith(prefix)]


# 4 deepened findings (long and short passages) and 6 that were not deepened: the legacy text is far below 30,000
findings = [deepened(1, 3, [400, 60, 300]), deepened(2, 2, [500, 500]), plain(3), deepened(4, 3, [90, 700, 250]),
            plain(5), deepened(6, 1, [1200]), plain(7), plain(8), plain(9), plain(10)]
legacy = prompts.findings_text(findings, budget="legacy")
dynamic = prompts.findings_text(findings, budget="dynamic")

print("Dynamic budget vs legacy")
checker.check("the default budget is dynamic (the development baseline); legacy is selected explicitly",
              prompts.FINDINGS_BUDGET == "dynamic" and prompts.findings_text(findings) == dynamic
              and prompts.findings_text(findings) != legacy)
checker.check("the rendered dynamic text stays within MAX_TOTAL_CHARS and is longer than the legacy one",
              len(legacy) < len(dynamic) <= prompts.MAX_TOTAL_CHARS)
checker.check("same findings in the same order (headers identical)", lines(legacy, "### ") == lines(dynamic, "### "))
checker.check("summaries and why unchanged (their 600 and 300 limits)",
              lines(legacy, "Summary: ") == lines(dynamic, "Summary: ")
              and lines(legacy, "Why the research agent chose it: ") == lines(dynamic, "Why the research agent chose it: "))
lp, dp = lines(legacy, "- Passage"), lines(dynamic, "- Passage")
checker.check("same passages, in the same order; each dynamic passage starts with its legacy text (minus the ' …' marker)",
              len(lp) == len(dp) == 9 and all(d.startswith(l.removesuffix(" …")) for l, d in zip(lp, dp)))
checker.check("passages within MAX_PASSAGE_CHARS are identical; some cut passages are now shown whole",
              all(l == d for l, d in zip(lp, dp) if not l.endswith(" …"))
              and any(l.endswith(" …") and not d.endswith(" …") for l, d in zip(lp, dp)))
checker.check("deterministic (the same text twice)", prompts.findings_text(findings, budget="dynamic") == dynamic)

trace = prompts.findings_text_trace(findings, budget="dynamic")
passage_limits = [p["limit"] for r in trace["findings"] if r["included"] for p in r["parts"] if p["kind"] == "passage"]
checker.check("the capture records the same rendered text (size), the budget and the per-passage limits (>= 900)",
              trace["rendered"]["chars"] == len(dynamic) and trace["limits"]["budget"] == "dynamic"
              and len(passage_limits) == 9 and min(passage_limits) == prompts.MAX_PASSAGE_CHARS < max(passage_limits))
checker.check("the legacy capture keeps every passage limit at 900",
              all(p["limit"] == 900 for r in prompts.findings_text_trace(findings, budget="legacy")["findings"]
                  for p in r.get("parts", []) if p["kind"] == "passage"))

print("\nLarge findings: room shared among the cut passages")
big = [deepened(k, 3, [700, 700, 700]) for k in range(1, 9)]
big_legacy, big_dynamic = prompts.findings_text(big, budget="legacy"), prompts.findings_text(big, budget="dynamic")
checker.check("the same findings presented; the dynamic text fills the budget almost to the limit (>= 29,900)",
              lines(big_legacy, "### ") == lines(big_dynamic, "### ") and 29_900 <= len(big_dynamic) <= prompts.MAX_TOTAL_CHARS)
growth = [len(d) - len(l) for l, d in zip(lines(big_legacy, "- Passage"), lines(big_dynamic, "- Passage"))]
checker.check("equal passes: every cut passage grows, and the growths differ by little (word boundaries)",
              min(growth) > 0 and max(growth) - min(growth) < 40)

print("\nBoundary case: the legacy text passes 30,000 by its separators and note")
edge = [plain(1), plain(2), plain(3)]


def block_sum(fs):
    return sum(len(b) for b in prompts._findings_blocks(fs) if b.startswith("### "))


edge[1]["title"] = "t" * (prompts.MAX_TOTAL_CHARS - 2 - block_sum(edge[:2]) + len(edge[1]["title"]))  # blocks: 29,998
edge[2]["title"] = "u" * 2000  # does not fit: the legacy rule adds the note
edge_legacy, edge_dynamic = prompts.findings_text(edge, budget="legacy"), prompts.findings_text(edge, budget="dynamic")
checker.check("legacy control: the blocks fit (29,998) but the rendered text passes MAX_TOTAL_CHARS, unchanged",
              block_sum(edge[:2]) == 29_998 and len(edge_legacy) > prompts.MAX_TOTAL_CHARS
              and len(lines(edge_legacy, "### ")) == 2)
checker.check("dynamic: the last presented finding goes to the note and the text fits",
              len(edge_dynamic) <= prompts.MAX_TOTAL_CHARS and lines(edge_dynamic, "### ") == lines(edge_legacy, "### ")[:1]
              and edge_dynamic.endswith("(2 more past incidents left out for length)"))

print("\nOther cases")
try:
    prompts.findings_text(findings, budget="other")
    raised = False
except ValueError:
    raised = True
checker.check("an unknown budget raises ValueError", raised)
checker.check("no findings: the same text in both budgets",
              prompts.findings_text([], budget="dynamic") == prompts.findings_text([], budget="legacy"))
short = [deepened(1, 2, [50, 60]), plain(2)]
checker.check("nothing cut: the dynamic text is the legacy text",
              prompts.findings_text(short, budget="dynamic") == prompts.findings_text(short, budget="legacy"))
msg = prompts.user_message("d", {}, findings)
checker.check("the Diagnosis user message uses the dynamic text by default", dynamic in msg and legacy not in msg)
saved = prompts.FINDINGS_BUDGET
prompts.FINDINGS_BUDGET = "legacy"
try:
    checker.check("FINDINGS_BUDGET = 'legacy' selects the historical text in the user message", legacy in prompts.user_message("d", {}, findings))
finally:
    prompts.FINDINGS_BUDGET = saved
checker.check("restored: the user message is dynamic again", dynamic in prompts.user_message("d", {}, findings))

checker.finish()
