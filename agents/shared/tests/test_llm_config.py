"""Test: agents/shared/llm_config.py, the provider configuration of the LLM clients (NIM by default, DeepInfra only when
chosen) and the protection of the keys. Offline: no network (the guard blocks everything outside this machine), no real key,
no model call. All values are made up and passed as arguments, so the repository's .env is not read for them.

Covers: NIM unchanged (the .env only, KeyError without a key, the process environment ignored), explicit DeepInfra with
the process environment over the .env, no fallback, the address checks, the key never shown, the endpoint workaround only
for DeepInfra (and failing loudly if the library changes), and DEEPINFRA_API_KEY (also exported) in the redaction.

Run from the repository root:
    multiagent_env/bin/python -m agents.shared.offline_guard agents.shared.tests.test_llm_config
"""
import json
import os
from types import SimpleNamespace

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
checker.check("manifests add nothing for NIM (the historical settings and hashes stay as they were)",
              lc.manifest_fields(env=NIM_ENV, environ={}) == {})
for value in ("", "  ", "NIM", " nim "):
    checker.check(f"LLM_PROVIDER={value!r} means nim", lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": value}).provider == "nim")
checker.check("LLM_PROVIDER=nim wins over DeepInfra variables that happen to be set",
              lc.resolve(env={**NIM_ENV, "LLM_PROVIDER": "nim", "DEEPINFRA_API_KEY": FAKE_DI}, environ={}).provider == "nim")

print("\nDeepInfra: only when chosen")
di = lc.resolve(env={}, environ={"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI})
checker.check("defaults: the validated base URL and model, the key from the environment",
              (di.provider, di.base_url, di.model, di.api_key)
              == ("deepinfra", "https://api.deepinfra.com/v1/openai", "nvidia/NVIDIA-Nemotron-3.5-Super-VL", FAKE_DI))
checker.check("endpoint_host is the host only", di.endpoint_host == "api.deepinfra.com")
checker.check("manifests and telemetry: provider, model and host (no key)",
              lc.manifest_fields(env={}, environ={"LLM_PROVIDER": "deepinfra"})
              == {"provider": "deepinfra", "model": "nvidia/NVIDIA-Nemotron-3.5-Super-VL", "endpoint_host": "api.deepinfra.com"})
from_file = lc.resolve(env={"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI}, environ={})
checker.check("the choice (and the key) can also come from the .env", from_file.provider == "deepinfra" and from_file.api_key == FAKE_DI)
mixed = lc.resolve(env={"LLM_PROVIDER": "nim", "DEEPINFRA_API_KEY": "from-file-key", "DEEPINFRA_MODEL": "m-file",
                        "DEEPINFRA_BASE_URL": "https://file.example/v1/openai"},
                   environ={"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_MODEL": "m-proc"})
checker.check("precedence: the process environment over the .env (provider, key, model) over the defaults",
              (mixed.provider, mixed.api_key, mixed.model) == ("deepinfra", FAKE_DI, "m-proc"))
checker.check("...and each variable on its own: the base URL missing in the environment comes from the .env",
              mixed.base_url == "https://file.example/v1/openai")
ok, message = raises(RuntimeError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": "deepinfra", "NVIDIA_API_KEY": FAKE_NIM}))
checker.check("no fallback: DeepInfra without its key is an error, and the NIM key is never used instead",
              ok and "DEEPINFRA_API_KEY" in message and FAKE_NIM not in message, message)
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": "openai"}))
checker.check("an unknown provider is an error, not nim", ok and "no fallback" in message, message)
ok, _ = raises(RuntimeError, lambda: lc.resolve(env={}, environ={"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": ""}))
checker.check("an empty key counts as missing", ok)

print("\nThe key is never shown; the address is checked")
for shown in (repr(di), str(di), json.dumps(di.public()), json.dumps(lc.manifest_fields(env={}, environ={"LLM_PROVIDER": "deepinfra"}))):
    checker.check(f"the key is not in {shown[:40]!r}...", FAKE_DI not in shown)
checker.check("nor is the NIM key in its repr", FAKE_NIM not in repr(nim))
checker.check("a loopback http address is accepted (the offline tests), the final / is dropped, the port is in the host",
              (lambda c: (c.base_url, c.endpoint_host))(lc.resolve(env={}, environ={
                  "LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_BASE_URL": "http://127.0.0.1:8123/v1/openai/"}))
              == ("http://127.0.0.1:8123/v1/openai", "127.0.0.1:8123"))
for bad in ("http://api.deepinfra.com/v1/openai", "https://user:SECRETPW@api.deepinfra.com/v1/openai",
            "https://api.deepinfra.com/v1/openai?token=SECRETPW", "https://api.deepinfra.com/v1/openai#SECRETPW", "ftp://api.deepinfra.com/",
            "https:///v1", "not a url", "https://api.deepinfra.com:port/v1"):
    ok, message = raises(ValueError, lambda: lc.resolve(env={}, environ={"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI,
                                                                         "DEEPINFRA_BASE_URL": bad}))
    checker.check(f"refused: {bad.split('SECRETPW')[0]!r}, and the error repeats neither the value nor the key",
                  ok and "SECRETPW" not in message and FAKE_DI not in message and bad not in message, message)

print("\nThe client: NIM unchanged, the endpoint workaround only for DeepInfra")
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
ok, _ = raises(ValueError, lambda: lc.use_exact_endpoint(built_nim, defaults))
checker.check("the workaround refuses to run for NIM", ok)
raw = ChatNVIDIA(model=di.model, api_key=FAKE_DI, base_url=di.base_url, temperature=TEMP, max_completion_tokens=MAXTOK, timeout=TIMEOUT)
checker.check("CHARACTERIZATION: without the workaround the library would call .../v1/openai/v1/chat/completions",
              raw._client.infer_url == "https://api.deepinfra.com/v1/openai/v1/chat/completions", raw._client.infer_url)
built_di = lc.make_chat_model(di, temperature=TEMP, max_completion_tokens=MAXTOK, timeout=TIMEOUT)
checker.check("DeepInfra: the client calls exactly https://api.deepinfra.com/v1/openai/chat/completions",
              built_di._client.infer_url == "https://api.deepinfra.com/v1/openai/chat/completions", built_di._client.infer_url)
checker.check("DeepInfra: model, temperature and max_tokens are the Research agent's (inference parameters unchanged)",
              (built_di.model, built_di.temperature, built_di.max_tokens) == ("nvidia/NVIDIA-Nemotron-3.5-Super-VL", TEMP, MAXTOK))
checker.check("the key is not in the repr of the client", FAKE_DI not in repr(built_di) and FAKE_NIM not in repr(built_nim))


class WrongUrl:  # a library whose client ignores the configured address
    infer_path = "x"
    infer_url = "https://wrong.example/v1/chat/completions"


ok, message = raises(RuntimeError, lambda: lc.use_exact_endpoint(SimpleNamespace(_client=WrongUrl()), di))
checker.check("if the library stops honouring the workaround, it fails loudly (no call to a wrong URL), without the key",
              ok and FAKE_DI not in message, message)
ok, message = raises(RuntimeError, lambda: lc.use_exact_endpoint(SimpleNamespace(), di))
checker.check("if the library has no such client attribute, it fails loudly", ok, message)

print("\nProtection of secrets: DEEPINFRA_API_KEY, also exported in the environment")
checker.check("DEEPINFRA_API_KEY is in the list of secrets", "DEEPINFRA_API_KEY" in redaction._SECRET_ENV_KEYS)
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
              lc.safe_label("provider", "deepinfra") == "deepinfra"
              and lc.safe_label("model", "nvidia/NVIDIA-Nemotron-3.5-Super-VL") == "nvidia/NVIDIA-Nemotron-3.5-Super-VL"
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

print("\nThe public settings and the manifest fields go through it")
for label, model in (("free text", f"free text {FAKE_DI}"), ("a URL with credentials", f"https://user:SECRETPW@evil.example/{FAKE_DI}")):
    env_h = {"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": FAKE_DI, "DEEPINFRA_MODEL": model}
    config = lc.resolve(env={}, environ=env_h)
    records = [config.public(), lc.public_settings(env={}, environ=env_h), lc.manifest_fields(env={}, environ=env_h)]
    shown = json.dumps(records) + repr(config) + str(config)
    checker.check(f"DEEPINFRA_MODEL = {label}: the public settings, the manifest fields and the repr hide it and the key",
                  all(hidden(r["model"]) for r in records) and FAKE_DI not in shown and "SECRETPW" not in shown and "evil.example" not in shown
                  and "free text" not in shown, shown[:200])
    checker.check(f"...and provider and host stay readable", records[2]["provider"] == "deepinfra" and records[2]["endpoint_host"] == "api.deepinfra.com")
nim_url = lc.resolve(env={**NIM_ENV, "NVIDIA_BASE_URL": "https://user:SECRETPW@nim.example:8443/v1/private/path"}, environ={})
checker.check("NIM URL with credentials (not validated, as before): the repr and the public settings show the host only",
              "SECRETPW" not in repr(nim_url) + json.dumps(nim_url.public()) and "/private/path" not in repr(nim_url)
              and "user:" not in repr(nim_url) and nim_url.public()["endpoint_host"] == "nim.example:8443")
checker.check("the repr shows the provider and the host, not the address",
              "/v1/openai" not in repr(di) and "https://" not in repr(di) and "api.deepinfra.com" in repr(di) and "<hidden>" in repr(di))
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": FAKE_DI}))
checker.check("an invalid LLM_PROVIDER that is really a key is not repeated in the error", ok and FAKE_DI not in message and "characters" in message, message)
ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": "openai"}))
checker.check("an invalid LLM_PROVIDER that looks like a name is shown (it helps)", ok and "'openai'" in message, message)

print("\nA key used as a model name or as LLM_PROVIDER, once exported")
LOWER_KEY = "fake-deepinfra-key-lc-987654"
saved_env2 = {k: os.environ.get(k) for k in ("DEEPINFRA_API_KEY",)}
saved_cache2 = redaction._secret_values
try:
    os.environ["DEEPINFRA_API_KEY"] = LOWER_KEY
    redaction._secret_values = None
    env_k = {"LLM_PROVIDER": "deepinfra", "DEEPINFRA_API_KEY": LOWER_KEY, "DEEPINFRA_MODEL": LOWER_KEY}
    checker.check("a model name that is exactly the exported key (it has the shape of a model name) is hidden by the redaction",
                  all(hidden(r["model"]) and LOWER_KEY not in json.dumps(r) for r in (lc.public_settings(env={}, environ=env_k),
                                                                                      lc.manifest_fields(env={}, environ=env_k))))
    ok, message = raises(ValueError, lambda: lc.resolve(env=NIM_ENV, environ={"LLM_PROVIDER": LOWER_KEY}))
    checker.check("an LLM_PROVIDER that is exactly the exported key (it has the shape of a provider name) is not repeated",
                  ok and LOWER_KEY not in message, message)
finally:
    if saved_env2["DEEPINFRA_API_KEY"] is None:
        os.environ.pop("DEEPINFRA_API_KEY", None)
    else:
        os.environ["DEEPINFRA_API_KEY"] = saved_env2["DEEPINFRA_API_KEY"]
    redaction._secret_values = saved_cache2

print("\nThe redaction rules version, and the mixed-provider guard")
checker.check('REDACTION_VERSION is "2" (DeepInfra key and exported keys); older traces keep "1"', ct.REDACTION_VERSION == "2")
checker.check("the shared HTTP client supports NIM and DeepInfra (stage 2)", lc.HTTP_CLIENT_PROVIDERS == ("nim", "deepinfra"))
checker.check("pure NIM: the whole pipeline is supported (nothing raised)",
              lc.ensure_whole_pipeline_supported(env=NIM_ENV, environ={}) is None)
ok, message = raises(RuntimeError, lambda: lc.ensure_whole_pipeline_supported(env={}, environ={"LLM_PROVIDER": "deepinfra",
                                                                                          "DEEPINFRA_API_KEY": FAKE_DI}))
checker.check("Research on DeepInfra with the Diagnosis client on NIM: blocked, with a clear message that repeats no value",
              ok and "mixed run" in message and "Diagnosis" in message and "--metrics" in message and FAKE_DI not in message
              and "https://" not in message, message)
ok, _ = raises(ValueError, lambda: lc.ensure_whole_pipeline_supported(env={}, environ={"LLM_PROVIDER": "somewhere"}))
checker.check("an unknown provider is still an error (no fallback)", ok)

checker.finish()
