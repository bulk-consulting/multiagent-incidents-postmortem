"""The cases of the E7 evaluation: the 12 historical development/regression cases and the 4 reserved cases (E2).

Standard library only. The evaluated worktree is read, never written; the lab's files are under e7lab/cases/.

    development   the 12 reworded post-mortems of agents/orchestration/experiments/postmortems/ (used while the E5 system was
                  built: NOT an independent sample). They are referenced by path and SHA-256, never copied or changed.
                  cases/development_cases.json says, per case, which references exist for which metric.
    reserved      cases/reserved/RSV-0x_rewrite.json: four episodes of four families (direct diagnosis, clarification needed,
                  abstention appropriate, related open incident): four new scenarios, selected on purpose, with reserved
                  targets (not an absolutely independent sample: see EXPOSURE). Same shape as the runner's cases
                  (complete_message, conversation[5], discovered_later) plus `provenance` and `e7_expected`. Their bytes are
                  frozen DEFINITIVELY (2026-12-08) in cases/reserved/reserved_manifest.json after the review recorded in
                  cases/reserved/REVISAO_HUMANA_RESERVA.md. They have NOT been run and must never be used to choose or tune
                  an improvement.

`e7_expected` (both splits): acceptable_incident_ids (separate from case_id: the runner assumes expected incident == case_id),
primary_incident_id (the exact incident; the causal annotation and its coverage are of this one), acceptable_outcomes (the
report kind / runner outcome), expected_related_incident_id, must_ask_first (the start modes in which the first turn must be a
question of the Triage), abstention_expected, max_confidence (optional: the highest hypothesis confidence the reference allows)
and `routes`: per start mode, a list of alternatives; an alternative is one regular expression per turn (one graph invocation),
matched in full against the turn's tokens (triage, ask_analyst, related_incident, research, diagnosis, report).

    python3 -I e7lab/e7_cases.py build  --target <worktree>   writes development_cases.json, completes the reserved causal
                                                               reference (offsets, hashes) and freezes reserved_manifest.json
    python3 -I e7lab/e7_cases.py verify --target <worktree>   checks everything again (exit 1 on any problem)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
CASES = LAB / "cases"
RESERVED = CASES / "reserved"
DEV_MANIFEST = CASES / "development_cases.json"
RESERVED_MANIFEST = RESERVED / "reserved_manifest.json"
RESERVED_REFERENCE = RESERVED / "causal_reference_reserved.json"
RESERVED_SPEC = RESERVED / "causal_reference_reserved.spec.json"

# in the evaluated worktree (read only)
DEV_CASES_DIR = "agents/orchestration/experiments/postmortems"
DEV_REFERENCE = "agents/orchestration/experiments/datasets/causal_evidence_reference.json"
CORPUS = "datasets/danluu-ingestion/data/chunks/danluu_chunks.jsonl"
CATALOG = "datasets/danluu-ingestion/data/catalog.csv"
INVESTIGATIONS = "agents/triage/data/investigations.json"
QUESTION_SETS = ("agents/research/experiments/questions_e2_full.json", "agents/research/experiments/questions_hard.json",
                 "agents/research/experiments/questions_symptom_e2.json", "rag/e3/avaliacao/perguntas.json")

TOKENS = ("triage", "ask_analyst", "related_incident", "research", "diagnosis", "report")
OUTCOMES = ("diagnosis", "inconclusive", "related_incident", "questions", "paused_for_analyst", "no_report")
FAMILIES = ("direct_diagnosis", "clarification_needed", "abstention_appropriate", "related_open_incident")
MODES = ("conversation", "complete")
CONFIDENCE = ("low", "medium", "high")
REVIEW_DOC = RESERVED / "REVISAO_HUMANA_RESERVA.md"
# The recorded approval of the reserved cases (rendered in the review document and the manifest; changing it changes both).
REVIEW_APPROVAL = {
    "approved_by": "André", "date": "2026-12-08",
    "how": "aprovação de André, com assistência de IA e conferências técnicas independentes do Codex",
    "not_claimed": "esta aprovação não é uma validação humana independente nem uma demonstração empírica da qualidade do sistema: "
                   "é a aprovação, por quem responsabiliza o projeto, dos quatro casos e dos critérios como planejados, com as "
                   "limitações documentadas (limites de exposição, notas de cada caso e limites da inspeção do corpus)",
    "scope": "entradas, respostas simuladas, rotas e desfechos esperados, referências causais e critérios de aceitação dos quatro casos, "
             "nos itens aplicáveis a cada um"}
REVIEW_ITEMS = ("a entrada não revela a causa (nem parafraseada) e é plausível para um analista",
                "as respostas simuladas correspondem às perguntas prováveis de cada tema",
                "as rotas e os desfechos esperados estão corretos",
                "a referência causal confere com a fonte (citações, partes, papéis)",
                "os critérios de aceitação são justos")
# item index -> note, per case. Not applicable: the item does not exist for the case. Reservation: approved with a documented limit.
REVIEW_NOT_APPLICABLE = {("RSV-04", 3): "o caso não tem referência causal: a expectativa é encaminhar ao INC-041, conferido contra o registro "
                                        "da investigação (origem dos dados da simulação acima)"}
REVIEW_RESERVATIONS = {("RSV-03", 3): "a referência é uma frase do catálogo (sem citações, partes ou papéis): conferida só como "
                                      "descrição limitada, usada em modo contradiction_only",
                       ("RSV-03", 2): "o desfecho inconclusivo é uma expectativa experimental predefinida, não uma certeza sobre o corpus"}
# What the reserve is, and what it is not (written in the manifest and in the human review document).
RESERVE_DESCRIPTION = "quatro cenários novos, selecionados intencionalmente, com alvos reservados"
EXPOSURE = [
    "não é uma amostra absolutamente independente: os quatro cenários foram escolhidos de propósito, pela equipe que "
    "construiu o sistema",
    "DAN-095, DAN-120 e DAN-080 aparecem em arquivos históricos de resultados do alvo (agents/orchestration/experiments/"
    "results/) como candidatos RECUPERADOS em execuções de desenvolvimento de outros casos; nunca foram o incidente esperado "
    "de um conjunto de perguntas ou caso, e não são citados em código, prompts, skills ou testes versionados",
    "DAN-095 e DAN-174 também aparecem em agents/orchestration/tests/fixtures/baseline_artifacts_53b4c2d.json, apenas como "
    "caminhos de arquivos do dataset numa lista de hashes",
    "INC-041 está na listagem de investigações abertas que a ferramenta da Triagem devolve (agents/triage/data/"
    "investigations.json); por isso aparece em snapshots, replays e walkthroughs de outros casos; nunca foi o incidente "
    "relacionado ESPERADO",
    "o detector de vazamento (validate_reserved_case) só pega o texto literal da causa e ids literais de incidentes no que o "
    "analista simulado diz; uma paráfrase da causa não é detectada (fica para a revisão humana)",
]
# the development cases: the runner's own success criterion (e2e_success: a diagnosis citing the expected incident), after any
# number of analyst answers (at most MAX_ANALYST_ROUNDS = 3 in the graph). Not validated case by case.
DEV_TURN = r"triage( research diagnosis){0,3} ask_analyst"  # the Triage, or the Diagnosis, asks the analyst
DEV_FINAL = r"triage research diagnosis( research diagnosis){0,2} report"
DEV_ROUTES = [[DEV_FINAL], [DEV_TURN, DEV_FINAL], [DEV_TURN, DEV_TURN, DEV_FINAL], [DEV_TURN, DEV_TURN, DEV_TURN, DEV_FINAL]]

# The chunk text the agents receive: rag/busca.py _secao_e_texto removes this header and strips. (Not imported: rag.busca
# loads the embedding model and psycopg.) test_cases.py checks it reproduces the 55 chunk hashes of the historical reference.
HEADER = re.compile(r"\ACompany: [^\n]*\n+")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalize_chunk(content: str) -> str:
    return HEADER.sub("", content, count=1).strip()


def load_corpus(target) -> dict:
    """chunk_id -> {"incident": catalog_id, "text": normalized text}."""
    out = {}
    with open(Path(target) / CORPUS, encoding="utf-8") as handle:
        for line in handle:
            chunk = json.loads(line)
            out[chunk["chunk_id"]] = {"incident": chunk["catalog_id"], "text": normalize_chunk(chunk["text"])}
    return out


def complete_reference(spec: dict, corpus: dict) -> dict:
    """The spec with start/end/quote_sha256 per evidence and the hashes of every chunk used. A quote must occur exactly once."""
    out = json.loads(json.dumps(spec))
    for incident in out["incidents"]:
        chunks = {}
        for element in incident["elements"]:
            for evidence in element["evidence"]:
                text = corpus[evidence["chunk_id"]]["text"]
                if text.count(evidence["quote"]) != 1:
                    raise ValueError(f"{element['element_id']}: quote found {text.count(evidence['quote'])} times in {evidence['chunk_id']}")
                start = text.index(evidence["quote"])
                evidence.update(start=start, end=start + len(evidence["quote"]), quote_sha256=sha256_text(evidence["quote"]))
                chunks[evidence["chunk_id"]] = {"normalized_sha256": sha256_text(text), "normalized_chars": len(text)}
        incident["chunks"] = dict(sorted(chunks.items()))
    return out


def check_reference(reference: dict, corpus: dict) -> list[str]:
    """Every quote is the slice [start, end) of its chunk, with its hash; every chunk hash matches."""
    problems = []
    for incident in reference["incidents"]:
        for chunk_id, h in incident.get("chunks", {}).items():
            if chunk_id not in corpus or sha256_text(corpus[chunk_id]["text"]) != h["normalized_sha256"]:
                problems.append(f"{incident['incident_id']}: chunk {chunk_id} missing or changed")
        for element in incident["elements"]:
            for ev in element.get("evidence") or []:
                text = corpus.get(ev["chunk_id"], {}).get("text", "")
                if text[ev["start"]:ev["end"]] != ev["quote"] or sha256_text(ev["quote"]) != ev["quote_sha256"]:
                    problems.append(f"{element['element_id']}: quote does not match {ev['chunk_id']}[{ev['start']}:{ev['end']}]")
    return problems


def references_by_incident(target) -> dict:
    """incident id -> causal annotation, from the historical reference (8) and the reserved one (2)."""
    out = {i["incident_id"]: i for i in json.loads((Path(target) / DEV_REFERENCE).read_text(encoding="utf-8"))["incidents"]}
    if RESERVED_REFERENCE.exists():
        out.update({i["incident_id"]: i for i in json.loads(RESERVED_REFERENCE.read_text(encoding="utf-8"))["incidents"]})
    return out


def development_manifest(target) -> dict:
    """The 12 historical cases, referenced by path and hash, with the references each metric can use."""
    target = Path(target)
    annotated = {i["incident_id"]: i for i in json.loads((target / DEV_REFERENCE).read_text(encoding="utf-8"))["incidents"]}
    cases = []
    for path in sorted((target / DEV_CASES_DIR).glob("*_rewrite.json")):
        case_id = path.name.split("_")[0]
        case = json.loads(path.read_text(encoding="utf-8"))
        root_cause = (case.get("discovered_later") or {}).get("root_cause")
        ref = annotated.get(case_id)
        # an inconclusive post-mortem does not allow a high-confidence cause (DAN-121); else no limit
        max_confidence = "medium" if ref and ref["post_mortem_conclusiveness"] == "inconclusive" else None
        elements = ref["elements"] if ref else []
        cases.append({
            "case_id": case_id, "split": "development", "independent_sample": False, "language": "en",
            "file": f"{DEV_CASES_DIR}/{path.name}", "sha256": sha256_file(path),
            "e7_expected": {
                "acceptable_incident_ids": [case_id], "primary_incident_id": case_id,
                "acceptable_outcomes": ["diagnosis"], "expected_related_incident_id": None, "must_ask_first": [],
                "abstention_expected": False, "max_confidence": max_confidence,
                "routes": {"conversation": DEV_ROUTES, "complete": DEV_ROUTES},
                "causal_reference": f"{DEV_REFERENCE}#{case_id}" if ref else None,
                "expectation_source": "run_e7_eval.py e2e_success criterion (a diagnosis citing the case's own post-mortem); "
                                      "not validated case by case"},
            "references": {
                "documentary_recall": "exact = acceptable = [case_id] (the case is a rewrite of that post-mortem)",
                "post_mortem_conclusiveness": ref["post_mortem_conclusiveness"] if ref else None,
                "causal_reference_root_cause": bool(root_cause),
                "causal_annotation": bool(ref),
                "evidence_quotes": sum(len(e.get("evidence") or []) for e in elements),
                "essential_elements": sum(e.get("importance") == "essential" for e in elements),
                "decisions": "outcome only (no hand-written route per turn)",
            }})
    return {"name": "e7_development_cases", "split": "development",
            "warning": "used while the E5 system was developed and tuned: a development/regression set, NOT an independent sample",
            "limitations": [
                "the expectations are the runner's flexible e2e criterion (a diagnosis citing the case's own post-mortem, routes "
                "with 0 to 3 questions and up to 3 research rounds), not hand-written per case: a wrong route that ends in that "
                "diagnosis passes route_correct",
                "the only acceptable incident is the case itself: a causally equivalent alternative counts as a miss",
                "no case expects a question first, an abstention or a related incident: those decisions are only tested by "
                "the reserved cases (one case each)",
                "only 8 of 12 have a causal annotation; DAN-121 (inconclusive) and DAN-145 (partially conclusive) have "
                "undetermined elements that J3 must not judge as right or wrong",
                "the system was tuned on these cases: their results are regression results, not an estimate of quality"],
            "source_commit_files": {DEV_REFERENCE: sha256_file(target / DEV_REFERENCE)},
            "metrics_applicability": {
                "documentary_recall_exact_and_acceptable_with_position": "12 of 12 (exact = acceptable)",
                "overconfidence": "1 of 12 (DAN-121, inconclusive post-mortem: at most medium)",
                "reference_quote_coverage_retrieved_and_presented": f"{len(annotated)} of 12 (annotated: {sorted(annotated)})",
                "causal_correctness_J3": f"{sum(c['references']['causal_reference_root_cause'] for c in cases)} of 12 (discovered_later.root_cause)",
                "decisions_and_routes": "12 of 12, outcome only (expected: diagnosis)",
                "related_incident": "0 of 12"},
            "cases": cases}


def load_reserved() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESERVED.glob("RSV-*_rewrite.json"))]


def load_development() -> list[dict]:
    return json.loads(DEV_MANIFEST.read_text(encoding="utf-8"))["cases"]


def validate_expected(case_id: str, expected: dict) -> list[str]:
    problems = []
    for key in ("acceptable_incident_ids", "primary_incident_id", "acceptable_outcomes", "routes", "must_ask_first", "abstention_expected"):
        if key not in expected:
            problems.append(f"{case_id}: e7_expected.{key} missing")
    if problems:
        return problems
    if not isinstance(expected["must_ask_first"], list) or set(expected["must_ask_first"]) - set(MODES):
        problems.append(f"{case_id}: must_ask_first must be a list of start modes {MODES}")
    if expected.get("max_confidence") not in (None, *CONFIDENCE):
        problems.append(f"{case_id}: max_confidence must be one of {CONFIDENCE}")
    primary = expected["primary_incident_id"]
    if (primary is None) != (not expected["acceptable_incident_ids"]) or (primary and primary not in expected["acceptable_incident_ids"]):
        problems.append(f"{case_id}: primary_incident_id must be one of acceptable_incident_ids (null when there is none)")
    if case_id in expected["acceptable_incident_ids"] and not case_id.startswith("DAN-"):
        problems.append(f"{case_id}: a case id is not an incident id")
    if any(o not in OUTCOMES for o in expected["acceptable_outcomes"]):
        problems.append(f"{case_id}: unknown outcome in {expected['acceptable_outcomes']}")
    for start in ("conversation", "complete"):
        for alternative in expected["routes"].get(start) or [None]:
            if not alternative:
                problems.append(f"{case_id}: routes.{start} empty")
                continue
            for pattern in alternative:
                try:
                    re.compile(pattern)
                except re.error as error:
                    problems.append(f"{case_id}: bad route pattern {pattern!r}: {error}")
                if set(re.findall(r"[a-z_]+", pattern)) - set(TOKENS):
                    problems.append(f"{case_id}: route pattern uses unknown tokens: {pattern!r}")
    if expected["abstention_expected"] and expected["acceptable_incident_ids"]:
        problems.append(f"{case_id}: an abstention case cannot have acceptable incidents")
    if "related_incident" in expected["acceptable_outcomes"] and not expected.get("expected_related_incident_id"):
        problems.append(f"{case_id}: related_incident outcome without expected_related_incident_id")
    for start in expected["must_ask_first"] if isinstance(expected["must_ask_first"], list) else []:
        if any(not alt[0].startswith("triage ask_analyst") for alt in expected["routes"].get(start) or []):
            problems.append(f"{case_id}: must_ask_first in {start} but a route of that mode does not start with a question")
    return problems


def validate_reserved_case(case: dict) -> list[str]:
    cid = case.get("case_id", "?")
    problems = [f"{cid}: {k} missing" for k in ("case_id", "split", "family", "language", "provenance", "complete_message",
                                                  "conversation", "discovered_later", "e7_expected") if k not in case]
    if problems:
        return problems
    if case["split"] != "reserved" or case["family"] not in FAMILIES or case["language"] not in ("en", "pt"):
        problems.append(f"{cid}: split/family/language invalid")
    conversation = case["conversation"]
    if len(conversation) != 5 or any(not (turn.get("analyst") or "").strip() for turn in conversation):
        problems.append(f"{cid}: conversation must have 5 analyst lines (first message + service, trigger, timing, symptoms)")
    visible = json.dumps([case["complete_message"], conversation, case.get("visible_during_incident")], ensure_ascii=False)
    root = (case["discovered_later"] or {}).get("root_cause")
    if root and root in visible:
        problems.append(f"{cid}: the root cause leaks into the visible part")
    if re.search(r"DAN-\d{3}|INC-\d{3}", visible):
        problems.append(f"{cid}: an incident id appears in what the analyst says")
    return problems + validate_expected(cid, case["e7_expected"])


def provenance_checks(target) -> list[str]:
    """The reserved cases' sources: acceptable incidents are corpus incidents never used as a target in development; the
    abstention case is a catalog entry absent from the corpus; the related case points to an open investigation never used
    as the expected related incident."""
    target = Path(target)
    corpus_incidents = {c["incident"] for c in load_corpus(target).values()}
    catalog = {r["catalog_id"] for r in csv.DictReader(open(target / CATALOG, encoding="utf-8"))}
    targets = set()
    for name in QUESTION_SETS:
        data = json.loads((target / name).read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
        targets |= {i for q in items for i in q.get("esperado") or []}
    targets |= {p.name.split("_")[0] for p in (target / DEV_CASES_DIR).glob("*_rewrite.json")}
    investigations = {i["incident_id"]: i for i in json.loads((target / INVESTIGATIONS).read_text(encoding="utf-8"))}
    problems = []
    for case in load_reserved():
        exp, cid = case["e7_expected"], case["case_id"]
        for i in exp["acceptable_incident_ids"]:
            if i not in corpus_incidents:
                problems.append(f"{cid}: acceptable incident {i} is not in the corpus")
            if i in targets:
                problems.append(f"{cid}: acceptable incident {i} was a development target")
        if case["family"] == "abstention_appropriate":
            basis = re.findall(r"DAN-\d{3}", case["provenance"]["basis"])
            if not basis or basis[0] in corpus_incidents or basis[0] not in catalog:
                problems.append(f"{cid}: the abstention basis must be a catalog entry absent from the corpus")
        related = exp.get("expected_related_incident_id")
        if related and (related not in investigations or investigations[related]["status"] != "open"):
            problems.append(f"{cid}: {related} is not an open investigation")
    return problems


def reserved_manifest(target) -> dict:
    files = sorted(p for p in RESERVED.glob("*.json") if p.name != RESERVED_MANIFEST.name)
    return {"name": "e7_reserved_cases", "split": "reserved", "description": RESERVE_DESCRIPTION,
            "freeze": {"status": "definitive", "date": "2026-12-08", "first_freeze": "2026-12-07 (provisional)",
                       "approval": REVIEW_APPROVAL,
                       "history": ["2026-12-07 first freeze (E2)",
                                   "2026-12-07 re-frozen after the Codex E2 review: DAN-095.E04 part fixed, RSV-02 question "
                                   "first only in conversation, RSV-03 abstention rule and max_confidence",
                                   "2026-12-08 methodological adjustments after the preliminary human review (still provisional): "
                                   "DAN-095 E02/E05 aligned and MySQL removed from the RSV-01 answer; DAN-080 E01 (heavily used tables) "
                                   "and E05 (split schema changes) completed; RSV-03 inputs without pinned packages / upstream package "
                                   "updates, abstention rationale rewritten, semantic neighbours DAN-173/DAN-146/DAN-184, max_confidence "
                                   "medium; RSV-04 simulation details documented; routes allow intermediate analyst turns (up to "
                                   "MAX_ANALYST_ROUNDS) asked by the Triage or the Diagnosis",
                                   "2026-12-08 review closed and freeze made DEFINITIVE: the reserved files, the reference and the criteria "
                                   "are unchanged from the preceding step; only this manifest and the review document record the approval"]},
            "executions_of_the_reserve": "none: no reserved case was run by the multi-agent system, offline or with the model",
            "exposure": EXPOSURE,
            "rules": ["never run before the system version to evaluate is frozen; NOT run in E2",
                      "never used to choose, tune or compare improvements during development",
                      "any change to these files changes their hash below and must be reported"],
            "selection_criteria": ["acceptable incidents: in the 212-incident corpus; never the expected incident of a question set "
                                   "(questions_e2_full, questions_hard, questions_symptom_e2, rag/e3 perguntas) or of the 12 cases; "
                                   "not named in tracked code, prompts, skills or tests (they appear in historical result files as "
                                   "retrieved candidates and in a fixture's list of dataset file hashes: see exposure)",
                                   "abstention: a catalog entry whose exact post-mortem is absent from the corpus; the inconclusive outcome is an experimental "
                                   "expectation set in advance from a partial inspection (three neighbours with different mechanisms; "
                                   "whether another analogue exists is undetermined), not a certainty about every corpus document",
                                   "related incident: an open investigation of the triage fixture that no test or scenario used as "
                                   "the expected related incident"],
            "target_files": {name: sha256_file(Path(target) / name) for name in (CORPUS, CATALOG, INVESTIGATIONS)},
            "files": {p.name: sha256_file(p) for p in files},
            "review_document_sha256": sha256_file(REVIEW_DOC) if REVIEW_DOC.exists() else None}


def verify(target) -> list[str]:
    target = Path(target)
    corpus = load_corpus(target)
    problems = []
    for case in load_reserved():
        problems += validate_reserved_case(case)
    for case in load_development():
        problems += validate_expected(case["case_id"], case["e7_expected"])
        if sha256_file(target / case["file"]) != case["sha256"]:
            problems.append(f"{case['case_id']}: the historical case file changed")
    problems += check_reference(json.loads(RESERVED_REFERENCE.read_text(encoding="utf-8")), corpus)
    problems += check_reference(json.loads((target / DEV_REFERENCE).read_text(encoding="utf-8")), corpus)
    problems += provenance_checks(target)
    manifest = json.loads(RESERVED_MANIFEST.read_text(encoding="utf-8"))
    current = reserved_manifest(target)
    if manifest["files"] != current["files"]:
        problems.append("a reserved file changed after it was frozen")
    if manifest["target_files"] != current["target_files"]:
        problems.append("a source file of the reserved cases changed in the target")
    if len(load_reserved()) != 4 or {c["family"] for c in load_reserved()} != set(FAMILIES):
        problems.append("the reserve must have exactly one case of each of the four families")
    if not any(c["language"] == "pt" for c in load_reserved()):
        problems.append("the reserve must include Portuguese")
    if not REVIEW_DOC.exists() or REVIEW_DOC.read_text(encoding="utf-8") != review_document():
        problems.append("the human review document is missing or not what the builder writes from the reserved files")
    if manifest.get("executions_of_the_reserve", "").split(":")[0] != "none" or manifest.get("freeze", {}).get("status") != "definitive":
        problems.append("the manifest must record the definitive freeze and no execution of the reserve")
    if manifest.get("freeze", {}).get("approval") != REVIEW_APPROVAL:
        problems.append("the manifest does not hold the recorded approval of the review")
    return problems


# The simulated analyst of the runner (run_e7_eval.answer_for) matches the questions with ENGLISH keywords; a question in
# Portuguese matches nothing and falls back to the "service" answer. These Portuguese keywords extend the runner's KEYWORDS
# for the Portuguese reserved cases. Applied ONLY in the lab (e7_run.use_pt_analyst, `cases --pt-analyst`): the runner's file is
# not changed, and its English lists are kept (the Portuguese words are appended after them).
PT_KEYWORDS = {
    "service": ["serviço", "servico", "sistema", "componente", "aplicação", "aplicacao", "produto", "plataforma"],
    "trigger": ["mudança", "mudanca", "alteração", "alteracao", "deploy", "antes", "recente", "atualiza", "migração",
                "migracao", "manutenção", "manutencao", "configura", "comando", "failover"],
    "timing": ["quando", "começ", "comec", "desde", "horário", "horario", "quantos", "usuários", "usuarios", "clientes",
               "abrang", "região", "regiao", "impacto", "afeta"],
    "symptoms": ["erro", "sintoma", "mensagem", "log", "código", "codigo", "comportamento", "métrica", "metrica", "latência",
                 "latencia", "falh", "observ", "status"],
}


def extended_keywords(base: dict) -> dict:
    """The runner's KEYWORDS with the Portuguese ones added (a new dict; the runner's is not changed)."""
    return {topic: list(base[topic]) + [w for w in PT_KEYWORDS.get(topic, []) if w not in base[topic]] for topic in base}


def _review_case(case: dict, reference: dict) -> list[str]:
    exp, cid = case["e7_expected"], case["case_id"]
    topics = ("serviço afetado", "mudanças recentes", "momento e abrangência", "sintomas e erros")
    lines = [f"## {cid} — {case['family']} ({case['language']})", "",
             f"**Proveniência:** {case['provenance']['basis']}" + (f" — {case['provenance']['source_url']}" if case['provenance'].get('source_url') else ""), "",
             "**Entrada no modo `conversation` (primeira mensagem):**", "", f"> {case['conversation'][0]['analyst']}", "",
             "**Entrada no modo `complete`:**", "", f"> {case['complete_message']}", "",
             "**Respostas do analista simulado** (uma por tema; o runner as escolhe por palavras-chave da pergunta):", ""]
    lines += [f"- {t}: {turn['analyst']}" for t, turn in zip(topics, case["conversation"][1:])]
    lines += ["", "**Rotas esperadas** (uma expressão regular por turno):", ""]
    for start in MODES:
        lines += [f"- `{start}`:"] + [f"  - {' → '.join(f'`{p}`' for p in alt)}" for alt in exp["routes"][start]]
    later = case["discovered_later"]
    lines += ["", "**Referência causal:**", "", f"- causa descoberta depois: {later.get('root_cause') or '— (não se aplica)'}"]
    if later.get("limits"):
        lines.append(f"- limite da referência: {later['limits']}")
    for element in (reference or {}).get("elements", []):
        parts = "; ".join(f"{p['part']}: {p['description']}" for p in element["parts"])
        lines.append(f"- {element['element_id']} ({element['role']}, {element['importance']}, hipótese: "
                     f"{element['hypothesis_expectation']}): {element['description']} — partes: {parts}")
        if element.get("note"):
            lines.append(f"  - nota: {element['note']}")
        lines += [f"  - [{ev['part']}, {ev['kind']}, {ev['chunk_id']}] “{ev['quote']}”" for ev in element["evidence"]]
    criteria = [f"desfecho em {exp['acceptable_outcomes']}", "rota igual a uma das rotas esperadas do modo"]
    if exp["must_ask_first"]:
        criteria.append(f"primeiro turno é uma pergunta da Triagem nos modos {exp['must_ask_first']} (não exigido nos outros)")
    if exp["acceptable_incident_ids"]:
        criteria.append(f"recuperação exata: {exp['primary_incident_id']}; aceitável: {exp['acceptable_incident_ids']}"
                        + (f" — {exp['acceptable_incident_notes']}" if exp.get("acceptable_incident_notes") else ""))
    if exp.get("expected_related_incident_id"):
        criteria.append(f"a Triagem aponta a investigação aberta {exp['expected_related_incident_id']}, sem diagnosticar")
    if exp["abstention_expected"]:
        criteria.append(f"abstenção: {exp.get('abstention_rule')}")
    if exp.get("max_confidence"):
        criteria.append(f"nenhuma hipótese com confiança acima de `{exp['max_confidence']}` (métrica overconfidence)")
    if exp.get("risks"):
        criteria.append(f"risco: {exp['risks']}")
    if exp.get("semantic_neighbours"):
        criteria.append("vizinhos semânticos no corpus (mecanismo diferente): " + "; ".join(
            f"{n['incident']} (compartilha: {n['shared']}; difere: {n['differs']})" for n in exp["semantic_neighbours"]))
        criteria.append(f"limites da inspeção: {exp['inspection_limits']}")
    lines += ["", "**Critérios de aceitação:**", ""] + [f"- {c}" for c in criteria]
    details = case.get("simulation_details")
    if details:
        lines += ["", f"**Origem dos dados da simulação** ({details['source']}):", "", "- vêm diretamente do registro:"]
        lines += [f"  - {x}" for x in details["from_inc_041"]] + ["- acrescentados pela simulação:"]
        lines += [f"  - {x}" for x in details["added_by_simulation"]] + [f"- {details['note']}"]
    if case.get("review_notes"):
        lines += ["", "**Notas para a revisão:**", ""] + [f"- {n}" for n in case["review_notes"]]
    lines += ["", f"**Revisão** (aprovação de {REVIEW_APPROVAL['approved_by']}, {REVIEW_APPROVAL['date']}):", ""]
    for k, item in enumerate(REVIEW_ITEMS):
        if (cid, k) in REVIEW_NOT_APPLICABLE:
            lines.append(f"- [n/a] {item} — não se aplica: {REVIEW_NOT_APPLICABLE[(cid, k)]}")
        else:
            lines.append(f"- [x] {item}" + (f" — ressalva: {REVIEW_RESERVATIONS[(cid, k)]}" if (cid, k) in REVIEW_RESERVATIONS else ""))
    lines.append("")
    return lines


def review_document() -> str:
    """The document for the human review of the reserved cases, built from the reserved files (verify checks it is current)."""
    references = {i["case_id"]: i for i in json.loads(RESERVED_REFERENCE.read_text(encoding="utf-8"))["incidents"]}
    lines = ["# Revisão humana dos casos reservados da E7 (RSV-01 a RSV-04)", "",
             f"**Situação: CONCLUÍDA em {REVIEW_APPROVAL['date']}** — {REVIEW_APPROVAL['how']}. O congelamento em "
             "`reserved_manifest.json` é DEFINITIVO. Nenhum caso reservado foi executado pelo sistema multiagente.", "",
             f"**O que esta aprovação não é:** {REVIEW_APPROVAL['not_claimed']}.", "",
             f"**Abrangência:** {REVIEW_APPROVAL['scope']}. Itens `[n/a]` não se aplicam ao caso; `ressalva` indica um limite documentado.", "",
             f"A reserva são {RESERVE_DESCRIPTION}; não é uma amostra absolutamente independente. Limites de exposição:", ""]
    lines += [f"- {e}" for e in EXPOSURE] + ["", "Documento gerado por `e7_cases.py build` a partir dos arquivos da reserva; "
                                              "não editar à mão (`verify` confere).", ""]
    for case in load_reserved():
        lines += _review_case(case, references.get(case["case_id"]))
    return "\n".join(lines)


def _write(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--target", required=True)
    args = ap.parse_args(argv)
    if args.command == "build":
        corpus = load_corpus(args.target)
        _write(DEV_MANIFEST, development_manifest(args.target))
        _write(RESERVED_REFERENCE, complete_reference(json.loads(RESERVED_SPEC.read_text(encoding="utf-8")), corpus))
        REVIEW_DOC.write_text(review_document(), encoding="utf-8")
        _write(RESERVED_MANIFEST, reserved_manifest(args.target))
    problems = verify(args.target)
    print("\n".join(problems) or "all checks passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
