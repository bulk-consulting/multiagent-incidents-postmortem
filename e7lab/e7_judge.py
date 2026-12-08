"""E3: the Judge (LLM-as-a-Judge) of the E7 evaluation: configurable client, prompts, strict validation of its structured answers, and
the records that make an evaluation reproducible.

Separate from the multiagent system: nothing here imports the evaluated system, and the client is NOT the system's llm_client.
Nothing in this file makes a call by itself: a client object is handed to it (a real one only in the pilot, a fake one in the tests).

Flow of one case (judge_case):
    e7_metrics.evaluate_case  -> association verified? rubric eligible?        no: record not_evaluable / not_applicable (E2's reason code), no call
    e7_packets.build          -> the packet (allowed fields only) + its context   refused: record not_evaluable / packet_refused, no call
    judge_packet              -> prompt -> client.complete -> parse -> validate -> (one repair) -> record

Four different outcomes, never mixed (record["status"]):
    judged         the Judge answered and the answer is valid. A negative semantic verdict (unsupported, contradicts, score 0) is a RESULT
                   here, a finding about the agent: it is not an error of anything.
    invalid        the Judge answered twice (answer + one repair) and neither is valid: an error of the Judge (its rate is a Judge metric)
    judge_error    the provider failed (network, timeout, HTTP error, empty answer) after the retries, or EXPLICITLY reported another model than the
                   configured one (model_mismatch: decided first, never retried, never validated): an error of the infrastructure
    not_evaluable / not_applicable   decided BEFORE any call, by the E2 eligibility (or a refused packet): no Judge involved
Inside a judged record an item can still be `ungrounded`: its quote is not WHOLE inside one of the sources it was allowed to use (the rubric:
counts as an error of the Judge, never of the agent). Quotes are checked here, by code (e7_metrics.judge_quote_valid, source by source).
J2/J4 claims are one per unit the lab fixed from the answer's fields and positions (e7_packets.j2_units / j4_units): nothing missing, repeated or extra.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

import e7_metrics as mt
import e7_packets as pk

SCHEMA = "e7lab.judge_record.v1"
STATUSES = ("judged", "invalid", "judge_error", "not_evaluable", "not_applicable")
CLAIM_VERDICTS = ("supported", "partial", "unsupported", "contradicted")
PART_VERDICTS = ("matches", "contradicts", "omitted", "not_decidable")
CONTRADICTIONS = ("contradicts", "consistent", "not_decidable")
MAX_REPAIR_ERRORS = 8


# ---------------------------------------------------------------- configuration and client

@dataclass(frozen=True)
class JudgeConfig:
    """Provider and model are explicit and required: the lab fixes no default and no family. The key is only NAMED (a file or an
    environment variable) and read when a call is made; it is never part of the configuration record."""
    provider: str
    base_url: str
    model: str
    api_key_file: str | None = None
    api_key_env: str | None = None
    temperature: float | None = 0.0  # None: the parameter is not sent (a model that does not accept it)
    max_tokens: int = 8192  # for a reasoning model this budget covers the reasoning AND the answer
    reasoning_effort: str | None = None  # low | medium | high; None: not sent (the provider's own default applies)
    keep_reasoning: bool = False  # keep the provider's reasoning text in the record (default: only its size and hash)
    timeout_s: float = 120.0
    provider_retries: int = 2
    retry_wait_s: float = 2.0

    def __post_init__(self):
        if self.reasoning_effort not in (None, "low", "medium", "high"):
            raise ValueError("reasoning_effort must be low, medium, high or None")
        if self.temperature is not None and (isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float))):
            raise ValueError("temperature must be a number or None")
        if isinstance(self.max_tokens, bool) or not isinstance(self.max_tokens, int) or self.max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        self.endpoint  # validates base_url now: a bad endpoint is refused when the configuration is built, never at the first call

    @property
    def endpoint(self) -> str:
        """scheme://host[:port]/path of base_url, for the record. A base_url with credentials (user:password@), a query or a fragment is
        refused: the key is only ever NAMED by api_key_file / api_key_env, and nothing sensitive may travel inside the URL."""
        try:
            url = urlparse(self.base_url)
            port = url.port
        except ValueError:
            raise ValueError("base_url is not a valid URL") from None
        if url.scheme not in ("http", "https") or not url.hostname:
            raise ValueError("base_url must be an http(s) URL with a host")
        if url.username is not None or url.password is not None or url.query or url.params or url.fragment:
            raise ValueError("base_url must carry no credentials, query, parameters or fragment (the key is only named by api_key_file / api_key_env)")
        return f"{url.scheme}://{url.hostname}{f':{port}' if port else ''}{url.path.rstrip('/')}"

    def public(self) -> dict:
        """What is recorded (and hashed): provider, host, the sanitized endpoint, model, every operational parameter, where the key comes from
        (never the key, its name or its path)."""
        return {"provider": self.provider, "host": urlparse(self.base_url).hostname, "endpoint": self.endpoint, "model": self.model,
                "temperature": self.temperature, "max_tokens": self.max_tokens, "reasoning_effort": self.reasoning_effort,
                "keep_reasoning": self.keep_reasoning, "timeout_s": self.timeout_s, "provider_retries": self.provider_retries,
                "retry_wait_s": self.retry_wait_s, "key_source": "file" if self.api_key_file else "env" if self.api_key_env else "none"}

    @property
    def sha256(self) -> str:
        return pk.sha256_text(pk.canonical(self.public()))

    @classmethod
    def from_dict(cls, data: dict) -> "JudgeConfig":
        known = set(cls.__dataclass_fields__)
        if set(data) - known:
            raise ValueError(f"unknown judge configuration keys: {sorted(set(data) - known)}")
        missing = [k for k in ("provider", "base_url", "model") if not data.get(k)]
        if missing:
            raise ValueError(f"the judge configuration needs {missing} (no default provider or model)")
        return cls(**data)


class JudgeProviderError(Exception):
    """The provider failed: kind is a short code (timeout, network, http_429, http_500, empty_response, malformed_response...). The
    body of an error answer is never kept (it may echo the prompt)."""

    def __init__(self, kind: str, retryable: bool = False, usage: dict | None = None, finish_reason: str | None = None, model: str | None = None):
        super().__init__(kind)
        self.kind, self.retryable, self.usage, self.finish_reason, self.model = kind, retryable, usage, finish_reason, model


@dataclass
class Reply:
    """text: the FINAL answer (message.content), the only thing the validator ever sees. reasoning: what the provider returned apart as
    reasoning (`reasoning_content` or `reasoning`): kept out of the text, never validated, never sent back to the model."""
    text: str
    usage: dict | None = None
    finish_reason: str | None = None
    model: str | None = None
    reasoning: str | None = None


def normalize_usage(raw) -> dict | None:
    """The tokens a provider reports, only the integers it really gave: prompt_tokens, completion_tokens and, when reported,
    reasoning_tokens (completion_tokens_details.reasoning_tokens, or reasoning_tokens). By the OpenAI convention the reasoning tokens
    are INCLUDED in completion_tokens: they are shown apart, never added to it. None if neither prompt nor completion is reported."""
    if not isinstance(raw, dict):
        return None
    details = raw.get("completion_tokens_details") if isinstance(raw.get("completion_tokens_details"), dict) else {}
    found = {"prompt_tokens": raw.get("prompt_tokens"), "completion_tokens": raw.get("completion_tokens"),
             "reasoning_tokens": details.get("reasoning_tokens", raw.get("reasoning_tokens")),
             "provider_total_tokens": raw.get("total_tokens")}
    out = {k: v for k, v in found.items() if _is_int(v)}
    return out if "prompt_tokens" in out or "completion_tokens" in out else None


class OpenAICompatibleClient:
    """POST <base_url>/chat/completions with the standard library (no dependency, not the system's client). `complete(messages)` returns
    a Reply or raises JudgeProviderError. Not exercised against a real provider in E3."""

    def __init__(self, config: JudgeConfig):
        self._config = config
        self._loaded: set[str] = set()

    def secret_values(self) -> list[str]:
        """The exact key values this client has loaded (longest first): whatever persists or re-sends text must mask them, whatever their format."""
        return sorted(self._loaded, key=len, reverse=True)

    def _key(self) -> str | None:
        import os
        if self._config.api_key_file:
            try:
                with open(self._config.api_key_file, encoding="utf-8") as handle:
                    key = handle.read().strip()
            except OSError:
                key = ""
        elif self._config.api_key_env:
            key = os.environ.get(self._config.api_key_env) or ""
        else:
            return None
        if not key:  # a configured key that is not there: no request without credentials, no guessing
            raise JudgeProviderError("missing_api_key")
        self._loaded.add(key)
        return key

    def complete(self, messages: list[dict]) -> Reply:
        c = self._config
        headers = {"Content-Type": "application/json"}
        key = self._key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        request_body = {"model": c.model, "messages": messages, "max_tokens": c.max_tokens}  # one model, one provider: no fallback
        if c.temperature is not None:
            request_body["temperature"] = c.temperature
        if c.reasoning_effort is not None:
            request_body["reasoning_effort"] = c.reasoning_effort
        body = json.dumps(request_body).encode("utf-8")
        request = urllib.request.Request(c.base_url.rstrip("/") + "/chat/completions", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=c.timeout_s) as response:  # noqa: S310 - the endpoint is configured by the user
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise JudgeProviderError(f"http_{error.code}", retryable=error.code == 429 or error.code >= 500) from None
        except TimeoutError:
            raise JudgeProviderError("timeout", retryable=True) from None
        except http.client.HTTPException:  # e.g. IncompleteRead: the body was cut off while it was being read
            raise JudgeProviderError("incomplete_response", retryable=True) from None
        except (urllib.error.URLError, OSError):
            raise JudgeProviderError("network", retryable=True) from None
        except ValueError:
            raise JudgeProviderError("malformed_response") from None
        # the model the provider names is read FIRST: an empty, cut or malformed answer from another model is still a divergence, and the
        # caller decides on it before deciding whether the failure may be retried
        reported = payload.get("model") if isinstance(payload, dict) else None
        reported = reported if isinstance(reported, str) else None
        try:
            choice = payload["choices"][0]
            message = choice["message"]
            text = message["content"]
        except (KeyError, IndexError, TypeError):
            raise JudgeProviderError("malformed_response", model=reported) from None
        usage, finish = normalize_usage(payload.get("usage")), choice.get("finish_reason")
        if finish == "length":  # cut by the output limit (the reasoning may have used it all): never a complete answer, same request would repeat it
            raise JudgeProviderError("output_limit", usage=usage, finish_reason=finish, model=reported)
        if not isinstance(text, str) or not text.strip():
            raise JudgeProviderError("empty_response", retryable=True, usage=usage, finish_reason=finish, model=reported)
        reasoning = next((message[k] for k in ("reasoning_content", "reasoning") if isinstance(message.get(k), str) and message[k]), None)
        return Reply(text=text, usage=usage, finish_reason=finish, model=reported, reasoning=reasoning)


# ---------------------------------------------------------------- prompts

OUTPUT_SHAPE = {
    "J1": '{"items": [{"passage_id": "P1", "score": 0|1|2, "quote": "literal copy from that passage (may be empty only for score 0)", '
          '"rationale": "<= 300 characters"}]}  one item for EVERY passage, each exactly once',
    "J2": '{"claims": [{"unit": "hypotheses[<index>].cause | hypotheses[<index>].matches | hypotheses[<index>].differs", '
          '"verdict": "supported|partial|unsupported|contradicted", "grave": true|false, "quote": "literal copy from ONE place: presented_evidence '
          'or the description or one symptom of current_incident (may be empty only for unsupported)"}]}  exactly one claim for EVERY non-empty '
          'cause, matches and differs field of EVERY hypothesis, each unit once. The unit is the whole field, not each sentence: supported only if '
          'every statement in it is supported, contradicted if any is contradicted, partial if only some are supported, unsupported if none is',
    "J3": '{"hypotheses": [{"hypothesis_index": 0, "mode": "<the reference mode>", "parts": [{"element_id": "...", "part": "...", '
          '"verdict": "matches|contradicts|omitted|not_decidable"}], "contradiction": "contradicts|consistent|not_decidable" or null, '
          '"beyond_reference": ["..."], "asserts_undetermined": ["element_id"], "score": 0|1|2|"not_decidable" or null, '
          '"rationale": "<= 400 characters"}]}  one item for EVERY hypothesis. graded mode: parts for EVERY listed element part (a single '
          'part {"element_id": "root_cause", "part": "root_cause"} when the reference has no elements), contradiction null, score from the '
          'parts (0 any contradicts; 1 no contradicts but a required part omitted; 2 EVERY required part matches; "not_decidable" only when '
          'the reference has no required part). A required part is established by the reference: its verdict is matches, contradicts or '
          'omitted, never not_decidable. contradiction_only mode: parts [], score null, contradiction set. Parts of an '
          'acknowledge_uncertainty element are always not_decidable',
    "J4": '{"claims": [{"unit": "summary | message | causes[<i>].root_cause | causes[<i>].remediation_steps[<j>] | causes[<i>].changes[<j>] | '
          'causes[<i>].prevention_checklist[<j>]", "verdict": "supported|partial|unsupported|contradicted", "grave": true|false, "quote": '
          '"literal copy from ONE place: context_given_to_reporting or the description or one symptom of current_incident (may be empty only for '
          'unsupported)"}], "language": {"expected": "<expected_language>", "verdict": "correct|incorrect|mixed", "rationale": "<= 200 characters"}}  '
          'exactly one claim for EVERY non-empty summary, message, cause, remediation step, change and prevention item of the report, each unit once '
          '(indexes count from 0). The unit is the whole text, not each sentence: supported only if every statement in it is supported, '
          'contradicted if any is contradicted, partial if only some are supported, unsupported if none is',
}
RUBRIC_KEYS = {"J1": ("title", "unit", "scale"), "J2": ("title", "unit", "verdicts", "grave"),
               "J3": ("title", "unit", "reference_scope", "part_verdicts", "rules", "scale", "modes"),
               "J4": ("title", "unit", "verdicts", "applies_to")}  # case_notes are NOT given: they name lab cases


LAB_LABEL = re.compile(r"(?:RSV|DAN|INC)-\d{2,3}(?:\.E\d+)?")


def scrub(text: str) -> str:
    """The frozen rubric texts name some lab cases as examples (e.g. "(RSV-03)"): the prompt must not tell the Judge which case it is looking
    at, so those mentions are removed from the prompt (the rubric file itself is not touched)."""
    text = re.sub(r"\s*\(" + LAB_LABEL.pattern + r"\)", "", text)
    text = re.sub(r"\(" + LAB_LABEL.pattern + r":\s*", "(", text)
    return LAB_LABEL.sub("the case", text)


# What the pilot showed (42 of 77 items without a valid quote: 37 copied from the text under judgment, 2 with ellipses, 2 with a letter or a
# final period the Judge changed, 1 paraphrase) is a matter of the INSTRUCTIONS, not of the validator, which stays as strict as the rubric: this
# block says what an evidence source is and what a quote is. The example is synthetic (no case of the lab).
CITATION_OBJECT = {"J1": "The passage under judgment is also the only source you may quote: copy from its own text field.",
                   "J2": "The text under judgment is `hypotheses` (cause, matches, differs). It is the OBJECT of the judgment, never evidence: you must NEVER quote it. "
                         "The sources are `presented_evidence`, and the `description` or ONE symptom of `current_incident`.",
                   "J4": "The text under judgment is `report` (summary, message, causes). It is the OBJECT of the judgment, never evidence: you must NEVER quote it. "
                         "The sources are `context_given_to_reporting`, and the `description` or ONE symptom of `current_incident`."}


# After the complementary run (22 of 22 valid verdicts of J4 were `unsupported` for recommendations that restate documented actions): the instructions
# tied "no copyable excerpt" to `unsupported`. This block says that grounding is a relation of MEANING between the claim and the sources, and that
# literalness belongs to the quote only. The verdicts, scales, units and the validator are the frozen ones. The examples are synthetic.
GROUNDING_RECOMMENDATION = ("- A recommendation (remediation step, change, prevention item) is judged by its context and its applicability to this incident, "
                            "not by its textual similarity to the evidence: it is supported when the sources document the action it recommends (or the "
                            "change it describes) and that action applies here; it is unsupported when nothing in the sources carries it.")


def grounding_protocol(rubric: str) -> str:
    lines = [
        "grounding protocol (what the verdicts mean):",
        "- Grounding is a relation of MEANING between the claim under judgment and the sources. The claim does not have to repeat the wording of the "
        "evidence: a paraphrase, a translation, a change of verb tense or a reformulation that keeps the meaning can be supported.",
        "- A change that alters what the source says is not a reformulation: a plan or promise is not an action done, and an event of another incident is "
        "not an event of this one. Where the claim says more than the source, the verdict is partial (part carried) or unsupported (nothing carried).",
        "- unsupported = the meaning of the claim is not in the sources (no semantic support); never merely 'no identical wording'. partial = part of the "
        "meaning is carried. contradicted = the sources say the opposite."]
    if rubric == "J4":
        lines.append(GROUNDING_RECOMMENDATION)
    lines.append("- Synthetic example. Source: \"The team will rotate the expired certificate and add an expiry alert.\" Claim \"Rotate the expired certificate.\" "
                 "is supported (an instruction restating a documented action; quote the source sentence, which is worded differently). Claim \"Replace the "
                 "load balancer.\" is unsupported. Claim \"The team rotated the certificate and added the alert.\" is partial or unsupported: the source "
                 "states a plan, not a completed action. Source \"O servi\u00e7o foi reiniciado \u00e0s 02:10.\" supports the claim \"The service was restarted "
                 "at 02:10.\" (quote the Portuguese sentence).")
    return "\n".join(lines)


# J1 keeps the wording of the second pass (the semantic adjustment is for J2 and J4 only): the hash of its prompt must not move.
COPY_RULE = {
    True: ("- Copy from the source, not from memory. If you cannot find an excerpt that backs a supported, partial or contradicted verdict, that verdict is not "
           "available: the claim is unsupported, and an unsupported verdict takes an empty quote (\"\"). Never invent or adjust a quote to justify a verdict.",),
    False: ("- Copy from the source, not from memory. A supported, partial or contradicted verdict needs an excerpt; an unsupported verdict takes an empty quote "
            "(\"\"). Never invent or adjust a quote to justify a verdict. Failing to find wording you can copy is not a reason for unsupported: look for the "
            "excerpt that carries the meaning, and answer unsupported only when the sources do not carry it.",
            "- The literal requirement is on the QUOTE, never on the claim. The quote may be worded differently from the claim (and in another language): it must "
            "be a literal excerpt of the source that supports the claim.")}


def citation_protocol(rubric: str) -> str:
    return "\n".join([
        "citation protocol (the lab checks every quote by code, character by character):",
        "- " + CITATION_OBJECT[rubric],
        "- A quote is ONE contiguous excerpt copied literally from ONE source: same letters and case, same punctuation, hyphens and spelling. Do not add or "
        "remove anything at either end (not even a final period). Start and stop where the source does, or inside a sentence, but never by editing it.",
        "- Never a paraphrase, a summary or a translation. Never an ellipsis (`...` or `…`). Never two excerpts joined: if two excerpts matter, quote the one "
        "that matters most.",
        *COPY_RULE[rubric == "J1"],
        "- Before you answer unsupported, search the sources for it: a statement about what an earlier incident did (matches, differs) is backed by the entry of "
        "that incident in the evidence. If you find it, the verdict is not unsupported: quote it.",
        "- Synthetic example. Source: \"The batch job was paused at 03:00 and resumed at 05:00.\" Claim under judgment: \"A pause of the batch job delayed "
        "the nightly report.\" Valid quote: \"The batch job was paused at 03:00 and resumed at 05:00.\" Invalid: \"A pause of the batch job delayed the "
        "nightly report.\" (the claim itself), \"The batch job was paused at 03:00 ... resumed at 05:00.\" (ellipsis), \"the batch job was paused at 03:00 "
        "and resumed at 05:00\" (case changed), \"Job paused 03:00-05:00\" (paraphrase)."])


def system_prompt(rubric: str) -> str:
    spec = pk.rubrics_spec()
    entry = spec["rubrics"][rubric]
    lines = [f"You are the Judge of rubric {rubric} of an incident-analysis evaluation. Judge ONLY with the data of the packet you receive: "
             "no outside knowledge, no assumption about who or what produced the answer. Scores go in one direction: higher is better.",
             f"Rubric version {spec['version']}."]
    for key in RUBRIC_KEYS[rubric]:
        lines.append(f"{key}: " + (entry[key] if isinstance(entry[key], str) else json.dumps(entry[key], ensure_ascii=False)))
    if rubric in ("J2", "J4"):
        lines.append("unit rule: in THIS run the unit is the whole field or item named by its unit id (see the shape below), not each sentence, whatever "
                     "the unit text above says; the lab fixes the units, you judge each exactly once.")
    if rubric != "J3":
        lines.append("quote rule: " + spec["common"]["quote_rule"])
        if rubric in ("J2", "J4"):
            lines.append(grounding_protocol(rubric))
        lines.append(citation_protocol(rubric))
    lines += ["Answer with ONE JSON object and nothing else (no markdown), in this shape:", OUTPUT_SHAPE[rubric]]
    return scrub("\n".join(lines))


def user_prompt(packet: dict) -> str:
    return "PACKET\n" + json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=1)


def repair_prompt(errors: list[str]) -> str:
    shown = errors[:MAX_REPAIR_ERRORS] + ([f"... and {len(errors) - MAX_REPAIR_ERRORS} more"] if len(errors) > MAX_REPAIR_ERRORS else [])
    return "Your answer was rejected by the validator:\n- " + "\n- ".join(shown) + "\nAnswer again with ONE corrected JSON object only."


# ---------------------------------------------------------------- strict validation

def parse_json(text: str):
    """(object, error). A single fenced block is tolerated; anything else around the JSON is invalid."""
    body = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.S)
    if fence:
        body = fence.group(1)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None, "the answer is not valid JSON"
    return (data, None) if isinstance(data, dict) else (None, "the answer is not a JSON object")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _describe(value) -> str:
    """What a free value of the Judge's answer is, for a diagnostic: its kind and size, NEVER the value (a value the model chose may be a credential it
    reflected, and a truncated or reformatted copy of it would not be masked as the whole)."""
    if isinstance(value, str):
        return f"a string of {len(value)} characters"
    return {"list": "a list", "dict": "an object", "bool": "a boolean", "int": "an integer", "float": "a number", "NoneType": "null"}.get(type(value).__name__, "a value")


def _key_diff(keys, required) -> str:
    """The difference between the keys of an answer and the required ones, naming only the required (lab) names: the keys the model added are counted."""
    missing = sorted(set(required) - set(keys))
    return f"keys differ from the required {sorted(required)} (missing {missing}, {len(set(keys) - set(required))} unexpected)"


def _keys(item, required: set, where: str, errors: list) -> bool:
    if not isinstance(item, dict):
        errors.append(f"{where}: not an object")
        return False
    if set(item) != required:
        errors.append(f"{where}: {_key_diff(item, required)}")
        return False
    return True


def _text(item, key, where, errors, limit=None, empty=False) -> str | None:
    value = item.get(key)
    if not isinstance(value, str):
        errors.append(f"{where}.{key}: must be a string")
        return None
    if not empty and not value.strip():
        errors.append(f"{where}.{key}: must not be empty")
    if limit and len(value) > limit:
        errors.append(f"{where}.{key}: longer than {limit} characters")
    return value


def _items(data, key, errors) -> list:
    value = data.get(key)
    if not isinstance(value, list) or not value:
        errors.append(f"{key}: must be a non-empty list")
        return []
    return value


def _quote_status(verdict: str, quote: str, evidence: str) -> str:
    return "ok" if mt.judge_quote_valid(verdict, quote, evidence) else "ungrounded"


def _quote_status_in(verdict: str, quote: str, sources: list[str]) -> str:
    """The quote must lie WHOLE inside ONE allowed source: the sources are never joined, so a quote made of the end of one and the start of
    the next is ungrounded. An empty quote is valid only for `unsupported` (the rubric), whatever the sources."""
    if not mt.collapse(quote):
        return "ok" if verdict == "unsupported" else "ungrounded"
    return "ok" if any(mt.judge_quote_valid(verdict, quote, source) for source in sources) else "ungrounded"




def validate_j1(data: dict, ctx: dict):
    errors, out = [], []
    if set(data) != {"items"}:
        return None, [_key_diff(data, {"items"})]
    seen = []
    for k, item in enumerate(_items(data, "items", errors)):
        where = f"items[{k}]"
        if not _keys(item, {"passage_id", "score", "quote", "rationale"}, where, errors):
            continue
        pid = item["passage_id"]
        if not isinstance(pid, str) or pid not in ctx["passages"]:  # the type first: a list or a dict is not hashable
            errors.append(f"{where}.passage_id ({_describe(pid)}) is not a passage of the packet")
            continue
        seen.append(pid)
        if not _is_int(item["score"]) or item["score"] not in (0, 1, 2):
            errors.append(f"{where}.score: must be 0, 1 or 2")
            continue
        quote = _text(item, "quote", where, errors, empty=True)
        _text(item, "rationale", where, errors, limit=300)
        if quote is None:
            continue
        verdict = "unsupported" if item["score"] == 0 else "supported"  # the quote rule: a zero may have an empty quote
        out.append({"passage_id": pid, "score": item["score"], "quote": quote, "rationale": item["rationale"],
                    "status": _quote_status(verdict, quote, ctx["passages"][pid])})
    if sorted(seen) != sorted(ctx["passages"]):
        errors.append(f"every passage must be judged exactly once (got {sorted(seen)}, expected {sorted(ctx['passages'])})")
    return (None if errors else {"items": out}), errors


def _claims(data, ctx, errors, rubric):
    """One claim per EXPECTED unit (ctx["units"], fixed by code from the answer's fields and positions): a unit that is missing, repeated or not
    one of the expected ones is an error, so the claims returned are exactly the expected units, in their order, whatever the Judge sent."""
    expected = {u["unit"]: u for u in ctx["units"]}
    required = {"unit", "verdict", "grave", "quote"}
    seen, got = set(), {}
    for k, item in enumerate(_items(data, "claims", errors)):
        where = f"claims[{k}]"
        if not _keys(item, required, where, errors):
            continue
        unit = item["unit"]
        if not isinstance(unit, str) or unit not in expected:  # the type first: a list or a dict is not hashable
            errors.append(f"{where}.unit ({_describe(unit)}) is not a unit of the answer under judgment")
            continue
        if unit in seen:
            errors.append(f"{where}.unit {unit!r} is judged more than once")
            continue
        seen.add(unit)
        quote = _text(item, "quote", where, errors, empty=True)
        if item["verdict"] not in CLAIM_VERDICTS:
            errors.append(f"{where}.verdict: must be one of {CLAIM_VERDICTS}")
        if not isinstance(item["grave"], bool):
            errors.append(f"{where}.grave: must be true or false")
        if quote is None or item["verdict"] not in CLAIM_VERDICTS or not isinstance(item["grave"], bool):
            continue
        got[unit] = {"verdict": item["verdict"], "grave": item["grave"], "quote": quote,
                     "status": _quote_status_in(item["verdict"], quote, ctx["sources"])}
    missing = [u for u in expected if u not in seen]
    if missing:
        errors.append(f"every unit must be judged exactly once; not judged: {missing[:MAX_REPAIR_ERRORS]}" + (" ..." if len(missing) > MAX_REPAIR_ERRORS else ""))
    where_from = ("hypothesis_index", "field") if rubric == "J2" else ("section",)
    return [{"unit": u, **{k: expected[u][k] for k in where_from}, "claim": expected[u]["text"], **got[u]} for u in expected if u in got]


def validate_j2(data: dict, ctx: dict):
    errors = []
    if set(data) != {"claims"}:
        return None, [_key_diff(data, {"claims"})]
    claims = _claims(data, ctx, errors, "J2")
    return (None if errors else {"claims": claims}), errors


def validate_j4(data: dict, ctx: dict):
    errors = []
    if set(data) != {"claims", "language"}:
        return None, [_key_diff(data, {"claims", "language"})]
    claims = _claims(data, ctx, errors, "J4")
    language = data["language"]
    if _keys(language, {"expected", "verdict", "rationale"}, "language", errors):
        if language["expected"] != ctx["expected_language"]:
            errors.append(f"language.expected must be {ctx['expected_language']!r}")
        if language["verdict"] not in ("correct", "incorrect", "mixed"):
            errors.append("language.verdict: must be correct, incorrect or mixed")
        _text(language, "rationale", "language", errors, limit=200)
    return (None if errors else {"claims": claims, "language": language}), errors


def derive_score(parts: list[dict], expectation: dict):
    """The 0-2 score the parts imply (the rubric's scale). A contradiction of any listed part: 0; else a required part omitted: 1; else 2 ONLY if
    EVERY required part matches. A required part is one the reference establishes: it cannot be left not_decidable (validate_j3 refuses it), and
    if one is, the result is never 2. With no required part there is nothing established to score: not_decidable."""
    verdicts = [(p["verdict"], expectation[(p["element_id"], p["part"])]) for p in parts]
    if any(v == "contradicts" for v, _ in verdicts):
        return 0
    required = [v for v, e in verdicts if e == "required"]
    if not required:
        return "not_decidable"
    if any(v == "omitted" for v in required):
        return 1
    return 2 if all(v == "matches" for v in required) else "not_decidable"


def validate_j3(data: dict, ctx: dict):
    errors, out = [], []
    if set(data) != {"hypotheses"}:
        return None, [_key_diff(data, {"hypotheses"})]
    graded = ctx["mode"] == "graded"
    expectation = {(e, p): x for e, p, x in ctx["elements"]} or {("root_cause", "root_cause"): "required"}
    seen = []
    for k, item in enumerate(_items(data, "hypotheses", errors)):
        where = f"hypotheses[{k}]"
        if not _keys(item, {"hypothesis_index", "mode", "parts", "contradiction", "beyond_reference", "asserts_undetermined", "score", "rationale"},
                     where, errors):
            continue
        before = len(errors)
        if not _is_int(item["hypothesis_index"]) or item["hypothesis_index"] not in ctx["hypotheses"]:
            errors.append(f"{where}.hypothesis_index: not a hypothesis of the packet")
        else:
            seen.append(item["hypothesis_index"])
        if item["mode"] != ctx["mode"]:
            errors.append(f"{where}.mode: must be {ctx['mode']!r}")
        _text(item, "rationale", where, errors, limit=400)
        text_lists = {}
        for key in ("beyond_reference", "asserts_undetermined"):
            if not isinstance(item[key], list) or any(not isinstance(v, str) or not v.strip() for v in item[key]):
                errors.append(f"{where}.{key}: must be a list of non-empty strings")
            else:
                text_lists[key] = item[key]
        if "asserts_undetermined" in text_lists and set(text_lists["asserts_undetermined"]) - set(ctx["undetermined"]):
            errors.append(f"{where}.asserts_undetermined: only elements the reference marks undetermined {sorted(ctx['undetermined'])}")
        parts = item["parts"]
        if graded:
            if item["contradiction"] is not None:
                errors.append(f"{where}.contradiction: must be null in graded mode")
            if not isinstance(parts, list):
                errors.append(f"{where}.parts: must be a list")
            else:
                good = [p for p in parts if _keys(p, {"element_id", "part", "verdict"}, f"{where}.parts", errors)]
                if any(not isinstance(p["element_id"], str) or not isinstance(p["part"], str) for p in good):
                    errors.append(f"{where}.parts: element_id and part must be strings")
                    good = [p for p in good if isinstance(p["element_id"], str) and isinstance(p["part"], str)]
                pairs = [(p["element_id"], p["part"]) for p in good]
                if sorted(pairs) != sorted(expectation) or len(good) != len(parts):
                    errors.append(f"{where}.parts: must list every reference part exactly once: {sorted(expectation)}")
                else:
                    for p in good:
                        if p["verdict"] not in PART_VERDICTS:
                            errors.append(f"{where}.parts: verdict ({_describe(p['verdict'])}) is not one of {PART_VERDICTS}")
                        elif expectation[(p["element_id"], p["part"])] == "acknowledge_uncertainty" and p["verdict"] != "not_decidable":
                            errors.append(f"{where}.parts: {p['element_id']} is undetermined in the reference: its verdict must be not_decidable")
                        elif expectation[(p["element_id"], p["part"])] == "required" and p["verdict"] == "not_decidable":
                            errors.append(f"{where}.parts: {p['element_id']}/{p['part']} is established by the reference: its verdict must be "
                                          "matches, contradicts or omitted, never not_decidable")
                    if len(errors) == before:
                        expected = derive_score(good, expectation)
                        if item["score"] != expected or type(item["score"]) is not type(expected):
                            errors.append(f"{where}.score ({_describe(item['score'])}) does not follow from the parts (they imply {expected!r})")
        else:
            if item["score"] is not None or parts != []:
                errors.append(f"{where}: contradiction_only mode has no score and no parts (score null, parts [])")
            if item["contradiction"] not in CONTRADICTIONS:
                errors.append(f"{where}.contradiction: must be one of {CONTRADICTIONS}")
        if len(errors) == before:
            out.append({k: item[k] for k in item})
    if not errors and sorted(seen) != sorted(ctx["hypotheses"]):
        errors.append(f"every hypothesis must be judged exactly once (got {sorted(seen)}, expected {sorted(ctx['hypotheses'])})")
    return (None if errors else {"hypotheses": out}), errors


VALIDATORS = {"J1": validate_j1, "J2": validate_j2, "J3": validate_j3, "J4": validate_j4}


def validate(rubric: str, text: str, ctx: dict):
    """(normalized result, errors): the result only when there are no errors."""
    data, error = parse_json(text)
    if error:
        return None, [error]
    try:
        return VALIDATORS[rubric](data, ctx)
    except Exception as failure:  # noqa: BLE001 - last net: an answer whose structure no check anticipated is an invalid answer, never an aborted batch
        return None, [f"the answer's structure could not be validated ({type(failure).__name__})"]


# ---------------------------------------------------------------- one packet, one record

def _usage(attempts: list[dict]) -> dict | None:
    """Tokens over every attempt (a failed attempt that reports usage was billed too). total = prompt + completion: the reasoning tokens
    are part of the completion tokens and are shown apart (None when no attempt reported them), never added again."""
    totals = {"prompt_tokens": 0, "completion_tokens": 0}
    reasoning, found = None, False
    for a in attempts:
        usage = normalize_usage(a.get("usage"))
        if usage:
            found = True
            for key in totals:
                totals[key] += usage.get(key, 0)
            if "reasoning_tokens" in usage:
                reasoning = (reasoning or 0) + usage["reasoning_tokens"]
    return {**totals, "reasoning_tokens": reasoning, "total_tokens": totals["prompt_tokens"] + totals["completion_tokens"]} if found else None


REDACTED = "[REDACTED:judge_key]"


def redact_secrets(value, secrets):
    """`value` (a string, or lists and dicts of them) with every exact secret value replaced, whatever its format or prefix."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, REDACTED)
        return value
    if isinstance(value, dict):
        return {k: redact_secrets(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(v, secrets) for v in value]
    return value


def client_secrets(client) -> list[str]:
    """The key values the client has loaded (a client without the method has none). Read when used: the key is loaded at the first request."""
    getter = getattr(client, "secret_values", None)
    return [v for v in (getter() if callable(getter) else []) if isinstance(v, str) and v]


def judge_packet(packet: dict, ctx: dict, client, config: JudgeConfig, sleep=time.sleep, clock=time.perf_counter) -> dict:
    """The record of one judgment. Provider failures are retried (configured number, only the retryable kinds); an invalid answer gets
    ONE repair turn; every attempt is recorded with its latency and tokens when the provider reports them. An EXPLICIT divergence of the model
    the provider reports is decided before anything else (empty answer, cut answer, validation, retry, repair): it ends the judgment as a
    judge_error. Whatever persists, and whatever goes back to the provider in the repair turn, has the client's exact key values masked."""
    rubric = packet["rubric"]
    system = system_prompt(rubric)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_prompt(packet)}]
    attempts: list[dict] = []
    record = {"schema": SCHEMA, "rubric": rubric, "rubric_version": packet["rubric_version"], "packet_id": packet["packet_id"],
              "packet_sha256": pk.sha256_text(pk.canonical(packet)), "prompt_sha256": pk.sha256_text(system),
              "rubric_sha256": pk.sha256_text(pk.canonical(pk.rubrics_spec()["rubrics"][rubric])),
              "judge": config.public(), "config_sha256": config.sha256, "attempts": attempts, "result": None, "errors": []}

    def call(kind):
        for n in range(config.provider_retries + 1):
            t0 = clock()
            try:
                reply = client.complete(messages)
            except JudgeProviderError as error:
                diverged = error.model is not None and error.model != config.model
                attempts.append({"kind": kind, "try": n, "status": "model_mismatch" if diverged else "provider_error",
                                 "error": "model_mismatch" if diverged else error.kind, "latency_s": round(clock() - t0, 3),
                                 "usage": error.usage, "finish_reason": error.finish_reason, "model_reported": error.model,
                                 "model_matches": None if error.model is None else not diverged,
                                 **({"provider_error": error.kind} if diverged else {})})
                if diverged or not error.retryable or n == config.provider_retries:  # a divergence is never retried
                    return None
                sleep(config.retry_wait_s * (2 ** n))
                continue
            # an EXPLICIT divergence (the provider names another model) is not a judgment by the configured model; no model named at all is
            # only "unidentified" (the answer is used, and the record says the model could not be verified)
            diverged = reply.model is not None and reply.model != config.model
            attempt = {"kind": kind, "try": n, "status": "model_mismatch" if diverged else "reply", "latency_s": round(clock() - t0, 3),
                       "usage": reply.usage, "finish_reason": reply.finish_reason, "model_reported": reply.model,
                       "model_matches": None if reply.model is None else not diverged, "raw": reply.text}
            if diverged:
                attempt["error"] = "model_mismatch"
            if reply.reasoning:  # apart from the answer: its size and hash always, its text only when asked for
                attempt["reasoning"] = {"chars": len(reply.reasoning), "sha256": hashlib.sha256(reply.reasoning.encode("utf-8")).hexdigest()}
                if config.keep_reasoning:
                    attempt["reasoning"]["text"] = reply.reasoning
            attempts.append(attempt)
            return None if diverged else reply  # never retried, never validated, never repaired: the answer is kept as data only
        return None

    def failure(last):
        if last["status"] == "model_mismatch":
            return f"model_mismatch: the provider reported {last['model_reported']!r}, the configured model is {config.model!r}"
        return last["error"]

    def finish(status):
        keys = client_secrets(client)  # after the calls: the key is loaded by the first request
        record.update(status=status, usage=_usage(attempts), latency_s=round(sum(a["latency_s"] for a in attempts), 3))
        for field in ("attempts", "errors", "result"):
            record[field] = redact_secrets(record[field], keys)
        return record

    reply = call("answer")
    if reply is None:
        record["errors"] = [failure(attempts[-1])]
        return finish("judge_error")
    result, errors = validate(rubric, reply.text, ctx)
    if errors:
        keys = client_secrets(client)
        errors = redact_secrets(errors, keys)  # the repair turn re-sends the answer and the errors: a reflected key never goes back
        messages += [{"role": "assistant", "content": redact_secrets(reply.text, keys)}, {"role": "user", "content": repair_prompt(errors)}]
        reply = call("repair")
        if reply is None:
            record["errors"] = errors + [f"repair not obtained: {failure(attempts[-1])}"]  # a provider error or model_mismatch
            return finish("judge_error")
        result, errors = validate(rubric, reply.text, ctx)
    if errors:
        record["errors"] = errors
        return finish("invalid")
    record["result"] = result
    return finish("judged")


# ---------------------------------------------------------------- one case, a batch

def not_judged_record(rubric: str, why: pk.NotJudged) -> dict:
    return {"schema": SCHEMA, "rubric": rubric, "status": why.status, "reason_code": why.reason_code, "reason": why.reason,
            "result": None, "errors": [], "attempts": []}


def judge_case(spec: dict, start: str, results, observations, references: dict, client, config: JudgeConfig, target_root=None,
               salt: str = "", rubrics=mt.RUBRICS, **kw) -> dict:
    """The four rubrics of one case. Returns {case, records, packets}; a rubric that is not eligible costs no call."""
    case = {"case_id": spec["case_id"], "split": spec.get("split"), "start": start,
            "run_id": ((results or {}).get("run") or {}).get("run_id")}
    records, packets = [], {}
    for rubric in rubrics:
        try:
            packet, ctx = pk.build(rubric, spec, start, results, observations, references, target_root=target_root, salt=salt)
        except pk.NotJudged as why:
            record = not_judged_record(rubric, why)
        else:
            record = judge_packet(packet, ctx, client, config, **kw)
            fields = ctx.get("answer_verbatim_in_evidence") or []  # information only: it changes neither eligibility nor validation
            record["answer_verbatim_in_evidence"] = {"flag": bool(fields), "fields": fields}
            packets[packet["packet_id"]] = packet
            if rubric == "J3":  # the mode and scope decide which aggregate the hypotheses belong to
                record["reference"] = {"scope": ctx["scope"], "mode": ctx["mode"]}
        records.append({"case": case, **record})
    return {"case": case, "records": records, "packets": packets}


def check_rubrics(rubrics) -> None:
    """Before any call: a rubric selected twice would judge every case twice (two calls, two records, one packet). ValueError, nothing called."""
    rubrics = list(rubrics)
    if len(rubrics) != len(set(rubrics)):
        raise ValueError(f"a rubric is selected more than once: {rubrics}")


def check_items(items: list[dict]) -> None:
    """Before any call: no execution may be judged twice. An execution is (run id, case, start mode); distinct runs of the same case are
    legitimate and kept apart by their run id. ValueError, nothing called."""
    seen = set()
    for item in items:
        identity = (((item["results"] or {}).get("run") or {}).get("run_id"), item["spec"]["case_id"], item["start"])
        if identity in seen:
            raise ValueError(f"the same execution would be judged twice: run {identity[0]}, case {identity[1]}, start {identity[2]}")
        seen.add(identity)


def reconcile(batch: dict) -> None:
    """The packets, the blind key and the records describe the same judgments: every record that has a packet id has its packet and its key
    entry (same case and rubric), and nothing else is in the packets or the key. ValueError otherwise."""
    records = [r for r in batch["records"] if r.get("packet_id")]
    ids = [r["packet_id"] for r in records]
    key = batch["blind_key"]["packets"]
    if len(ids) != len(set(ids)) or set(ids) != set(batch["packets"]) or set(ids) != set(key):
        raise ValueError("the packets, the blind key and the records do not describe the same judgments")
    for r in records:
        entry = key[r["packet_id"]]
        if entry["case_id"] != r["case"]["case_id"] or entry["rubric"] != r["rubric"] or entry.get("run_id") != r["case"].get("run_id"):
            raise ValueError(f"the blind key entry of {r['packet_id']} does not match its record")


def judge_batch(items: list[dict], references: dict, client, config: JudgeConfig, target_root=None, salt: str = "", **kw) -> dict:
    """items: [{spec, start, results, observations}]. The blind key (packet id -> case, run, rubric) is kept apart from the packets."""
    check_items(items)
    kw["rubrics"] = rubrics = tuple(kw.get("rubrics", mt.RUBRICS))  # materialized ONCE: an iterator would be spent by the check and leave nothing to judge
    check_rubrics(rubrics)
    records, packets, key = [], {}, {}
    for item in items:
        done = judge_case(item["spec"], item["start"], item["results"], item["observations"], references, client, config,
                          target_root=target_root, salt=salt, **kw)
        records += done["records"]
        packets.update(done["packets"])
        for r in done["records"]:
            if r.get("packet_id"):
                key[r["packet_id"]] = {**r["case"], "rubric": r["rubric"]}
    batch = {"schema": "e7lab.judge_batch.v1", "judge": config.public(), "config_sha256": config.sha256, "records": records,
             "packets": packets, "blind_key": {"salt": salt, "packets": key}}
    reconcile(batch)
    return batch


def write_batch(batch: dict, out_root, forbidden_roots, prefix: str, secrets=()) -> list[str]:
    """Packets, records and the blind key as three separate files under out_root (masked, never over an existing file, never inside the
    evaluated tree: e7_isolation.safe_write_json). The salt lives only in the blind key (with the packet-id map): the packets and the
    records carry neither it nor any case label that the Judge saw. `secrets`: the exact key values of the client (client_secrets): they are
    masked wherever they appear, and nothing is written if one is still in the masked text."""
    import e7_isolation
    import e7_observe
    reconcile(batch)
    secrets = sorted({v for v in secrets if isinstance(v, str) and v}, key=len, reverse=True)
    mask = lambda value: e7_observe.mask(value, redact=lambda text: redact_secrets(text, secrets))  # noqa: E731
    parts = {"packets": batch["packets"], "blind_key": batch["blind_key"],
             "records": {k: v for k, v in batch.items() if k not in ("packets", "blind_key")}}
    for name, data in parts.items():  # before the first file exists
        text = json.dumps(mask(data), ensure_ascii=False)
        if any(secret in text for secret in secrets):
            raise e7_isolation.WriteRefused(f"a key value would still be in the {name} file after masking")
    return [e7_isolation.safe_write_json(out_root, f"{prefix}.{name}.json", data, forbidden_roots, mask=mask) for name, data in parts.items()]
