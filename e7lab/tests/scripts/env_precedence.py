"""Fresh process (an audit hook cannot be removed): the worktree's `.env` against the offline isolation, FICTITIOUS paths and content
only (no real `.env`, no credential). argv: <lab dir> <scenario>

    overlap   the temporary folder IS the worktree (the constructor refuses it; the check is bypassed here on purpose, to prove the
              precedence of the worktree's `.env` over the temporary folder in BOTH layers, as defense in depth)
    isolated  a properly separate temporary folder holding a synthetic `.env`: that one is read normally, the worktree's never
Every scenario also tries ALIASES (symlinks whose own name is `.env` but whose target is named otherwise, and a chain through one),
the Codex counterexample of the second review: the name that was REQUESTED counts, not only the resolved one. Prints one JSON line.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, sys.argv[1])
import dotenv  # noqa: E402

import e7_offline  # noqa: E402

scenario = sys.argv[2]
base = tempfile.mkdtemp(prefix="e7lab_env_")
worktree, other = os.path.join(base, "fictitious_worktree"), os.path.join(base, "fictitious_tmp")
os.makedirs(worktree)
os.makedirs(other)
TARGET_ENV, TMP_ENV = os.path.join(worktree, ".env"), os.path.join(other, ".env")
for path, text in ((TARGET_ENV, "FICTITIOUS_WORKTREE_KEY=worktree-value\n"), (TMP_ENV, "FICTITIOUS_HARNESS_KEY=harness-value\n"),
                   (TARGET_ENV + ".local", "FICTITIOUS_VARIANT=variant-value\n")):
    with open(path, "w") as handle:
        handle.write(text)
SETTINGS = os.path.join(worktree, "settings.conf")  # a synthetic file whose own name is not an env name
os.makedirs(os.path.join(worktree, "sub"))
with open(SETTINGS, "w") as handle:
    handle.write("FICTITIOUS_SETTINGS=settings-value\n")
ALIAS = os.path.join(worktree, "sub", ".env")  # .env -> settings.conf (both in the worktree)
CHAIN = os.path.join(worktree, "sub", "cfg")  # cfg -> .env -> settings.conf: only the middle link has an env name
os.symlink(SETTINGS, ALIAS)
os.symlink(ALIAS, CHAIN)
if scenario == "overlap":
    isolation = e7_offline.Isolation.__new__(e7_offline.Isolation)  # bypasses the constructor's refusal
    isolation.target = isolation.tmp = os.path.realpath(worktree)
else:
    isolation = e7_offline.Isolation(worktree, allowed_tmp=other)
synthetic = {"SYNTHETIC": "yes"}
isolation.patch_dotenv(synthetic)
isolation.install_audit()


def opened(path):
    try:
        open(path).close()
        return True
    except PermissionError:
        return False


out = {"worktree_is_real_env": isolation.is_real_env(TARGET_ENV),
       "worktree_values": dict(dotenv.dotenv_values(TARGET_ENV)),
       "worktree_load_redirected": dotenv.load_dotenv(TARGET_ENV) is False,
       "worktree_open_allowed": opened(TARGET_ENV),
       "worktree_variant_open_allowed": opened(os.path.join(worktree, ".env.local")),
       "attempts": len(e7_offline.ENV_OPEN_ATTEMPTS), "redirected": len(e7_offline.REDIRECTED)}
out.update(alias_values=dict(dotenv.dotenv_values(ALIAS)), alias_open_allowed=opened(ALIAS), alias_is_real_env=isolation.is_real_env(ALIAS),
           chain_values=dict(dotenv.dotenv_values(CHAIN)), chain_open_allowed=opened(CHAIN), chain_is_real_env=isolation.is_real_env(CHAIN))
if scenario == "isolated":
    ok_conf = os.path.join(other, "harness.conf")
    with open(ok_conf, "w") as handle:
        handle.write("FICTITIOUS_OK=ok-value\n")
    TMP_TO_WORKTREE, TMP_TO_TMP = os.path.join(other, ".env.alias"), os.path.join(other, ".env.ok")
    os.symlink(SETTINGS, TMP_TO_WORKTREE)  # an authorized folder's `.env.*` pointing INTO the worktree
    os.symlink(ok_conf, TMP_TO_TMP)  # an authorized folder's `.env.*` pointing at an authorized file
    out.update(tmp_to_worktree_values=dict(dotenv.dotenv_values(TMP_TO_WORKTREE)), tmp_to_worktree_open_allowed=opened(TMP_TO_WORKTREE),
               tmp_to_tmp_values=dict(dotenv.dotenv_values(TMP_TO_TMP)), tmp_to_tmp_open_allowed=opened(TMP_TO_TMP))
    out.update(harness_is_real_env=isolation.is_real_env(TMP_ENV), harness_values=dict(dotenv.dotenv_values(TMP_ENV)),
               harness_open_allowed=opened(TMP_ENV))
out.update(attempts_final=len(e7_offline.ENV_OPEN_ATTEMPTS), redirected_final=len(e7_offline.REDIRECTED))
print(json.dumps(out))
