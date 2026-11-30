"""The shape of the Diagnosis agent's answer, checked with Pydantic.

Same idea as agents/triage/schema.py: if the model's answer does not fit the shape, Pydantic raises an
error and the agent asks the model to answer again.

    DiagnosisDraft   what the model writes (hypotheses with three comparisons each, gaps, a search request, questions)
    DiagnosisResult  what the agent returns to the graph, after the rules in code (rules.decide)

The Diagnosis agent reads the findings of the Research agent and says:
  - the most likely causes of the current incident (up to 3 hypotheses), each based on past incidents;
  - whether the evidence is enough to write a diagnosis;
  - what is missing (gaps) and what should happen next.

There is no numeric confidence (0-1): a number written by the LLM is not calibrated, so we use three
levels with an explanation (matches / differs), as suggested in Dibia's book.
"""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

MAX_HYPOTHESES = 3

# What the Diagnosis agent asks the graph to do next. The routing in code makes the final decision
# (for example, refine_search becomes an inconclusive report when the research rounds are over).
NextStep = Literal["report", "refine_search", "ask_analyst"]


class Hypothesis(BaseModel):
    """One possible cause of the current incident."""

    # The likely cause of the CURRENT incident, in 1 or 2 sentences.
    cause: str = Field(min_length=1)

    # post_mortem_ids of the findings that support this hypothesis (at least one), e.g. ["DAN-197"].
    based_on: list[str] = Field(min_length=1)

    # What matches between the current incident and the past ones, and what does not.
    matches: str
    differs: str

    # Three simple comparisons the model makes for this hypothesis. Code uses them to limit the confidence and to
    # decide whether the evidence is enough (rules.decide): in the tests the model judged each point well, but
    # almost always said "the evidence is enough" when asked for an overall judgment.
    #   same_trigger: is the past trigger the same KIND as the current one? "unknown" when the current trigger is
    #                 not known.
    #   same_component: is the failing component the same KIND (for example a relational database, an edge
    #                   network, a coordination cluster)?
    same_trigger: Literal["yes", "no", "unknown"]
    same_component: Literal["yes", "no"]
    #   same_mechanism: would what broke in the past incident, and how it spread, explain the current symptoms in
    #                   the same way? (In the tests, the trigger and the component were marked "yes" when only the
    #                   general kind matched, e.g. a backend revision, while the failure itself was another one.)
    same_mechanism: Literal["yes", "no"]

    confidence: Literal["high", "medium", "low"]


class DiagnosisResult(BaseModel):
    """Everything the Diagnosis agent returns after reading the findings."""

    # Up to 3 hypotheses, from the most to the least likely. Can be empty when nothing fits.
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=MAX_HYPOTHESES)

    # Is the evidence enough to write a diagnosis report?
    evidence_sufficient: bool

    # What is missing to be sure.
    gaps: list[str] = Field(default_factory=list)

    next_step: NextStep

    # Required when next_step is "refine_search": what the Research agent should look for now.
    search_request: str = ""

    # Required when next_step is "ask_analyst": questions about the current incident,
    # in the same language as the analyst's message.
    questions_for_analyst: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_consistency(self):
        """Rules that involve more than one field."""
        if self.evidence_sufficient:
            if self.next_step != "report":
                raise ValueError('evidence_sufficient is true, so next_step must be "report"')
            if not self.hypotheses:
                raise ValueError("evidence_sufficient is true, so there must be at least one hypothesis")
        if self.next_step == "refine_search" and not self.search_request.strip():
            raise ValueError('next_step is "refine_search", so search_request must say what to look for')
        if self.next_step == "ask_analyst" and not self.questions_for_analyst:
            raise ValueError('next_step is "ask_analyst", so questions_for_analyst must list the questions')
        return self


class DiagnosisDraft(BaseModel):
    """What the model writes. evidence_sufficient and next_step are decided by code (rules.decide)."""

    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=MAX_HYPOTHESES)
    gaps: list[str] = Field(default_factory=list)
    # What to look for if a new search is needed (keywords in English). The model always writes it; code uses
    # it only when it decides on refine_search.
    search_request: str = ""
    # Questions that would decide between the hypotheses, in the analyst's language (can be empty).
    questions_for_analyst: list[str] = Field(default_factory=list, max_length=3)


def parse_diagnosis_answer(text):
    """Turn the model's text into a DiagnosisDraft.

    The model should answer with only a JSON object, but sometimes it adds words or a ```json fence
    around it. So we take everything between the first "{" and the last "}".
    Raises ValueError (Pydantic's errors are ValueErrors too) if the answer is not valid.
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("the answer does not contain a JSON object")
    return DiagnosisDraft.model_validate_json(text[start : end + 1])
