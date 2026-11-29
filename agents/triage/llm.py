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

    temperature: None keeps the model's default (the Triage agent uses the default).
    options: other fields for the NIM request, passed as they are (e.g. top_p=0.95, or
    chat_template_kwargs={"enable_thinking": False} to turn the model's reasoning off).
    """
    if not API_KEY:
        raise RuntimeError(f"NVIDIA_API_KEY not found in {ROOT / '.env'}")

    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens}
    if temperature is not None:
        body["temperature"] = temperature
    body.update(options)
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"  # the model decides if it needs a tool

    problem = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = httpx.post(
                f"{BASE_URL}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {API_KEY}"},
                timeout=TIMEOUT,
            )
        except httpx.TransportError as error:  # timeouts and network problems
            problem = f"network problem: {error!r}"
        else:
            if response.status_code == 200:
                choices = response.json().get("choices")
                if choices:
                    return choices[0]["message"]
                problem = "HTTP 200 but the answer has no 'choices'"
            else:
                problem = f"HTTP {response.status_code}: {response.text[:300]}"
                # Only "too many requests" and server errors are worth trying again.
                if response.status_code != 429 and response.status_code < 500:
                    raise RuntimeError(problem)

        if attempt < ATTEMPTS:
            time.sleep(WAIT_SECONDS)

    raise RuntimeError(f"The model call failed {ATTEMPTS} times. Last problem: {problem}")


# The Diagnosis and Reporting agents also use this function, with its old name "chat".
chat = call_llm_model
