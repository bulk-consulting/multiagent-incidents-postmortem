"""Unit tests of e7_isolation: origin checks (regular and namespace packages, every descendant, before and after a run), tree
fingerprint, git failures, and the write guard, with temporary folders only.

Run:  <venv python> -I -B e7lab/tests/test_isolation_unit.py
"""
import os
import sys
import tempfile
import types
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import e7_isolation as iso  # noqa: E402
from e7_check import Checker  # noqa: E402

checker = Checker()
tmp = Path(tempfile.mkdtemp(prefix="e7lab_iso_"))
target, judge = tmp / "target", tmp / "judge"
lab = judge / "e7lab"
for d in (target / "agents", judge / "agents", lab):
    d.mkdir(parents=True)


def module(name, file=None, path=None):
    m = types.ModuleType(name)
    if file:
        m.__file__ = str(file)
    if path is not None:
        m.__path__ = [str(p) for p in path]
    return m


saved_modules, saved_path = dict(sys.modules), list(sys.path)


def reset():
    for name in list(sys.modules):
        if name not in saved_modules:
            del sys.modules[name]
    sys.path[:] = saved_path


print("1. Where the modules come from")
sys.modules["agents"] = module("agents", path=[target / "agents"])  # a namespace package: no __file__
sys.modules["agents.x"] = module("agents.x", file=target / "agents" / "x.py")
checker.check("a namespace package whose only entry is in the target: no violation", iso.verify_origins(target, judge, lab) == [])
sys.modules["agents"] = module("agents", path=[target / "agents", judge / "agents"])
found = iso.verify_origins(target, judge, lab)
checker.check("negative control: the same namespace package ALSO merging the other branch's folder is a violation",
              any("agents.__path__" in v and str(judge / "agents") in v for v in found), str(found))
reset()
sys.modules["rag"] = module("rag", path=[target / "rag"])
sys.modules["rag.busca"] = module("rag.busca", file=judge / "rag" / "busca.py")
found = iso.verify_origins(target, judge, lab)
checker.check("negative control: a project module loaded from the other branch is a violation", any("rag.busca" in v for v in found), str(found))
reset()
sys.modules["e7_observe"] = module("e7_observe", file=lab / "e7_observe.py")
sys.modules["old_helper"] = module("old_helper", file=judge / "scripts" / "old_helper.py")
found = iso.verify_origins(target, judge, lab)
checker.check("the lab's own folder is allowed; any other module of its branch is not",
              len(found) == 1 and "old_helper" in found[0], str(found))
reset()
sys.path.insert(0, str(judge))
sys.path.insert(0, "")
found = iso.verify_origins(target, judge, lab)
checker.check("sys.path with the other branch's root, or '', is a violation", len(found) == 2, str(found))
reset()
sys.path.append(str(lab))
checker.check("sys.path with the lab folder only is fine", iso.verify_origins(target, judge, lab) == [])
reset()

print("\n2. The fingerprint of a tree")
(target / "f.txt").write_text("a")
(target / ".git").mkdir()
(target / ".git" / "HEAD").write_text("x")
base = iso.tree_fingerprint(target)
checker.check("identical twice; the .git folder is not part of it", base == iso.tree_fingerprint(target)
              and base["files"] == 1)
(target / "new.pyc").write_text("")
checker.check("a created file changes it", iso.tree_fingerprint(target) != base)
os.remove(target / "new.pyc")
checker.check("removing it restores it", iso.tree_fingerprint(target) == base)
(target / "f.txt").write_text("bb")
checker.check("a resized file changes it", iso.tree_fingerprint(target) != base)
base = iso.tree_fingerprint(target)
os.utime(target / "f.txt", ns=(1, 1))
checker.check("a touched file (same size) changes it", iso.tree_fingerprint(target) != base)

print("\n3. Namespace packages that descend from agents, rag and api")
reset()
sys.modules["agents"] = module("agents", path=[target / "agents"])
sys.modules["agents.sub"] = module("agents.sub", path=[target / "agents" / "sub"])  # a namespace subpackage
checker.check("a namespace subpackage inside the target is fine", iso.verify_origins(target, judge, lab) == [])
sys.modules["agents.sub"] = module("agents.sub", path=[target / "agents" / "sub", judge / "agents" / "sub"])
found = iso.verify_origins(target, judge, lab)
checker.check("negative control: a namespace SUBpackage merging the other branch's folder is a violation",
              any("agents.sub.__path__" in v for v in found), str(found))
reset()
sys.modules["api"] = module("api", path=[target / "api"])
sys.modules["api.routes"] = module("api.routes", path=[judge / "api" / "routes"])
checker.check("negative control: the same for a descendant of api", any("api.routes.__path__" in v for v in iso.verify_origins(target, judge, lab)))
reset()
for d in ("agents", "rag", "api"):
    (target / d).mkdir(exist_ok=True)
sys.path.insert(0, str(target))
checker.check("before the run: nothing imported yet and no other folder of sys.path holds agents/rag/api",
              iso.verify_before(target, judge, lab) == [])
sys.path.append(str(judge))
(judge / "rag").mkdir(exist_ok=True)
found = iso.verify_before(target, judge, lab)
checker.check("negative control: another sys.path entry holding a rag/ folder is refused before anything runs",
              any("holds a 'rag' folder" in v for v in found) and any("agents" in v for v in found), str(found))
reset()
sys.modules["rag"] = module("rag", path=[target / "rag"])
checker.check("negative control: a project root already imported before the run is refused",
              any("rag was already imported" in v for v in iso.verify_before(target, judge, lab)))
reset()

print("\n4. Git verification failures are errors, never a clean tree")
import subprocess  # noqa: E402
subprocess.run(["git", "init", "-q", str(tmp / "repo")], check=True)
state = iso.git_state(tmp / "repo")
checker.check("an empty repository (no commit): HEAD fails and is reported as an error", state["errors"] and state["head"] == "", str(state))
checker.check("a folder that is not a repository: errors, not an empty status", iso.git_state(tmp / "judge")["errors"] != []
              and iso.git_state(tmp / "judge")["status"] == [])
checker.check("a missing folder: errors", iso.git_state(tmp / "nowhere")["errors"] != [])
fake_bin = tmp / "bin"
fake_bin.mkdir()
(fake_bin / "git").write_text("#!/bin/sh\nsleep 5\n")
(fake_bin / "git").chmod(0o755)
old_path = os.environ["PATH"]
os.environ["PATH"] = f"{fake_bin}:{old_path}"
try:
    timed = iso.git_state(tmp / "repo", timeout=1)
finally:
    os.environ["PATH"] = old_path
checker.check("a git command that times out is an error naming the timeout", any("timed out" in e for e in timed["errors"]), str(timed))

print("\n5. The write guard")
out = tmp / "out"
out.mkdir()
forbidden = [target]
write = lambda name, data=None, root=out: iso.safe_write_json(root, name, data if data is not None else {"a": 1}, forbidden)  # noqa: E731


def refused(fn):
    try:
        fn()
    except iso.WriteRefused as error:
        return str(error)
    return None


path = write("ok.json")
checker.check("a new file inside the output folder is written, owner-only", Path(path).read_text().count('"a"') == 1
              and oct(os.stat(path).st_mode & 0o777) == "0o600")
checker.check("the same destination again is refused (no overwrite) and the file is unchanged",
              refused(lambda: write("ok.json", {"a": 2})) and '"a": 1' in Path(path).read_text())
checker.check("an output folder inside the evaluated tree is refused", refused(lambda: write("x.json", root=target)))
checker.check("an output folder that does not exist is refused", refused(lambda: write("x.json", root=tmp / "nope")))
checker.check("an absolute name and a name leaving the folder are refused", refused(lambda: write(str(tmp / "abs.json")))
              and refused(lambda: write("../escape.json")) and not (tmp / "escape.json").exists())
os.symlink(target, out / "link_dir")
checker.check("a symlinked folder pointing into the evaluated tree is refused (nothing written there)",
              refused(lambda: write("link_dir/leak.json")) and not (target / "leak.json").exists())
os.symlink(tmp / "outside.json", out / "dangling.json")
checker.check("a dangling symlink as destination is refused (it would create the file elsewhere)",
              refused(lambda: write("dangling.json")) and not (tmp / "outside.json").exists())
(tmp / "victim.txt").write_text("keep")
os.symlink(tmp / "victim.txt", out / "to_victim.json")
checker.check("a symlink to an existing file is refused and the file is untouched",
              refused(lambda: write("to_victim.json")) and (tmp / "victim.txt").read_text() == "keep")
os.symlink(tmp, tmp / "out_link")
checker.check("an output folder that is itself a symlink is refused", refused(lambda: write("x.json", root=tmp / "out_link")))
masked = iso.safe_write_json(out, "masked.json", {"k": "secret-value"}, forbidden, mask=lambda d: {"k": "[masked]"})
checker.check("the mask is applied before anything is persisted", "secret-value" not in Path(masked).read_text()
              and "[masked]" in Path(masked).read_text())
checker.check("the evaluated tree received nothing", sorted(p.name for p in target.iterdir()) == sorted(["agents", "rag", "api", "f.txt", ".git"]))

print("\n6. The temporary folder may not overlap the evaluated worktree (B1 of the E1+E2 audit)")
import json  # noqa: E402
import e7_launch  # noqa: E402
import e7_offline  # noqa: E402

wt = tmp / "fictitious_worktree"
(wt / "agents").mkdir(parents=True)
for d in (tmp / "fictitious_worktree_2", tmp / "separate_tmp"):
    d.mkdir()
(wt / "inner").mkdir()
os.symlink(wt, tmp / "alias_of_worktree")
os.symlink(tmp, tmp / "alias_of_parent")
overlaps = {"the same folder": wt, "a symlink to the worktree": tmp / "alias_of_worktree", "a folder inside it": wt / "inner",
            "a folder that does not exist yet, inside it": wt / "inner" / "later", "its parent": tmp,
            "a symlink to its parent": tmp / "alias_of_parent", "the filesystem root": Path(os.sep)}
for name, folder in overlaps.items():
    checker.check(f"overlap refused: temporary folder = {name}", iso.tmp_overlap(wt, folder) is not None, str(iso.tmp_overlap(wt, folder)))
checker.check("the worktree reached through a symlink, with the real folder as temporary folder, is refused too",
              iso.tmp_overlap(tmp / "alias_of_worktree", wt) is not None)
checker.check("a separate folder, and a sibling that only shares the name prefix, are accepted",
              iso.tmp_overlap(wt, tmp / "separate_tmp") is None and iso.tmp_overlap(wt, tmp / "fictitious_worktree_2") is None)
refused_started = []
for name, folder in overlaps.items():
    try:
        e7_launch.launch(wt, ("--no-observe", "suite", "x"), folder, python="/nonexistent/python")
        refused_started.append(name)  # it would have returned (start_error) instead of refusing
    except iso.TmpOverlap:
        pass
checker.check("e7_launch.launch refuses every overlap BEFORE starting anything (no result, not even a start error)", not refused_started,
              str(refused_started))
checker.check("... and an accepted temporary folder reaches the start (the missing interpreter is then a start error, not a refusal)",
              e7_launch.launch(wt, ("--no-observe", "suite", "x"), tmp / "separate_tmp", python="/nonexistent/python")["start_error"]
              == "FileNotFoundError")
failures = []
for name, folder in overlaps.items():
    try:
        e7_offline.Isolation(wt, allowed_tmp=folder)
        failures.append(name)
    except iso.TmpOverlap:
        pass
checker.check("Isolation refuses the same overlaps at construction (defense in depth, also without the launcher)", not failures, str(failures))
e7_offline.Isolation(wt, allowed_tmp=tmp / "separate_tmp")
checker.check("... and accepts a separate temporary folder", True)


def env_scenario(name):
    run = subprocess.run([sys.executable, "-I", "-B", str(LAB / "tests" / "scripts" / "env_precedence.py"), str(LAB), name],
                         capture_output=True, text=True, timeout=60)
    return json.loads(run.stdout.strip().splitlines()[-1]) if run.returncode == 0 and run.stdout.strip() else {"error": run.stderr[-300:]}


bypass = env_scenario("overlap")
checker.check("precedence, dotenv layer: even if the temporary folder WAS the worktree, its `.env` is answered with the synthetic "
              "configuration, never read", bypass.get("worktree_is_real_env") is True
              and bypass.get("worktree_values") == {"SYNTHETIC": "yes"} and bypass.get("worktree_load_redirected") is True, str(bypass))
checker.check("precedence, audit hook: ... and opening it (and a `.env.local` next to it) is refused and recorded",
              bypass.get("worktree_open_allowed") is False and bypass.get("worktree_variant_open_allowed") is False
              and bypass.get("attempts") == 2, str(bypass))
isolated = env_scenario("isolated")
checker.check("a synthetic `.env` in a properly isolated temporary folder is still read normally (not real, not redirected, open allowed)",
              isolated.get("harness_is_real_env") is False and isolated.get("harness_values") == {"FICTITIOUS_HARNESS_KEY": "harness-value"}
              and isolated.get("harness_open_allowed") is True, str(isolated))
checker.check("... while the worktree's `.env` stays protected in the same process: redirected and refused",
              isolated.get("worktree_is_real_env") is True and isolated.get("worktree_values") == {"SYNTHETIC": "yes"}
              and isolated.get("worktree_open_allowed") is False and isolated.get("attempts") == 2, str(isolated))
SYN = {"SYNTHETIC": "yes"}
checker.check("[B1 counterexample] a worktree `.env` that is a symlink to `settings.conf` (a name that is not an env name): the name ASKED for "
              "counts, so both layers refuse it, also through a chain whose only env-named link is the middle one (isolated folder AND "
              "the overlap bypass)",
              all(d.get("alias_is_real_env") is True and d.get("chain_is_real_env") is True and d.get("alias_values") == SYN
                  and d.get("chain_values") == SYN and d.get("alias_open_allowed") is False and d.get("chain_open_allowed") is False
                  for d in (bypass, isolated)), str((bypass, isolated)))
checker.check("an `.env.*` of the authorized folder pointing INTO the worktree is refused; one pointing at an authorized file is read normally",
              isolated.get("tmp_to_worktree_values") == SYN and isolated.get("tmp_to_worktree_open_allowed") is False
              and isolated.get("tmp_to_tmp_values") == {"FICTITIOUS_OK": "ok-value"} and isolated.get("tmp_to_tmp_open_allowed") is True, str(isolated))
checker.check("every refusal was recorded (no attempt lost, no allowed open recorded)", bypass.get("attempts_final") == 4
              and isolated.get("attempts_final") == 5, str((bypass.get("attempts_final"), isolated.get("attempts_final"))))
checker.check("none of this created, changed or removed anything inside the fictitious worktree", sorted(p.name for p in wt.iterdir()) == ["agents", "inner"])
checker.finish()
