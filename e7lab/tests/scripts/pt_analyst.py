"""Runs INSIDE the evaluated process (e7_run.py script mode): the runner's REAL answer_for with Portuguese questions, before and
after e7_run.use_pt_analyst, on the conversation of the Portuguese reserved case RSV-02 (only its scripted answers are read;
the case is not run). Writes what was delivered per question; test_cases.py checks it.

    argv[1]   name of the output file inside --out-root
"""
import json
import sys
from pathlib import Path

import e7_run
from agents.evaluation import run_e7_eval as e7

LAB = Path(e7_run.__file__).resolve().parent
conversation = json.loads((LAB / "cases" / "reserved" / "RSV-02_rewrite.json").read_text(encoding="utf-8"))["conversation"]
PORTUGUESE = ["Qual serviço ou sistema está com problema?",
              "Houve alguma mudança recente, como deploy ou migração, antes do problema?",
              "Quando começou e quantos clientes foram afetados?",
              "Que mensagens de erro ou métricas vocês observam?",
              "Qual serviço está com problema e o que mudou antes disso?"]
ENGLISH = ["Which service is affected?", "Was there a recent deploy or config change?", "When did it start and how many users?",
           "What error messages or metrics do you see?", "Anything else?", "Did the failover finish?"]


def answers(questions):
    return [dict(zip(("answer", "topics"), e7.answer_for([q], conversation))) for q in questions]


english_before = answers(ENGLISH)
portuguese_before = answers(PORTUGUESE)
original_lists = {topic: list(words) for topic, words in e7.KEYWORDS.items()}
e7_run.use_pt_analyst(e7)
e7_run.write_output(sys.argv[1], {
    "script": {topic: conversation[k + 1]["analyst"] for k, topic in enumerate(e7.TOPICS)},
    "english_before": english_before, "english_after": answers(ENGLISH),
    "portuguese_before": portuguese_before, "portuguese_after": answers(PORTUGUESE), "questions": PORTUGUESE,
    "english_lists_kept": all(e7.KEYWORDS[t][:len(w)] == w for t, w in original_lists.items())})
print("PT_ANALYST_DONE")
