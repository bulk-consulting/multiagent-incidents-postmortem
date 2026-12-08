"""Isolation checks of the E7 lab: which code a process really imported, and whether the evaluated tree stayed intact.

Standard library only (it runs before and after the evaluated system is imported).

    verify_origins   every module of the project roots (agents, rag, api) and every other module that comes from the lab's own
                     branch must come from the evaluated tree. Namespace packages have no __file__: all the entries of their
                     __path__ are checked, which is how an old copy of the same package in another worktree would show up.
    tree_fingerprint size and mtime of every file of a tree (no content read): any created, removed or touched file changes it.
    git_state        HEAD and `git status` of a tree, without taking the index lock. A failing git command is an ERROR in the
                     result (never an empty answer that would look like a clean tree).
    verify_before    the same origin rules, checked BEFORE any case runs and without importing anything of the project.
    safe_write_json  the only way the lab persists a result: inside one output folder, never in the evaluated tree, never over
                     an existing file, never through a symlink, always masked.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

PROJECT_ROOTS = ("agents", "rag", "api")
OUTPUT = {"root": None, "forbidden": [], "redact": None, "run_id": None}  # set by e7_run: where results may be written, what is protected, which run this is
RUN_ID = re.compile(r"run-[0-9a-f]{16}")


def new_run_id() -> str:
    """The identity of one launch of e7_run.py: written into the runner's results AND into the observations of that same run."""
    return "run-" + secrets.token_hex(8)


def _under(path, base) -> bool:
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path == base or path.startswith(base + os.sep)


class TmpOverlap(ValueError):
    """The temporary folder of a run overlaps the evaluated worktree: the run must not start."""


def tmp_overlap(target_root, tmp_dir) -> str | None:
    """Why the temporary folder may not be used with this worktree, or None. The two are compared by their resolved paths (symlinks
    followed), by ancestry in both directions (equal, tmp inside the worktree, the worktree inside tmp) and by identity of the
    directories themselves (a bind mount or another alias of the same folder). Nothing is created or read."""
    target, tmp = os.path.realpath(target_root), os.path.realpath(tmp_dir)
    if target == tmp:
        return "the temporary folder IS the evaluated worktree"
    if tmp.startswith(target + os.sep):
        return "the temporary folder is inside the evaluated worktree"
    if target.startswith(tmp + os.sep):
        return "the evaluated worktree is inside the temporary folder"

    def same(a, b):
        try:
            return os.path.samefile(a, b)
        except OSError:  # one of them does not exist (yet): nothing to alias
            return False

    for ancestor in (Path(target), *Path(target).parents):
        if same(ancestor, tmp):
            return "the temporary folder is the evaluated worktree or one of its parents (another path to the same folder)"
    for ancestor in (Path(tmp), *Path(tmp).parents):
        if same(ancestor, target):
            return "the temporary folder is inside the evaluated worktree (another path to the same folder)"
    return None


def verify_origins(target_root, judge_root, lab_dir) -> list[str]:
    """The violations (empty list: all good). target_root: the evaluated worktree; judge_root: the lab's own worktree (its old
    agents/rag/api must never be imported); lab_dir: the only folder of judge_root that may be imported."""
    violations = []
    for name in PROJECT_ROOTS:
        module = sys.modules.get(name)
        if module is None:
            continue
        for entry in list(getattr(module, "__path__", []) or []):
            if not _under(entry, target_root):
                violations.append(f"{name}.__path__ has an entry outside the target: {entry}")
        file = getattr(module, "__file__", None)
        if file and not _under(file, target_root):
            violations.append(f"{name}.__file__ is outside the target: {file}")
    for name, module in list(sys.modules.items()):
        top = name.split(".")[0]
        if top in PROJECT_ROOTS and name != top:  # every descendant, namespace packages (no __file__) included
            for entry in list(getattr(module, "__path__", []) or []):
                if not _under(entry, target_root):
                    violations.append(f"{name}.__path__ has an entry outside the target: {entry}")
        file = getattr(module, "__file__", None)
        if not file:
            continue
        if top in PROJECT_ROOTS and not _under(file, target_root):
            violations.append(f"module {name} comes from outside the target: {file}")
        elif _under(file, judge_root) and not _under(file, lab_dir):
            violations.append(f"module {name} comes from the lab's branch, outside e7lab: {file}")
    for entry in sys.path:
        if entry == "":
            violations.append("sys.path has '' (the current directory)")
        elif _under(entry, judge_root) and os.path.realpath(entry) != os.path.realpath(lab_dir):
            violations.append(f"sys.path has an entry in the lab's branch: {entry}")
    return violations


def verify_before(target_root, judge_root, lab_dir) -> list[str]:
    """The origin rules BEFORE the project is imported (nothing of it is executed): no project root is loaded yet, and no folder of
    sys.path except the target may hold an `agents`, `rag` or `api` (it would merge into, or shadow, the target's package at any
    level: a namespace package takes every portion of the same name found on the path)."""
    violations = verify_origins(target_root, judge_root, lab_dir)
    for name in PROJECT_ROOTS:
        if name in sys.modules:
            violations.append(f"{name} was already imported before the run")
    for entry in sys.path:
        if not entry or _under(entry, target_root):
            continue
        for name in PROJECT_ROOTS:
            if os.path.isdir(os.path.join(entry, name)):
                violations.append(f"sys.path entry {entry} holds a '{name}' folder that could merge with or shadow the target's")
    return violations


def tree_fingerprint(root, skip_dirs=(".git", "node_modules")) -> dict:
    """{"files": n, "sha256": ...} over the sorted (relative path, size, mtime_ns) of every file (symlinks not followed).
    The file CONTENT is not read: this detects any file created, removed, resized or touched."""
    entries = []
    root = str(root)
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for name in sorted(files):
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            entries.append(f"{os.path.relpath(path, root)}\0{info.st_size}\0{info.st_mtime_ns}")
    return {"files": len(entries), "sha256": hashlib.sha256("\n".join(entries).encode()).hexdigest()}


def _git(root, *args, timeout=60):
    """(output, error): error is None when git succeeded."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}  # `git status` must not rewrite the index of the evaluated tree
    try:
        out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", f"git {args[0]} timed out after {timeout}s"
    except OSError as error:
        return "", f"git {args[0]} could not run: {type(error).__name__}"
    if out.returncode != 0:
        return "", f"git {args[0]} failed with exit code {out.returncode}"
    return out.stdout, None


def git_state(root, timeout=60) -> dict:
    """{"head": sha, "status": [porcelain lines, untracked files included], "errors": [...]}. A git failure is an error entry
    (and never an empty status): two states with errors are never equal to a verified one."""
    head, e1 = _git(root, "rev-parse", "HEAD", timeout=timeout)
    status, e2 = _git(root, "status", "--porcelain=v1", "--untracked-files=all", timeout=timeout)
    return {"head": head.strip(), "status": [line for line in status.splitlines() if line],
            "errors": [e for e in (e1, e2) if e]}


class WriteRefused(Exception):
    """A destination the lab refuses to write to."""


def _limit(folder, which: str, default: int) -> int:
    try:
        return os.pathconf(folder, which)
    except (OSError, ValueError, AttributeError):
        return default


def destination(out_root, name, forbidden_roots) -> str:
    """The real path safe_write_json would create for `name`, or WriteRefused: out_root missing, a symlink or inside a forbidden root (the
    evaluated tree); a name that is absolute or leaves out_root; a destination whose real path (symlinks resolved) is outside out_root or inside
    a forbidden root; any existing destination (file, folder, symlink, dangling or not): no overwrite, no collision. Creates nothing: a caller
    that must know BEFORE it spends anything (the Judge's pilot) asks here, with the very rules the write itself applies."""
    root = Path(out_root)
    if root.is_symlink() or not root.is_dir():
        raise WriteRefused(f"output folder is missing or a symlink: {root}")
    real_root = os.path.realpath(root)
    forbidden = [os.path.realpath(f) for f in forbidden_roots]
    if any(_under(real_root, f) for f in forbidden):
        raise WriteRefused("output folder is inside a protected tree")
    if os.path.isabs(str(name)) or not str(name) or ".." in Path(name).parts:
        raise WriteRefused(f"destination name must be relative and stay inside the output folder: {name}")
    try:  # what the file system will be asked to create must be representable, and fit its limits (the FINAL name: suffixes included)
        parts = [os.fsencode(part) for part in Path(name).parts]
        if any(b"\0" in part for part in parts):
            raise ValueError
        name_max, path_max = _limit(real_root, "PC_NAME_MAX", 255), _limit(real_root, "PC_PATH_MAX", 4096)
    except (UnicodeError, ValueError):
        raise WriteRefused("destination name has characters the file system cannot hold") from None
    if any(len(part) > name_max for part in parts):
        raise WriteRefused(f"destination name too long for the file system (a component of more than {name_max} bytes): {str(name)[:40]}...")
    if len(os.fsencode(real_root)) + 1 + len(os.fsencode(str(name))) + 1 > path_max:  # + the terminating NUL, which PC_PATH_MAX counts
        raise WriteRefused(f"destination path too long for the file system (the limit is {path_max} bytes, terminating NUL included)")
    destination_path = os.path.join(real_root, str(name))
    parent = os.path.realpath(os.path.dirname(destination_path))
    real = os.path.join(parent, os.path.basename(destination_path))
    if not _under(real, real_root) or any(_under(real, f) for f in forbidden):
        raise WriteRefused(f"destination resolves outside the output folder or into a protected tree: {name}")
    if not os.path.isdir(parent):
        raise WriteRefused(f"the destination's folder does not exist: {name}")
    if os.path.lexists(real):
        raise WriteRefused(f"destination already exists (no overwrite): {name}")
    return real


def safe_write_json(out_root, name, data, forbidden_roots, mask=None) -> str:
    """Writes `data` (masked structurally first, then dumped) to out_root/name and returns the real path. Refused (WriteRefused, nothing
    written) whatever `destination` refuses. The file is created atomically (O_EXCL, O_NOFOLLOW), readable by the owner only."""
    import json
    real = destination(out_root, name, forbidden_roots)
    text = json.dumps(mask(data) if mask else data, ensure_ascii=False, indent=1)
    try:
        fd = os.open(real, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise WriteRefused(f"destination could not be created exclusively: {type(error).__name__}") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return real
