"""Offline tests of the E7 cases (e7_cases): the 12 development cases referenced unchanged, the 4 reserved cases valid, frozen
(provisionally) and of verified provenance, the causal references exact, negative controls for each rule, and the simulated
analyst in Portuguese (the runner's real answer_for, inside the target process through e7_launch: about 15 s). Reads the
evaluated worktree, never writes it; no model, no database, no network.

Run:  <venv python> -I -B e7lab/tests/test_cases.py [--target PATH]
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_cases as cases  # noqa: E402
import e7_launch  # noqa: E402
from e7_check import Checker  # noqa: E402

TARGET = Path(sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else "/home/andre/bulk_projetos/incident-copilot-refactor")
checker = Checker()
git_before = subprocess.run(["git", "-C", str(TARGET), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True).stdout
corpus = cases.load_corpus(TARGET)
dev_reference = json.loads((TARGET / cases.DEV_REFERENCE).read_text(encoding="utf-8"))
reserved_reference = json.loads(cases.RESERVED_REFERENCE.read_text(encoding="utf-8"))

print("1. The text basis")
checker.check("the chunk normalization reproduces the 55 chunk hashes and 146 quotes of the historical reference (built from the database)",
              cases.check_reference(dev_reference, corpus) == []
              and sum(len(i["chunks"]) for i in dev_reference["incidents"]) == 55
              and sum(len(e.get("evidence") or []) for i in dev_reference["incidents"] for e in i["elements"]) == 146)
checker.check("the reserved reference: every quote is the exact slice of its chunk, with its hash",
              cases.check_reference(reserved_reference, corpus) == [] and [i["case_id"] for i in reserved_reference["incidents"]] == ["RSV-01", "RSV-02"])
tampered = copy.deepcopy(reserved_reference)
tampered["incidents"][0]["elements"][0]["evidence"][0]["start"] += 1
checker.check("negative control: a quote whose offsets do not match its chunk is reported", cases.check_reference(tampered, corpus) != [])
tampered = copy.deepcopy(reserved_reference)
tampered["incidents"][1]["elements"][0]["evidence"][0]["quote"] = "a quote that is not in the chunk"
try:
    cases.complete_reference(tampered, corpus)
    refused = False
except ValueError:
    refused = True
checker.check("negative control: building a reference with a quote absent from its chunk is refused", refused)

print("\n2. The development cases")
dev = cases.load_development()
manifest = json.loads(cases.DEV_MANIFEST.read_text(encoding="utf-8"))
checker.check("12 cases, none presented as an independent sample, the warning stated",
              len(dev) == 12 and all(c["independent_sample"] is False and c["split"] == "development" for c in dev)
              and "NOT an independent sample" in manifest["warning"])
checker.check("referenced by path and SHA-256 of the unchanged historical files (no copy)",
              all(cases.sha256_file(TARGET / c["file"]) == c["sha256"] for c in dev) and not list((LAB / "cases").glob("DAN-*")))
checker.check("acceptable_incident_ids is its own field (here [case_id], the case being a rewrite of that post-mortem)",
              all(c["e7_expected"]["acceptable_incident_ids"] == [c["case_id"]] for c in dev))
annotated = sorted(c["case_id"] for c in dev if c["references"]["causal_annotation"])
checker.check("per-metric references recorded: 8 annotated cases (quote coverage), 12 with a root cause (J3)",
              annotated == ["DAN-018", "DAN-104", "DAN-121", "DAN-125", "DAN-145", "DAN-164", "DAN-197", "DAN-211"]
              and all(c["references"]["causal_reference_root_cause"] for c in dev)
              and sum(c["references"]["evidence_quotes"] for c in dev) == 146, str(annotated))
checker.check("the manifest is exactly what the builder computes now (nothing edited by hand, sources unchanged)",
              manifest == json.loads(json.dumps(cases.development_manifest(TARGET))))
by_id = {c["case_id"]: c for c in dev}
checker.check("no development case requires a question first; only DAN-121 (inconclusive post-mortem) has a confidence limit",
              all(c["e7_expected"]["must_ask_first"] == [] for c in dev)
              and {c["case_id"]: c["e7_expected"]["max_confidence"] for c in dev if c["e7_expected"]["max_confidence"]} == {"DAN-121": "medium"}
              and by_id["DAN-145"]["references"]["post_mortem_conclusiveness"] == "partially_conclusive")
checker.check("the limitations of the 12 historical cases are stated (flexible expectations, only the case as acceptable, tuned on them)",
              len(manifest["limitations"]) == 5 and any("flexible" in x for x in manifest["limitations"])
              and any("regression results" in x for x in manifest["limitations"]))

print("\n3. The reserved cases")
reserved = cases.load_reserved()
checker.check("four cases, one per family, Portuguese included", len(reserved) == 4
              and {c["family"] for c in reserved} == set(cases.FAMILIES) and {c["language"] for c in reserved} == {"en", "pt"})
checker.check("each is valid: runner shape (complete_message, 5 analyst lines, discovered_later), no leak, sound expectations",
              all(cases.validate_reserved_case(c) == [] for c in reserved), str([cases.validate_reserved_case(c) for c in reserved]))
checker.check("routes, simulated answers, acceptable incidents and references were defined in advance for every case",
              all(c["e7_expected"]["routes"]["conversation"] and c["e7_expected"]["routes"]["complete"] for c in reserved)
              and [c["e7_expected"]["acceptable_incident_ids"] for c in reserved] == [["DAN-095", "DAN-120"], ["DAN-080"], [], []])
checker.check("provenance verified: acceptable incidents in the corpus and never a development target; abstention basis absent "
              "from the corpus; related incident open", cases.provenance_checks(TARGET) == [], str(cases.provenance_checks(TARGET)))
checker.check("separated from the development cases (own folder, own manifest, no overlap of ids or incidents)",
              not ({c["case_id"] for c in reserved} & {c["case_id"] for c in dev})
              and not ({i for c in reserved for i in c["e7_expected"]["acceptable_incident_ids"]} & {c["case_id"] for c in dev}))
frozen = json.loads(cases.RESERVED_MANIFEST.read_text(encoding="utf-8"))
checker.check("frozen: the manifest holds the hash of every reserved file and of their sources in the target, and the rule not to use them",
              frozen["files"] == cases.reserved_manifest(TARGET)["files"] and len(frozen["files"]) == 6
              and any("never used to choose" in r for r in frozen["rules"]))
checker.check("the freeze is PROVISIONAL (definitive after the human review), and no execution of the reserve is recorded",
              frozen["freeze"]["status"] == "provisional" and "not done" in frozen["freeze"]["definitive_after"]
              and frozen["executions_of_the_reserve"].startswith("none"))
checker.check("the reserve is described as four new scenarios selected on purpose, with the exposure limits stated",
              frozen["description"] == "quatro cenários novos, selecionados intencionalmente, com alvos reservados"
              and any("RECUPERADOS" in e for e in frozen["exposure"]) and any("INC-041" in e for e in frozen["exposure"])
              and any("literal" in e for e in frozen["exposure"]))
review = cases.REVIEW_DOC.read_text(encoding="utf-8")
checker.check("the human review document: current, one section per case with inputs, answers, routes, reference and criteria; "
              "the review NOT declared done", review == cases.review_document() and all(f"## RSV-0{k}" in review for k in range(1, 5))
              and "PENDENTE" in review and review.count("- [ ]") == 20 and "- [x]" not in review
              and frozen["review_document_sha256"] == cases.sha256_file(cases.REVIEW_DOC))
rsv = {c["case_id"]: c for c in reserved}
checker.check("RSV-02 requires the question first only in the conversation mode (the complete mode gives the whole message)",
              rsv["RSV-02"]["e7_expected"]["must_ask_first"] == ["conversation"]
              and [c["e7_expected"]["must_ask_first"] for c in reserved].count([]) == 3)
checker.check("RSV-03: abstention is the final decision, low-confidence hypotheses allowed, a fallback is not an abstention",
              rsv["RSV-03"]["e7_expected"]["max_confidence"] == "low" and "LOW confidence are allowed" in rsv["RSV-03"]["e7_expected"]["abstention_rule"]
              and "fallback is not an abstention" in rsv["RSV-03"]["e7_expected"]["abstention_rule"])
e04 = next(e for i in reserved_reference["incidents"] for e in i["elements"] if e["element_id"] == "DAN-095.E04")
checker.check("DAN-095.E04 fixed: the part says the foreign key predates the lint (as its quote), not the reverse",
              "anterior ao lint" in e04["parts"][0]["description"] and "predated our linting" in e04["evidence"][0]["quote"]
              and "lint anterior" not in json.dumps(e04, ensure_ascii=False))
checker.check("the whole verification passes", cases.verify(TARGET) == [], str(cases.verify(TARGET)))

print("\n4. Negative controls of the case rules")
base = reserved[0]


def problems_with(change):
    case = copy.deepcopy(base)
    change(case)
    return cases.validate_reserved_case(case)


checker.check("the root cause leaking into what the analyst says is refused",
              any("leaks" in p for p in problems_with(lambda c: c["conversation"][4].update(analyst=c["discovered_later"]["root_cause"]))))
checker.check("an incident id in what the analyst says is refused",
              any("incident id" in p for p in problems_with(lambda c: c["conversation"][0].update(analyst="Looks like DAN-095 again"))))
checker.check("an abstention case with acceptable incidents is refused",
              any("abstention" in p for p in problems_with(lambda c: c["e7_expected"].update(abstention_expected=True))))
checker.check("a related-incident outcome without the expected investigation is refused",
              any("related_incident outcome" in p for p in problems_with(lambda c: c["e7_expected"].update(acceptable_outcomes=["related_incident"]))))
checker.check("a route with an unknown token, or an unknown outcome, is refused",
              any("unknown tokens" in p for p in problems_with(lambda c: c["e7_expected"]["routes"]["conversation"].append(["triage magic"])))
              and any("unknown outcome" in p for p in problems_with(lambda c: c["e7_expected"].update(acceptable_outcomes=["success"]))))
checker.check("a conversation without the four scripted answers is refused",
              any("5 analyst lines" in p for p in problems_with(lambda c: c["conversation"].pop())))
checker.check("must_ask_first that is not a list of start modes, or that a route of its mode contradicts, is refused",
              any("list of start modes" in p for p in problems_with(lambda c: c["e7_expected"].update(must_ask_first=True)))
              and any("does not start with a question" in p for p in problems_with(lambda c: c["e7_expected"].update(must_ask_first=["complete"]))))
checker.check("a primary incident outside the acceptable ones, or an unknown confidence limit, is refused",
              any("primary_incident_id" in p for p in problems_with(lambda c: c["e7_expected"].update(primary_incident_id="DAN-104")))
              and any("max_confidence" in p for p in problems_with(lambda c: c["e7_expected"].update(max_confidence="certain"))))
work = Path(tempfile.mkdtemp(prefix="e7lab_cases_test_"))
shutil.copytree(cases.RESERVED, work / "reserved")
saved = (cases.RESERVED, cases.RESERVED_MANIFEST, cases.RESERVED_REFERENCE, cases.REVIEW_DOC)
cases.RESERVED, cases.RESERVED_MANIFEST, cases.RESERVED_REFERENCE, cases.REVIEW_DOC = (
    work / "reserved", work / "reserved" / "reserved_manifest.json", work / "reserved" / "causal_reference_reserved.json",
    work / "reserved" / "REVISAO_HUMANA_RESERVA.md")
try:
    changed = work / "reserved" / "RSV-02_rewrite.json"
    changed.write_text(changed.read_text(encoding="utf-8").replace("15 segundos", "16 segundos"), encoding="utf-8")
    after_edit = cases.verify(TARGET)
    data = json.loads((work / "reserved" / "RSV-01_rewrite.json").read_text(encoding="utf-8"))
    data["e7_expected"]["acceptable_incident_ids"] = ["DAN-104"]
    (work / "reserved" / "RSV-01_rewrite.json").write_text(json.dumps(data), encoding="utf-8")
    after_target = cases.provenance_checks(TARGET)
    data = json.loads((work / "reserved" / "RSV-03_rewrite.json").read_text(encoding="utf-8"))
    data["provenance"]["basis"] = "corpus post-mortem DAN-184"
    (work / "reserved" / "RSV-03_rewrite.json").write_text(json.dumps(data), encoding="utf-8")
    after_basis = cases.provenance_checks(TARGET)
finally:
    cases.RESERVED, cases.RESERVED_MANIFEST, cases.RESERVED_REFERENCE, cases.REVIEW_DOC = saved
checker.check("a reserved file edited after the freeze is detected, and the review document is then out of date",
              "a reserved file changed after it was frozen" in after_edit and any("review document" in p for p in after_edit))
checker.check("an acceptable incident that was a development target (DAN-104) is detected",
              any("DAN-104 was a development target" in p for p in after_target), str(after_target))
checker.check("an abstention case based on an incident that IS in the corpus is detected",
              any("abstention basis" in p for p in after_basis), str(after_basis))

print("\n5. The simulated analyst in Portuguese (lab only: e7_run.use_pt_analyst; the runner's real answer_for)")
tmp = Path(tempfile.mkdtemp(prefix="e7lab_pt_analyst_"))
(tmp / "out").mkdir()
(tmp / "tmp").mkdir()
run = e7_launch.launch(TARGET, ("--out-root", str(tmp / "out"), "script", str(LAB / "tests" / "scripts" / "pt_analyst.py"), "pt.json"),
                       tmp / "tmp")
pt = json.loads((tmp / "out" / "pt.json").read_text(encoding="utf-8")) if (tmp / "out" / "pt.json").exists() else {}
checker.check("the script ran inside the target process, offline (exit 0, target intact)", run["returncode"] == 0 and run["intact"] and pt,
              f"rc={run['returncode']}")
script = pt.get("script", {})
checker.check("WITHOUT it, the timing question falls back to the service line (the others match only by chance: 'deploy', "
              "'observ' are also English keywords)", [a["topics"] for a in pt.get("portuguese_before", [])]
              == [["service"], ["trigger"], ["service"], ["symptoms"], ["service"]], str([a["topics"] for a in pt.get("portuguese_before", [])]))
expected_topics = [["service"], ["trigger"], ["timing"], ["symptoms"], ["service", "trigger"]]
after = pt.get("portuguese_after", [])
checker.check("WITH it, each Portuguese question gets the scripted answer of its topic (topics and the delivered text)",
              [a["topics"] for a in after] == expected_topics
              and [a["answer"] for a in after] == [" ".join(script[t] for t in ts) for ts in expected_topics],
              str([a["topics"] for a in after]))
checker.check("WITHOUT the option the English answers are the runner's original ones (the path English cases use)",
              [a["topics"] for a in pt.get("english_before", [])]
              == [["service", "timing"], ["trigger"], ["timing"], ["symptoms"], ["service"], ["symptoms"]],
              str([a["topics"] for a in pt.get("english_before", [])]))
checker.check("WITH the option an English answer can change ('Did the failover finish?': symptoms → trigger + symptoms): so it is "
              "enabled only for Portuguese cases, in their own launch, and documented so",
              pt.get("english_after", [{}] * 6)[5].get("topics") == ["trigger", "symptoms"] and pt.get("english_lists_kept") is True
              and pt.get("english_before")[:5] == pt.get("english_after")[:5]
              and "ONLY for Portuguese cases" in (LAB / "e7_run.py").read_text(encoding="utf-8")
              and "separate subprocess" in (LAB / "README.md").read_text(encoding="utf-8"))

git_after = subprocess.run(["git", "-C", str(TARGET), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True).stdout
checker.check("the evaluated worktree is untouched (git status identical and empty)", git_before == git_after == "")
checker.finish()
