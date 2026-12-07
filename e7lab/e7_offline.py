"""Offline isolation of the lab's process: the real `.env` is never opened, nothing is written into the evaluated tree.

The evaluated system reads its configuration from `<worktree>/.env` when its modules are imported (`dotenv_values(ROOT / ".env")`
in llm_client.py, redaction.py, rag/limite_llm.py; `load_dotenv` in orchestration/run.py). In an offline run that file must stay
closed, whatever it holds. Two layers, both installed BEFORE any project module is imported:

    1. dotenv_values / load_dotenv are replaced: asked for a `.env` that is not under the temporary folder (or for no path at all,
       which makes dotenv search upward for one), they return the synthetic configuration (or load nothing) and note the
       redirection in REDIRECTED. The temporary `.env` the test harness writes with its fake key is still read normally.
    2. an audit hook on `open` refuses (PermissionError) any `.env` outside the temporary folder, and records the attempt in
       ENV_OPEN_ATTEMPTS: it fires before the file system is touched, even for a path that does not exist. It also refuses, and
       records in WRITE_ATTEMPTS, any write, removal or rename inside the evaluated tree.

    3. psycopg.connect and psycopg.Connection.connect (the two entries the project uses: rag/busca.py, api/db/storage.py,
       orchestration/run.py) are replaced by a refusal recorded in DB_ATTEMPTS. libpq opens its sockets in C, out of reach of
       the socket guard: this is what makes a database attempt visible. No connection is ever opened.

A redirection is expected (the system always asks for its `.env`); an open attempt or a write attempt means something got past
layer 1 or tried to change the evaluated tree: the run is not valid (e7_run exits 3).
"""
from __future__ import annotations

import os
import sys
import tempfile

REDIRECTED: list = []         # `.env` reads answered with the synthetic configuration (expected)
ENV_OPEN_ATTEMPTS: list = []  # real `.env` opens refused by the audit hook (a breach of the isolation)
WRITE_ATTEMPTS: list = []     # writes into the evaluated tree refused by the audit hook (a breach)
DB_ATTEMPTS: list = []        # database connections refused (a breach)


class DatabaseBlocked(RuntimeError):
    """An offline run tried to connect to a database. Not an OSError/psycopg error: retry loops do not swallow it."""


def block_database() -> None:
    """Replaces psycopg.connect and psycopg.Connection.connect by a recorded refusal (no DSN is kept: only the entry used)."""
    import psycopg

    def refuse(entry):
        DB_ATTEMPTS.append({"entry": entry})
        raise DatabaseBlocked(f"e7lab: database connection refused in an offline run ({entry})")

    psycopg.connect = lambda *args, **kwargs: refuse("psycopg.connect")
    psycopg.Connection.connect = classmethod(lambda cls, *args, **kwargs: refuse(f"{cls.__name__}.connect"))
_WRITE_MODE = set("wax+")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
# events that change a path: {event: {index of the path argument: index of its dir_fd argument (None: it has none)}}. A relative path
# with a dir_fd is relative to that directory, not to the working directory (shutil.rmtree does this): it cannot be judged.
_PATH_EVENTS = {"os.remove": {0: 1}, "os.rmdir": {0: 1}, "os.mkdir": {0: 2}, "os.rename": {0: 2, 1: 3}, "os.truncate": {0: None},
                "shutil.copyfile": {1: None}, "shutil.rmtree": {0: 1}}


def _real(path):
    try:
        return os.path.realpath(os.fsdecode(os.fspath(path)))
    except (TypeError, ValueError):
        return None


def _is_env_name(path) -> bool:
    base = os.path.basename(path)
    return base == ".env" or base.startswith(".env.")


def _under(path, base) -> bool:
    return path == base or path.startswith(base + os.sep)


class Isolation:
    def __init__(self, target_root, allowed_tmp=None):
        self.target = os.path.realpath(target_root)
        self.tmp = os.path.realpath(allowed_tmp or tempfile.gettempdir())

    def label(self, path) -> str:
        """A path for the record: relative to the evaluated tree when inside it, else only its last two components."""
        real = _real(path) or "?"
        if _under(real, self.target):
            return os.path.relpath(real, self.target)
        return os.sep.join(real.split(os.sep)[-2:])

    def is_real_env(self, path) -> bool:
        """A `.env` the system must not read: any `.env` outside the temporary folder."""
        real = _real(path)
        return real is not None and _is_env_name(real) and not _under(real, self.tmp)

    # ---- layer 1
    def patch_dotenv(self, synthetic: dict) -> None:
        """`synthetic` is read at call time (the caller fills it after importing the harness)."""
        import dotenv
        import dotenv.main
        real_values, real_load = dotenv.dotenv_values, dotenv.load_dotenv

        def must_redirect(path, stream):
            return stream is None and (path is None or self.is_real_env(path))

        def dotenv_values(dotenv_path=None, stream=None, *args, **kwargs):
            if must_redirect(dotenv_path, stream):
                REDIRECTED.append({"call": "dotenv_values", "path": ".env" if dotenv_path is None else self.label(dotenv_path)})
                return dict(synthetic)
            return real_values(dotenv_path, stream, *args, **kwargs)

        def load_dotenv(dotenv_path=None, stream=None, *args, **kwargs):
            if must_redirect(dotenv_path, stream):
                REDIRECTED.append({"call": "load_dotenv", "path": ".env" if dotenv_path is None else self.label(dotenv_path)})
                return False
            return real_load(dotenv_path, stream, *args, **kwargs)

        for module in (dotenv, dotenv.main):
            module.dotenv_values, module.load_dotenv = dotenv_values, load_dotenv

    # ---- layer 2
    def install_audit(self) -> None:
        def hook(event, args):
            verdict = None
            try:
                if event == "open":
                    path, mode, flags = args[0], args[1], args[2]
                    real = None if isinstance(path, int) else _real(path)
                    if real is None:
                        return
                    if _is_env_name(real) and not _under(real, self.tmp):
                        verdict = ("env", real)
                    elif _under(real, self.target) and ((isinstance(mode, str) and _WRITE_MODE & set(mode))
                                                        or (isinstance(flags, int) and flags & _WRITE_FLAGS)):
                        verdict = ("write", real)
                elif event in _PATH_EVENTS:
                    for index, fd_index in _PATH_EVENTS[event].items():
                        if len(args) <= index or isinstance(args[index], int):
                            continue
                        dir_fd = args[fd_index] if fd_index is not None and len(args) > fd_index else None
                        if dir_fd is not None and dir_fd != -1 and not os.path.isabs(os.fsdecode(os.fspath(args[index]))):
                            continue
                        real = _real(args[index])
                        if real and _under(real, self.target):
                            verdict = ("write", real)
            except Exception:  # noqa: BLE001 - the hook only ever refuses on a positive match
                return
            if verdict is None:
                return
            kind, real = verdict
            (ENV_OPEN_ATTEMPTS if kind == "env" else WRITE_ATTEMPTS).append({"event": event, "path": self.label(real)})
            raise PermissionError(f"e7lab: {'opening a real .env' if kind == 'env' else 'writing into the evaluated tree'} "
                                  f"is refused in an offline run ({event})")

        sys.addaudithook(hook)
