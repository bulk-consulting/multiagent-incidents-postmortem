"""Minimal client for the LLM on NVIDIA NIM (the model name is LLM_MODEL in .env).

One function: call_llm_model(messages, tools=None) -> the model's reply (a dict).

The key goes in the .env file at the repository root (it is not in git):
    NVIDIA_API_KEY=nvapi-...
"""
import time
from pathlib import Path
from typing import Optional

import httpx
from dotenv import dotenv_values

# The repository root: from this file, go up 2 folders (triage -> agents -> root).
ROOT = Path(__file__).resolve().parents[2]
env = dotenv_values(ROOT / ".env")

API_KEY = env.get("NVIDIA_API_KEY")
BASE_URL = env.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
MODEL = env.get("LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")

# The free NIM plan has a queue: one call can take a couple of minutes.
TIMEOUT = httpx.Timeout(15.0, read=300.0)

# The free plan also fails sometimes (busy server, timeouts), so we try a few times.
ATTEMPTS = 3
WAIT_SECONDS = 15


def call_llm_model(messages: list, tools: Optional[list] = None, max_tokens: int = 2048,
                   temperature: Optional[float] = None, **options) -> dict:  # the model's message
    """Send the messages history to the model and return its reply message.

    NVIDIA returns a big JSON (with ids, token counts, etc.). We only return the part that matters, the
    model's message. It comes in one of two shapes:

      The model answers with text:
        {"role": "assistant", "content": '{"enough_information": true, ...}'}

      The model asks for a tool (no text, or very little):
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "call_1", "type": "function",
                         "function": {"name": "list_investigations", "arguments": '{"service": "checkout"}'}}]}

    With the reasoning on, it can also have "reasoning_content" (what the model "thought"); we do not use it.

    The Triage agent only passes `messages` and `tools`. The other parameters are used by the Diagnosis
    agent and by the experiments:
      temperature: None keeps the model's default.
      options: other fields for the NIM request, passed as they are (e.g. top_p=0.95, or
               chat_template_kwargs={"enable_thinking": False} to turn the model's reasoning off).
    """
    if not API_KEY:
        raise RuntimeError(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")

    # The request body: the model, the conversation and the extra options.
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        body["temperature"] = temperature
    body.update(options)  # adds every extra option to the body (nothing, for the Triage agent)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"  # the model decides if it needs a tool

    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        # 1. Send the request. Timeouts and network problems raise an error: we note it and try again.
        try:
            response = httpx.post(
                f"{BASE_URL}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {API_KEY}"},
                timeout=TIMEOUT,
            )
        except httpx.TransportError as error:
            response = None
            problem = f"network problem: {error}"

        # 2. NVIDIA answered with success (200): return the model's message.
        if response is not None and response.status_code == 200:
            choices = response.json().get("choices")
            if choices:
                return choices[0]["message"]
            problem = "HTTP 200 but the answer has no 'choices'"

        # 3. NVIDIA answered with an error. Only "too many requests" (429) and server errors (500 or more)
        #    are worth trying again. Any other error (for example 401, a wrong key) stops here.
        elif response is not None:
            problem = f"HTTP {response.status_code}: {response.text[:300]}"
            if response.status_code != 429 and response.status_code < 500:
                raise RuntimeError(problem)

        # 4. Wait a little before the next attempt.
        if attempt < ATTEMPTS:
            time.sleep(WAIT_SECONDS)

    raise RuntimeError(f"The model call failed {ATTEMPTS} times. Last problem: {problem}")


# The Diagnosis and Reporting agents also use this function, with its old name "chat".
chat = call_llm_model
