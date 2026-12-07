"""Runs INSIDE the evaluated process (e7_run.py script mode): what the write guard does with the destinations of the lab.

    mask      writes a record holding key-shaped strings, in values AND in keys: the file must not hold them
    twice     writes the same name twice: the second write is refused (e7_run exits 5) and the first file is unchanged
    escape    writes to a name that leaves --out-root: refused (exit 5)
"""
import sys

import e7_run

mode = sys.argv[1]
if mode == "mask":
    e7_run.write_output("probe.json", {"text": "key nvapi-ABCDEFGH12345678 header Bearer abcdefghij123456 api_key=SUPERSECRETVALUE",
                                       "nested": [{"password": "x", "note": "sk-abcdefghijklmnopqrstuv"}],
                                       "keys": {"nvapi-KEYINAKEY12345678": 1, "nvapi-OTHERKEYINKEY987": 2}})
elif mode == "twice":
    e7_run.write_output("twice.json", {"a": 1})
    e7_run.write_output("twice.json", {"a": 2})
elif mode == "escape":
    e7_run.write_output("../escape.json", {"a": 1})
print("WRITE_PROBE_DONE", mode)
