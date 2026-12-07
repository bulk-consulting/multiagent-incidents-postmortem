"""Test: agents/shared/llm_config.py, the configuration of the LLM clients (NVIDIA NIM only) and the protection of the keys.
Offline: no network (the guard blocks everything outside this machine), no real key, no model call. All values are made up
and passed as arguments, so the repository's .env is not read for them.

Covers: NIM unchanged (the .env only, KeyError without a key, the process environment ignored), a configuration that asks
for DeepInfra (removed in step 3 of the E7 refactor) or another provider refused with an explicit error and no fallback to
NIM, LLM_PROVIDER still read from the process environment first, the key never shown, the NIM client built as before with no
endpoint workaround, and DEEPINFRA_API_KEY (the historical credential, also exported) still in the redaction.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_llm_config
"""
import json
import os

from agents.shared import context_trace as ct
from agents.shared import redaction
from agents.shared import llm_config as lc
from agents.triage.tests.checks import Checker

checker = Checker()
FAKE_NIM = "nvapi-FAKENIMKEY0000000000"
FAKE_DI = "FAKE-DEEPINFRA-KEY-123456"
NIM_ENV = {"NVIDIA_API_KEY": FAKE_NIM}


def raises(exc, fn):
    try:
        fn()
    except exc as error:
        return True, str(error)
    except Exception as error:  # noqa: BLE001
        return False, f"{type(error).__name__}: {error}"
    return False, "no exception"


print("NIM: the default, exactly as before")
nim = lc.resolve(env={**NIM_ENV, "NVIDIA_BASE_URL": "https://nim.example/v1", "LLM_MODEL": "model-nim"}, environ={})
checker.check("provider nim; endpoint, model and key from the .env values",
              (nim.provider, nim.base_url, nim.model, nim.api_key) == ("nim", "https://nim.example/v1", "model-nim", FAKE_NIM))
defaults = lc.resolve(env=NIM_ENV, environ={})
checker.check("defaults: the NIM URL and the Nemotron model the code always used",
              (defaults.base_url, defaults.model) == ("https://integrate.api.nvidia.com/v1", "nvidia/nemotron-3.5-super-vl-120b-a12b"))
ignored = lc.resolve(env=NIM_ENV, environ={"NVIDIA_API_KEY": "nvapi-OTHER", "LLM_MODEL": "other", "NVIDIA_BASE_URL": "https://x/v1",
                                          "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_MODEL": "m"})
checker.check("NIM reads the .env only: the process environment (and the DeepInfra variables) change nothing",
              (ignored.base_url, ignored.model, ignored.api_key) == (defaults.base_url, defaults.model, FAKE_NIM))
ok, _ = raises(KeyError, lambda: lc.resolve(env={}, environ={}))
checker.check("without NVIDIA_API_KEY: KeyError, as the Research agent always did", ok)
checker.check("telemetry needs no key: public_settings works without one",
              lc.public_settings(env={}, environ={}) == {"provider": "nim", "model": defaults.model, "endpoint_host": "integrate.api.nvidia.com"})
for value in ("", "  ", "NIM", " nim "):
    checker.check(f"LLM_PROVIDER={value!r} means nim", lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": value}).provider == "nim")
checker.check("LLM_PROVIDER=nim wins over DeepInfra variables that happen to be set",
              lc.resolve(env={**NIM_ENV, "LLM_PROVIDER": "nim", "DEEPINFRA_API_KEY": FAKE_DI}, environ={}).provider == "nim")

print("\nDeepInfra (removed) or another provider: an explicit error, never NIM")
for label, env, environ in (("process environment", NIM_ENV, {"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI}),
                            (".env", {**NIM_ENV, "LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI}, {}),
                            ("any case and blanks", NIM_ENV, {"LLM_PROVIDER": " DeepInfra "})):
    ok, message = raises(ValueError, lambda: lc.resolve(env=env, environ=environ))
    checker.check(f"LLM_PROVIDER=deepinfra ({label}), with a valid NIM key at hand: an error that says it was removed, no fallback",
                  ok and "no longer supported" in message and "no fallback" in message and FAKE_NIM not in message
                  and FAKE_DI not in message, message)
ok, message = raises(ValueError, lambda: lc.public_settings(env={**NIM_ENV, "LLM_PROVIDER": "deepinfra"}, environ={}))
checker.check("telemetry does not turn it into NIM either: public_settings refuses it too", ok and "deepinfra" in message, message)
ok, _ = raises(ValueError, lambda: lc.resolve(env={**NIM_ENV, "LLM_PROVIDER": "deepinfra"}, environ={"LLM_PROVIDER": "  "}))
checker.check("a blank LLM_PROVIDER in the process environment counts as unset: the .env value is refused", ok)
checker.check("precedence kept: LLM_PROVIDER=nim in the process environment over deepinfra in the .env",
              lc.resolve(env={**NIM_ENV, "LLM_PROVIDER": "deepinfra"}, environ={"LLM_PROVIDER": "nim"}).provider == "nim")
ok, _ = raises(ValueError, lambda: lc.resolve(env={**NIM_ENV, "LLM_PROVIDER": "nim"}, environ={"LLM_PROVIDER": "deepinfra"}))
checker.check("...and deepinfra in the process environment over nim in the .env: refused", ok)
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": "openai"}))
checker.check("an unknown provider is an error, not nim", ok and "no fallback" in message, message)
checker.check("the DeepInfra settings and workarounds are gone from the module",
              not any(hasattr(lc, n) for n in ("DEEPINFRA", "DEEPINFRA_BASE_URL", "DEEPINFRA_MODEL", "DEEPINFRA_KEY_VAR",
                                               "HTTP_CLIENT_PROVIDERS", "use_exact_endpoint", "manifest_fields",
                                               "ensure_whole_pipeline_supported", "_checked_base_url")))

print("\nThe key is never shown")
for shown in (repr(nim), str(nim), json.dumps(nim.public()), json.dumps(lc.public_settings(env=NIM_ENV, environ={}))):
    checker.check(f"the NIM key is not in {shown[:40]!r}...", FAKE_NIM not in shown)

print("\nThe client: NIM unchanged")
from langchain_nvidia_ai_endpoints import ChatNVIDIA  # noqa: E402

TEMP, MAXTOK, TIMEOUT = 1.0, 4096, 300
built_nim = lc.make_chat_model(defaults, temperature=TEMP, max_completion_tokens=MAXTOK, timeout=TIMEOUT)
old_style = ChatNVIDIA(model="nvidia/nemotron-3.5-super-vl-120b-a12b", api_key=FAKE_NIM,
                       base_url="https://integrate.api.nvidia.com/v1", temperature=TEMP, max_completion_tokens=MAXTOK, timeout=TIMEOUT)


def facts(m):
    return (m.model, m.base_url, m.temperature, m.max_tokens, m._client.infer_path, m._client.infer_url, m._client.timeout)


checker.check("NIM: the client is built exactly as the Research agent built it before (model, URL, temperature, max_tokens, "
              "inference path and URL, timeout)", facts(built_nim) == facts(old_style), f"{facts(built_nim)} vs {facts(old_style)}")
checker.check("NIM: no endpoint workaround (the library's own inference path is untouched)",
              built_nim._client.infer_path == "{base_url}/chat/completions")
checker.check("the key is not in the repr of the client", FAKE_NIM not in repr(built_nim))

print("\nProtection of secrets: DEEPINFRA_API_KEY (historical credential), also exported in the environment")
checker.check("DEEPINFRA_API_KEY is still in the list of secrets (it may stay in an old .env or environment)",
              "DEEPINFRA_API_KEY" in redaction._SECRET_ENV_KEYS)
saved_env = {k: os.environ.get(k) for k in ("DEEPINFRA_API_KEY", "NVIDIA_API_KEY")}
saved_cache = redaction._secret_values
try:
    os.environ["DEEPINFRA_API_KEY"], os.environ["NVIDIA_API_KEY"] = FAKE_DI, FAKE_NIM
    redaction._secret_values = None  # the secrets are read once per process: read them again
    text = f"call failed for key {FAKE_DI} (and the NIM key {FAKE_NIM}) at https://api.deepinfra.com/v1/openai"
    redacted, changed = redaction.redact(text)
    checker.check("an exported DeepInfra key is removed from the captured text", changed and FAKE_DI not in redacted, redacted)
    checker.check("an exported NVIDIA key is removed too (the rule covers every key of the list)", FAKE_NIM not in redacted, redacted)
    field = ct.text_field(text, "text")
    checker.check("text_field in text mode stores the redacted copy only", FAKE_DI not in json.dumps(field) and field["redacted"] is True)
    checker.check("ordinary text, the endpoint and the model name are not touched",
                  redaction.redact("model nvidia/NVIDIA-Nemotron-3.5-Super-VL at api.deepinfra.com")[1] is False)
    for name in ("DEEPINFRA_API_KEY", "NVIDIA_API_KEY"):
        os.environ[name] = "short"  # under 6 characters: never treated as a secret (it would mangle ordinary text)
    redaction._secret_values = None
    checker.check("a very short exported value is ignored", "short" in redaction.redact("a short text")[0])
finally:
    for name, value in saved_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    redaction._secret_values = saved_cache

print("\nsafe_label: the only form in which a configuration value is recorded")


def hidden(value):
    return isinstance(value, dict) and set(value) == {"sha256", "chars"}


checker.check("valid values are kept as they are",
              lc.safe_label("provider", "nim") == "nim"
              and lc.safe_label("model", "nvidia/nemotron-3.5-super-vl-120b-a12b") == "nvidia/nemotron-3.5-super-vl-120b-a12b"
              and lc.safe_label("endpoint_host", "127.0.0.1:8123") == "127.0.0.1:8123")
checker.check("None stays None", lc.safe_label("model", None) is None)
for kind, bad in (("model", "free text with spaces"), ("model", "https://user:SECRETPW@evil.example/m"),
                  ("endpoint_host", "https://user:SECRETPW@evil.example/x"), ("provider", "Not A Provider"),
                  ("model", "a" * 200), ("endpoint_host", ""), ("model", f"model {FAKE_DI}")):
    out = lc.safe_label(kind, bad)
    checker.check(f"{kind} {bad[:24]!r}: recorded as hash and size only", hidden(out) and out["chars"] == len(bad)
                  and "SECRETPW" not in json.dumps(out) and FAKE_DI not in json.dumps(out), str(out))
once = lc.safe_label("model", "free text")
checker.check("applying it twice gives the same record (no hash of a hash)", lc.safe_label("model", once) == once)
checker.check("a look-alike dict that is not a valid hash record is itself hidden, not passed through",
              hidden(lc.safe_label("model", {"sha256": "zz", "chars": 1})) and lc.safe_label("model", {"sha256": "zz", "chars": 1})["sha256"] != "zz")
checker.check("label_text shows a value or only the size of a hidden one",
              lc.label_text("abc") == "abc" and lc.label_text(once) == "<hidden: 9 characters>" and lc.label_text(None) == "<none>")
checker.check("endpoint_host_of: host and port only, no credentials or path",
              lc.endpoint_host_of("https://user:SECRETPW@nim.example:8443/v1/path?x=1") == "nim.example:8443"
              and lc.endpoint_host_of("not a url") == "" and lc.endpoint_host_of(None) == "")

print("\nThe public settings go through it")
for label, model in (("free text", f"free text {FAKE_DI}"), ("a URL with credentials", f"https://user:SECRETPW@evil.example/{FAKE_DI}")):
    env_h = {**NIM_ENV, "LLM_MODEL": model}
    config = lc.resolve(env=env_h, environ={})
    records = [config.public(), lc.public_settings(env=env_h, environ={})]
    shown = json.dumps(records) + repr(config) + str(config)
    checker.check(f"LLM_MODEL = {label}: the public settings and the repr hide it and the keys",
                  all(hidden(r["model"]) for r in records) and FAKE_DI not in shown and FAKE_NIM not in shown and "SECRETPW" not in shown
                  and "evil.example" not in shown and "free text" not in shown, shown[:200])
    checker.check(f"...and provider and host stay readable", records[1]["provider"] == "nim" and records[1]["endpoint_host"] == "integrate.api.nvidia.com")
nim_url = lc.resolve(env={**NIM_ENV, "NVIDIA_BASE_URL": "https://user:SECRETPW@nim.example:8443/v1/private/path"}, environ={})
checker.check("NIM URL with credentials (not validated, as before): the repr and the public settings show the host only",
              "SECRETPW" not in repr(nim_url) + json.dumps(nim_url.public()) and "/private/path" not in repr(nim_url)
              and "user:" not in repr(nim_url) and nim_url.public()["endpoint_host"] == "nim.example:8443")
checker.check("the repr shows the provider and the host, not the address",
              "/v1" not in repr(defaults) and "https://" not in repr(defaults) and "integrate.api.nvidia.com" in repr(defaults)
              and "nim" in repr(defaults) and "<hidden>" in repr(defaults))
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": FAKE_DI}))
checker.check("an invalid LLM_PROVIDER that is really a key is not repeated in the error", ok and FAKE_DI not in message and "characters" in message, message)
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": "openai"}))
checker.check("an invalid LLM_PROVIDER that looks like a name is shown (it helps)", ok and "'openai'" in message, message)

print("\nA key used as a model name or as LLM_PROVIDER, once exported (the historical DeepInfra key)")
LOWER_KEY = "fake-deepinfra-key-lc-987654"
saved_env2 = {k: os.environ.get(k) for k in ("DEEPINFRA_API_KEY",)}
saved_cache2 = redaction._secret_values
try:
    os.environ["DEEPINFRA_API_KEY"] = LOWER_KEY
    redaction._secret_values = None
    env_k = {**NIM_ENV, "LLM_MODEL": LOWER_KEY}
    checker.check("a model name that is exactly the exported key (it has the shape of a model name) is hidden by the redaction",
                  all(hidden(r["model"]) and LOWER_KEY not in json.dumps(r) for r in (lc.public_settings(env=env_k, environ={}),
                                                                                      lc.resolve(env=env_k, environ={}).public())))
    ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": LOWER_KEY}))
    checker.check("an LLM_PROVIDER that is exactly the exported key (it has the shape of a provider name) is not repeated",
                  ok and LOWER_KEY not in message, message)
finally:
    if saved_env2["DEEPINFRA_API_KEY"] is None:
        os.environ.pop("DEEPINFRA_API_KEY", None)
    else:
        os.environ["DEEPINFRA_API_KEY"] = saved_env2["DEEPINFRA_API_KEY"]
    redaction._secret_values = saved_cache2

print("\nThe redaction rules version")
checker.check('REDACTION_VERSION is "2" (DeepInfra key and exported keys); older traces keep "1"', ct.REDACTION_VERSION == "2")

checker.finish()
