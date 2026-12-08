"""Test: the dynamic budget of the Diagnosis findings text (E5 benchmark 4B.1 variant C, production since 2026-12-02)
against the text of the original rule alone (the "legacy" control of the E5 experiments). Synthetic findings, no database,
no LLM. Since step 4 of the E7 refactor there is no budget selector: the original rule is the first step of the dynamic
budget, _findings_blocks with presented=None, and the legacy text is computed from it here. (The reproduction of the 10
frozen rounds of 4B.1, test_findings_budget_4b1_reproduction.py, is at the tag e7-pre-refactor.)

Run from the repository root:
    python -m agents.diagnosis.tests.test_findings_budget
"""
import inspect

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


def legacy_text(fs):
    """The original rule alone: every passage cut at MAX_PASSAGE_CHARS, findings kept while their blocks fit."""
    return prompts._join(prompts._findings_blocks(fs))


# 4 deepened findings (long and short passages) and 6 that were not deepened: the legacy text is far below 30,000
findings = [deepened(1, 3, [400, 60, 300]), deepened(2, 2, [500, 500]), plain(3), deepened(4, 3, [90, 700, 250]),
            plain(5), deepened(6, 1, [1200]), plain(7), plain(8), plain(9), plain(10)]
legacy = legacy_text(findings)
dynamic = prompts.findings_text(findings)

print("Dynamic budget vs legacy")
checker.check("findings_text is the dynamic text, not the text of the original rule alone; there is no budget selector",
              dynamic != legacy and not hasattr(prompts, "FINDINGS_BUDGET") and not hasattr(prompts, "findings_text_trace")
              and list(inspect.signature(prompts.findings_text).parameters) == ["findings"])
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
checker.check("deterministic (the same text twice)", prompts.findings_text(findings) == dynamic)

limits, presented = prompts._layout(findings)
checker.check("the layout: all the findings presented, a limit for each of the 9 passages (>= 900, some above)",
              presented == len(findings) and len(limits) == 9
              and min(limits.values()) == prompts.MAX_PASSAGE_CHARS < max(limits.values()))
checker.check("the original rule keeps every passage within 900 characters (plus the ' …' marker)",
              all(len(line.split("): ", 1)[1].removesuffix(" …")) <= prompts.MAX_PASSAGE_CHARS for line in lp))

print("\nLarge findings: room shared among the cut passages")
big = [deepened(k, 3, [700, 700, 700]) for k in range(1, 9)]
big_legacy, big_dynamic = legacy_text(big), prompts.findings_text(big)
checker.check("the same findings presented; the dynamic text fills the budget almost to the limit (>= 29,900)",
              lines(big_legacy, "### ") == lines(big_dynamic, "### ") and 29_900 <= len(big_dynamic) <= prompts.MAX_TOTAL_CHARS)
growth = [len(d) - len(l) for l, d in zip(lines(big_legacy, "- Passage"), lines(big_dynamic, "- Passage"))]
checker.check("equal passes: every cut passage grows, and the growths differ by little (word boundaries)",
              min(growth) > 0 and max(growth) - min(growth) < 40)

print("\nLeftover room: shared per finding first, then among that finding's cut passages")
one, four = deepened(1, 1, [3000]), deepened(2, 4, [3000] * 4)  # every passage far above what the room can give
uneven, uneven_legacy = prompts.findings_text([one, four]), legacy_text([one, four])
grow = [len(d) - len(l) for l, d in zip(lines(uneven_legacy, "- Passage"), lines(uneven, "- Passage"))]
checker.check("the text fills the budget and all 5 passages stay cut",
              29_900 <= len(uneven) <= prompts.MAX_TOTAL_CHARS and len(grow) == 5 and all(g > 0 for g in grow)
              and all(l.endswith(" …") for l in lines(uneven, "- Passage")))
checker.check("each finding gets about the same room: the growth of the lone passage ~ the sum of the growths of the other finding's four",
              abs(grow[0] - sum(grow[1:])) < 100 and grow[0] > 2 * max(grow[1:]))
checker.check("inside a finding the cut passages grow about equally", max(grow[1:]) - min(grow[1:]) < 40)

print("\nBoundary case: the legacy text passes 30,000 by its separators and note")
edge = [plain(1), plain(2), plain(3)]


def block_sum(fs):
    return sum(len(b) for b in prompts._findings_blocks(fs) if b.startswith("### "))


edge[1]["title"] = "t" * (prompts.MAX_TOTAL_CHARS - 2 - block_sum(edge[:2]) + len(edge[1]["title"]))  # blocks: 29,998
edge[2]["title"] = "u" * 2000  # does not fit: the legacy rule adds the note
edge_legacy, edge_dynamic = legacy_text(edge), prompts.findings_text(edge)
checker.check("legacy control: the blocks fit (29,998) but the rendered text passes MAX_TOTAL_CHARS, unchanged",
              block_sum(edge[:2]) == 29_998 and len(edge_legacy) > prompts.MAX_TOTAL_CHARS
              and len(lines(edge_legacy, "### ")) == 2)
checker.check("dynamic: the last presented finding goes to the note and the text fits",
              len(edge_dynamic) <= prompts.MAX_TOTAL_CHARS and lines(edge_dynamic, "### ") == lines(edge_legacy, "### ")[:1]
              and edge_dynamic.endswith("(2 more past incidents left out for length)"))

print("\nOther cases")
checker.check("no findings: the same text as the original rule",
              prompts.findings_text([]) == legacy_text([]) == "(the research agent found no past incident)")
short = [deepened(1, 2, [50, 60]), plain(2)]
checker.check("nothing cut: the dynamic text is the text of the original rule", prompts.findings_text(short) == legacy_text(short))
msg = prompts.user_message("d", {}, findings)
checker.check("the Diagnosis user message uses the dynamic text", dynamic in msg and legacy not in msg)

checker.finish()
