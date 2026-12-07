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
checker.finish()
