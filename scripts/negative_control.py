#!/usr/bin/env python3
"""Run a check on an older version of some files, in place, then put the files back.

    python3 scripts/negative_control.py --rev 36757807 scripts/ri_levi.py -- .venv/bin/python -m pytest -q tests/test_ri_levi.py
    python3 scripts/negative_control.py --recover .state/negative-control/negative-control-<pid>

The command runs twice, each time under --timeout: first on the current files (the positive control: it
must exit 0), then on the old files, which it must fail with exit code --expect-exit (default 1, pytest's
"some tests failed"). Run it in a linked worktree (git worktree add), never in the main checkout, one run
at a time per worktree.

Exit 0: the command exited --expect-exit on the old files, so the check tells the old code apart (the
expected result of a regression test). Exit 1: the command passed on the old files. Exit 2: no conclusion
(bad arguments, any refusal or error, the command failing on the current files, a timeout, a signal, any
other exit code on the old files, or a file that could not be restored; then a backup stays under
.state/negative-control and --recover puts every file back from it).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
ENVIRONMENT_FILES = ("pyproject.toml", "uv.lock", "package.json", "bun.lock")
BACKUP_NAME = re.compile(r"negative-control-(\d+)")


class Refusal(Exception):
    pass


class Stopped(Refusal):
    pass


@dataclass(frozen=True)
class Swap:
    rel: str
    path: Path
    now: bytes | None
    sha: str
    mode: int | None
    mtime_ns: int | None
    atime_ns: int | None
    old: bytes | None


def _sha(data: bytes | None) -> str:
    return "absent" if data is None else hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False
    )


def _toplevel() -> Path:
    top = _git(Path.cwd(), ["rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        raise Refusal("run it inside a git repository")
    return Path(top.stdout.decode().strip()).resolve()


def _require_linked_worktree(top: Path) -> None:
    dirs = _git(
        top, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"]
    )
    if dirs.returncode != 0:
        raise Refusal(f"git could not tell the git dir of {top}")
    git_dir, common = dirs.stdout.decode().split("\n")[:2]
    if Path(git_dir).resolve() == Path(common).resolve():
        raise Refusal(
            f"{top} is a main checkout (git dir equals common dir): swapping files there can feed old code "
            "to running services; use a linked worktree (git worktree add)"
        )


def _target(top: Path, given: str) -> Path:
    lexical = Path(given).absolute()
    if lexical.is_symlink():
        raise Refusal(f"{given} is a symbolic link; name the real file")
    path = lexical.resolve()
    if not path.is_relative_to(top) or path.is_dir():
        raise Refusal(f"{given} is not a regular file path inside {top}")
    if path.name in ENVIRONMENT_FILES:
        raise Refusal(
            f"{given} defines the environment the command runs in; it is not swapped"
        )
    return path


def _swap(rel: str, path: Path, old: bytes | None) -> Swap:
    if not path.is_file():
        return Swap(rel, path, None, "absent", None, None, None, old)
    st = path.stat()
    now = path.read_bytes()
    mode = st.st_mode & 0o7777
    return Swap(rel, path, now, _sha(now), mode, st.st_mtime_ns, st.st_atime_ns, old)


def _swaps(top: Path, rev: str, paths: list[str]) -> list[Swap]:
    swaps = []
    for given in paths:
        path = _target(top, given)
        rel = path.relative_to(top).as_posix()
        kind = _git(top, ["cat-file", "-t", f"{rev}:{rel}"]).stdout.strip()
        if kind not in (b"", b"blob"):
            raise Refusal(f"{rel} is a {kind.decode()} at {rev}, not a file")
        old = _git(top, ["cat-file", "blob", f"{rev}:{rel}"]).stdout if kind else None
        swaps.append(_swap(rel, path, old))
    return swaps


def _write(path: Path, data: bytes | None, mode: int | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mode is not None:
        os.chmod(path, mode)


def _manifest(rev: str, swaps: list[Swap]) -> str:
    entries = [
        {
            "path": s.rel,
            "sha256": s.sha,
            "mode": s.mode,
            "mtime_ns": s.mtime_ns,
            "atime_ns": s.atime_ns,
        }
        for s in swaps
    ]
    return json.dumps({"rev": rev, "entries": entries}, indent=1)


def _backup(home: Path, rev: str, swaps: list[Swap]) -> Path:
    where = home / f"negative-control-{os.getpid()}"
    where.mkdir()
    (where / "MANIFEST.json").write_text(_manifest(rev, swaps), encoding="utf-8")
    for s in swaps:
        if s.now is not None:
            _write(where / "files" / s.rel, s.now, s.mode)
    return where


def _put_back(s: Swap) -> None:
    _write(s.path, s.now, s.mode)
    if _sha(_read(s.path)) != s.sha:
        raise OSError("the content differs after the write")
    if s.now is not None:
        # After the check, which reads the file: the mtime goes back too, because a bytecode cache
        # compiled from the old file is valid for any file of the same size and mtime second.
        os.utime(s.path, ns=(s.atime_ns, s.mtime_ns))


def _restore(swaps: list[Swap], backup: Path) -> list[str]:
    problems = []
    for s in swaps:
        try:
            _put_back(s)
        except OSError as e:
            problems.append(
                f"{s.rel} was not restored ({e}); the original is in {backup}/files/{s.rel}"
            )
    return problems


def _changed(swaps: list[Swap], backup: Path) -> list[str]:
    problems = []
    for s in swaps:
        during = _read(s.path)
        if _sha(during) in (_sha(s.old), s.sha):
            continue
        if during is None:
            problems.append(f"{s.rel} was removed or replaced during the run")
            continue
        # Someone changed the swapped file during the run: keep their bytes next to the backup.
        _write(backup / "files" / f"{s.rel}.during-run", during, None)
        problems.append(
            f"{s.rel} changed during the run; its content is in {backup}/files/{s.rel}.during-run"
        )
    return problems


def _kill(child: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def _run(command: list[str], timeout: float) -> int | None:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    child = subprocess.Popen(command, start_new_session=True, env=env)
    try:
        rc = child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        rc = None
    finally:
        # Also on a normal exit: a process the command left behind must not outlive the swap.
        _kill(child)
    return rc


def _stopper(seen: list[int]) -> Callable[[int, object], None]:
    def stop(signum: int, _frame: object) -> None:
        # Only the first signal stops the run: a second one must not interrupt the restoring.
        if seen:
            return
        seen.append(signum)
        raise Stopped(f"stopped by signal {signum}")

    return stop


def _hold_signals() -> None:
    signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)


def _home(top: Path) -> Path:
    return top / ".state" / "negative-control"


def _lock(home: Path) -> int:
    home.mkdir(parents=True, exist_ok=True)
    lock = home / "negative-control.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        holder = os.pread(fd, 32, 0).decode().strip() or "unknown"
        os.close(fd)
        raise Refusal(
            f"another negative_control run (pid {holder}) holds {lock}; wait for it"
        ) from None
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def _require_no_leftover(home: Path) -> None:
    left = sorted(home.glob("negative-control-*"))
    if left:
        raise Refusal(
            f"{left[0]} was left by a run that has ended and may hold the only copy of your files; "
            f"run: negative_control.py --recover {left[0]}"
        )


def _plan(top: Path, rev: str, paths: list[str]) -> list[Swap]:
    commit = _git(top, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
    if commit.returncode != 0:
        raise Refusal(f"{rev} is not a commit")
    swaps = _swaps(top, rev, paths)
    if all(s.sha == _sha(s.old) for s in swaps):
        raise Refusal(f"the files are the same at {rev}; nothing to control")
    return swaps


def _positive(swaps: list[Swap], command: list[str], timeout: float) -> None:
    print(
        "negative_control: positive control: running the command on the current files"
    )
    rc = _run(command, timeout)
    if rc is None:
        raise Refusal(f"the command ran past {timeout:g} s on the current files")
    if rc != 0:
        raise Refusal(
            f"the check fails on the current files (exit {rc}); fix it before asking what the old code does"
        )
    if [_sha(_read(s.path)) for s in swaps] != [s.sha for s in swaps]:
        raise Refusal("the command changed the swapped files in the positive control")


def _swapped_run(
    swaps: list[Swap], backup: Path, command: list[str], timeout: float
) -> int | None:
    try:
        for s in swaps:
            _write(s.path, s.old, s.mode)
        rc = _run(command, timeout)
        _hold_signals()
        return rc
    finally:
        _hold_signals()
        gone = (
            []
            if backup.is_dir()
            else [
                f"the backup directory {backup} is gone (the command removed it); the files were restored from memory"
            ]
        )
        problems = gone + _changed(swaps, backup) + _restore(swaps, backup)
        if problems:
            raise Refusal("\n".join([*problems, f"backup directory: {backup}"]))
        shutil.rmtree(backup)


def _verdict(rev: str, rc: int | None, expect: int, timeout: float) -> int:
    if rc is None:
        raise Refusal(
            f"the command ran past {timeout:g} s; files restored, no conclusion"
        )
    if rc == expect:
        print(
            f"negative_control: the command failed on the {rev} versions (exit {rc}): the check detects the old code"
        )
        return 0
    if rc == 0:
        print(
            f"negative_control: the command PASSED on the {rev} versions: the check does not detect the old code"
        )
        return 1
    raise Refusal(
        f"the command exited {rc} on the {rev} versions, not {expect}; files restored, no conclusion"
    )


def _guarded(
    top: Path,
    home: Path,
    rev: str,
    paths: list[str],
    command: list[str],
    timeout: float,
    expect: int,
) -> int:
    _require_no_leftover(home)
    handler = _stopper([])
    for signum in SIGNALS:
        signal.signal(signum, handler)
    swaps = _plan(top, rev, paths)
    _positive(swaps, command, timeout)
    backup = _backup(home, rev, swaps)
    names = ", ".join(s.rel for s in swaps)
    print(f"negative_control: running on {rev} versions of {names}; backup in {backup}")
    rc = _swapped_run(swaps, backup, command, timeout)
    return _verdict(rev, rc, expect, timeout)


def control(
    top: Path,
    rev: str,
    paths: list[str],
    command: list[str],
    timeout: float,
    expect: int,
) -> int:
    _require_linked_worktree(top)
    home = _home(top)
    fd = _lock(home)
    try:
        return _guarded(top, home, rev, paths, command, timeout, expect)
    finally:
        os.close(fd)


def _recorded(top: Path, where: Path, entry: dict) -> Swap:
    path = (top / entry["path"]).resolve()
    if not path.is_relative_to(top):
        raise Refusal(f"{entry['path']} in the manifest points outside {top}")
    sha = entry["sha256"]
    now = None
    if sha != "absent":
        saved = _read(where / "files" / entry["path"])
        # A backup file cut short by the kill is not trusted; the file in place may still be the original.
        now = saved if _sha(saved) == sha else _read(path)
    return Swap(
        entry["path"],
        path,
        now,
        sha,
        entry["mode"],
        entry["mtime_ns"],
        entry["atime_ns"],
        None,
    )


def _recover(top: Path, home: Path, given: Path) -> int:
    where = given.resolve()
    if where.parent != home.resolve() or not BACKUP_NAME.fullmatch(where.name):
        raise Refusal(f"{given} is not a negative-control backup under {home}")
    manifest = json.loads((where / "MANIFEST.json").read_text(encoding="utf-8"))
    swaps = [_recorded(top, where, e) for e in manifest["entries"]]
    problems = _restore(swaps, where)
    if problems:
        raise Refusal("\n".join([*problems, f"backup directory: {where}"]))
    kept = sorted(where.glob("files/**/*.during-run"))
    if kept:
        raise Refusal(
            f"files are restored, but {kept[0]} holds an edit made during that run; keep or remove {where} yourself"
        )
    shutil.rmtree(where)
    print(f"negative_control: restored {len(swaps)} file(s) from {where}")
    return 0


def recover(top: Path, given: Path) -> int:
    home = _home(top)
    fd = _lock(home)
    try:
        return _recover(top, home, given)
    finally:
        os.close(fd)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--rev", help="the commit whose versions of the paths are checked")
    ap.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="seconds before one run of the command is killed (default 600)",
    )
    ap.add_argument(
        "--expect-exit",
        type=int,
        default=1,
        help="the exit code that means the command failed on the old files (default 1, pytest's tests failed)",
    )
    ap.add_argument(
        "--recover",
        metavar="DIR",
        help="put every file back from the backup left by a run that was killed, then remove DIR",
    )
    ap.add_argument("paths", nargs="*", help="files to swap, inside this repository")
    return ap


def _main(argv: list[str]) -> int:
    ap = _parser()
    cut = argv.index("--") if "--" in argv else len(argv)
    a = ap.parse_args(argv[:cut])
    command = argv[cut + 1 :]
    if a.recover:
        if a.rev or a.paths or command:
            ap.error("--recover takes only the backup directory")
        return recover(_toplevel(), Path(a.recover))
    if not a.rev or not a.paths or not command:
        ap.error("--rev, the paths and a command after -- are needed")
    if a.timeout <= 0 or a.expect_exit < 1:
        ap.error("--timeout must be positive and --expect-exit at least 1")
    return control(_toplevel(), a.rev, a.paths, command, a.timeout, a.expect_exit)


def main(argv: list[str]) -> int:
    try:
        return _main(argv)
    except Stopped as e:
        # Raised only when nothing was left swapped: a failed restore raises its own Refusal instead.
        print(f"negative_control: {e}; the files are as they were", file=sys.stderr)
    except Refusal as e:
        print(f"negative_control: {e}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001 - every error ends in exit 2 with its message
        print(f"negative_control: {type(e).__name__}: {e}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
