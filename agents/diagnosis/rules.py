"""The rules the Diagnosis agent applies in code to the model's draft.

The model compares the current incident with the past ones (same kind of trigger? of component? same mechanism?),
and code decides from those answers: how confident each hypothesis can be, whether the evidence is enough and what
happens next. In the tests, when the model decided "the evidence is enough" itself, it said yes in 24 of 24 answers,
even when its own "differs" said the past incident was another kind of failure.

    decide           the model's DiagnosisDraft → the DiagnosisResult (confidence limit, sufficiency, next step)
    check_based_on   every hypothesis is based only on incidents found by the Research agent
    repeats          a new search request is not (almost) the same as one already made
"""
import re

from agents.diagnosis.schema import DiagnosisDraft, DiagnosisResult, Hypothesis

CONFIDENCE_ORDER = ["low", "medium", "high"]


def confidence_limit(h: Hypothesis) -> str:
    """The highest confidence a hypothesis can have: high only if the trigger, the component AND the mechanism are
    the same kind; low if the trigger and the component both differ; medium otherwise."""
    if h.same_trigger == "yes" and h.same_component == "yes" and h.same_mechanism == "yes":
        return "high"
    if h.same_trigger == "no" and h.same_component == "no":
        return "low"
    return "medium"


def _cap(confidence: str, limit: str) -> str:
    """The model's confidence, lowered to the limit when it is above it."""
    return confidence if CONFIDENCE_ORDER.index(confidence) <= CONFIDENCE_ORDER.index(limit) else limit


def supports_report(h: Hypothesis, deepened: set[str], accept_unknown_trigger: bool) -> bool:
    """A hypothesis is enough for a report if it is high or medium, has the same kind of component and mechanism, is
    based on at least one deepened incident (with passages) and its trigger is the same (or unknown, when allowed)."""
    trigger_ok = h.same_trigger == "yes" or (accept_unknown_trigger and h.same_trigger == "unknown")
    return (h.confidence in ("high", "medium") and h.same_component == "yes" and h.same_mechanism == "yes"
            and trigger_ok and bool(deepened.intersection(h.based_on)))


def decide(draft: DiagnosisDraft, deepened_ids: list[str], research_round: int = 1, max_rounds: int = 3) -> DiagnosisResult:
    """Turns the model's draft into the DiagnosisResult:

    1. each hypothesis's confidence is lowered to its limit (confidence_limit);
    2. the evidence is enough if one hypothesis supports a report (supports_report). An unknown trigger is accepted
       only from the second research round on (or when there is only one round): with an unknown trigger, almost any
       incident with the same kind of component passed in the first round, so one more search is tried first;
    3. next step: enough → report. Not enough → refine_search while there are research rounds left (and a
       search_request); otherwise ask_analyst if there are questions; otherwise an inconclusive report.
    """
    hypotheses = [h.model_copy(update={"confidence": _cap(h.confidence, confidence_limit(h))}) for h in draft.hypotheses]
    accept_unknown_trigger = research_round > 1 or research_round >= max_rounds
    sufficient = any(supports_report(h, set(deepened_ids), accept_unknown_trigger) for h in hypotheses)
    if sufficient:
        next_step = "report"
    elif research_round < max_rounds and draft.search_request.strip():
        next_step = "refine_search"
    elif draft.questions_for_analyst:
        next_step = "ask_analyst"
    else:
        next_step = "report"
    return DiagnosisResult(
        hypotheses=hypotheses, evidence_sufficient=sufficient, gaps=draft.gaps, next_step=next_step,
        search_request=draft.search_request if next_step == "refine_search" else "",
        questions_for_analyst=draft.questions_for_analyst if next_step == "ask_analyst" else [])


def check_based_on(draft: DiagnosisDraft, finding_ids: list[str]) -> None:
    """Every incident a hypothesis is based on must be in the Research agent's findings. This stops the model from
    inventing an incident. Raises ValueError (the error goes back to the model) if it is not."""
    known = set(finding_ids)
    for h in draft.hypotheses:
        unknown = [i for i in h.based_on if i not in known]
        if unknown:
            raise ValueError(
                f"based_on must use only incidents from the findings: {sorted(known)}. "
                f"Not in the findings: {unknown}."
            )


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def repeats(request: str, previous_requests: list[str] | None) -> bool:
    """True if the request is the same as (or almost the same as: 80% of the words in common) a request already made.
    Seen in the tests: the same request in rounds 2 and 3, which wastes a research round."""
    new = _words(request)
    for old in map(_words, previous_requests or []):
        if new and old and len(new & old) / len(new | old) >= 0.8:
            return True
    return False
