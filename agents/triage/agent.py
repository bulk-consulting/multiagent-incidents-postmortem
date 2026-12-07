"""The Triage agent: reads the analyst's message and decides if there is enough information to investigate.

How it works (an "agent loop"):
  1. We send the conversation to the model.
  2. The model can ask to use a tool (list_investigations). If it does, the code runs the tool, adds the
     result to the conversation and goes back to step 1.
  3. When the model answers without asking for a tool, that is its final answer. The code checks it
     (validation.py). If it is not valid, the code tells the model what is wrong and goes back to step 1.

run_agent(user_message) returns the TriageResult (the checked answer).
"""
import json

from agents.shared.llm_client import call_llm_model
from agents.triage.prompts import DEFAULT_PROMPT_MODE, SYSTEM_PROMPT, system_prompt
from agents.triage.schema import TriageResult, parse_triage_answer
from agents.triage.tools import TOOLS, clean_tool_name, run_tool
from agents.triage.validation import check_related_incident, check_tool_was_used

# A turn is one call to the model. Every call counts: asking for a tool and fixing a wrong answer too.
# If the model has no valid answer after 5 turns, we give up.
MAX_TURNS = 5


def run_agent(user_message: str, prompt_mode: str = DEFAULT_PROMPT_MODE) -> TriageResult:
    # prompt_mode: "skill" (default, production: the prompt built with the incident-triage skill, identical to the legacy one) or
    # "legacy" (the SYSTEM_PROMPT of this module, the historical baseline: the experiment runners pass it explicitly, and some of
    # them replace this module's SYSTEM_PROMPT while they run, so the legacy mode reads it here, not from prompts.py).
    system_text = SYSTEM_PROMPT if prompt_mode == "legacy" else system_prompt(prompt_mode)[0]

    # The messages history is the agent's memory during one run. It starts with the instructions and the
    # analyst's message; every turn adds more messages to the end of the list.
    message_history = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_message},
    ]

    for turn in range(1, MAX_TURNS + 1):
        # 1. Send the whole conversation to the model.
        model_response = call_llm_model(message_history, tools=TOOLS)

        # 2. If the model asked for a tool: run it, then start the next turn (continue = go back to step 1).
        if model_response.get("tool_calls"):
            use_tool_and_update_message_history(model_response, message_history)
            continue
        else:
            # The model did not ask for a tool, so it is giving its final answer. We check it below.
            pass

        # 3. The model gave its final answer. "content" can be None, so we use "" in that case.
        answer_text = model_response.get("content") or ""
        message_history.append({"role": "assistant", "content": answer_text})

        # 4. Check if the model's answer is valid.
        result, problem = check_final_answer(answer_text, message_history)

        # 5. If there is a problem, tell the model what is wrong. In the next turn it tries again.
        if problem:
            message_history.append({
                "role": "user",
                "content": f"Your answer is not valid: {problem}\nFix it. Your final answer must be only the JSON object.",
            })

        else:
            # 6. Valid answer: return the result.
            return result

    raise RuntimeError(f"The agent did not produce a valid answer in {MAX_TURNS} turns")

# Funtion to run the tools the model asked for and update the message history with the results
def use_tool_and_update_message_history(reply: dict, messages: list) -> None:
    """Runs the tools the model asked for and adds, to the end of `messages`, the request and each result.

    This function returns nothing: it changes the `messages` list itself (and fixes the tool names in `reply`).

    The model asks for a tool like this (the arguments come as JSON text):
        {"id": "call_1", "function": {"name": "list_investigations", "arguments": '{"service": "checkout"}'}}
    """
    tool_calls = reply["tool_calls"]

    # 1. Fix the tool names (the model sometimes glues extra text to the name, see tools.clean_tool_name).
    for call in tool_calls:
        call["function"]["name"] = clean_tool_name(call["function"]["name"])

    # 2. Save the model's request. The model needs to see, in the next turn, which tools it asked for.
    #    "content" can be None here too, so we use "".
    messages.append({"role": "assistant", "content": reply.get("content") or "", "tool_calls": tool_calls})

    # 3. Run each tool and save its result. The "tool_call_id" tells the model which request this result answers.
    for call in tool_calls:
        tool_result = run_tool(call["function"]["name"], call["function"]["arguments"])
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(tool_result)})


# Function python code validator
def check_final_answer(answer_text: str, messages: list) -> tuple:  # usually (TriageResult, None)
    """Checks the model's final answer and returns two values: (result, problem).

      Valid answer:     (the TriageResult, None)
      Not valid:        (None, a text that explains the problem to the model)

    Example of a problem: "enough_information is true, so you must first call list_investigations...".
    """
    try:
        # 1. The text must be a JSON object with the fields of TriageResult (schema.py).
        result = parse_triage_answer(answer_text)

        # 2. The answer must follow the 2 rules of validation.py.
        check_tool_was_used(result, messages)
        check_related_incident(result, messages)
    except ValueError as error:
        return None, str(error)

    return result, None
