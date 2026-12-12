#!/usr/bin/env python3
"""Run a check on an older version of some files, in place, then put the files back.

    python3 scripts/negative_control.py --rev 36757807 scripts/ri_levi.py -- .venv/bin/python -m pytest -q tests/test_ri_levi.py

Exit 0: the command failed on the old files, so the check tells the old code apart (the expected result
of a regression test). Exit 1: the command passed on the old files. Exit 2: no conclusion (bad
arguments, timeout, signal, or a file that could not be restored; a backup stays under .state/tmp).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Swap:
    rel: str
    path: Path
    now: bytes | None
    mode: int | None
    old: bytes | None


def _sha(data: bytes | None) -> str:
    return "absent" if data is None else hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False
    )


def _swaps(top: Path, rev: str, paths: list[str]) -> list[Swap]:
    swaps = []
    for given in paths:
        path = Path(given).absolute()
        if not path.is_relative_to(top) or path.is_dir() or path.is_symlink():
            raise SystemExit(
                f"negative_control: {given} is not a regular file path inside {top}"
            )
        rel = path.relative_to(top).as_posix()
        kind = _git(top, ["cat-file", "-t", f"{rev}:{rel}"]).stdout.strip()
        if kind not in (b"", b"blob"):
            raise SystemExit(
                f"negative_control: {rel} is a {kind.decode()} at {rev}, not a file"
            )
        old = _git(top, ["cat-file", "blob", f"{rev}:{rel}"]).stdout if kind else None
        now = _read(path)
        mode = path.stat().st_mode if now is not None else None
        swaps.append(Swap(rel, path, now, mode, old))
    return swaps


def _write(path: Path, data: bytes | None, mode: int | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mode is not None:
        os.chmod(path, mode)


def _backup(top: Path, swaps: list[Swap]) -> Path:
    where = top / ".state" / "tmp" / f"negative-control-{os.getpid()}"
    for s in swaps:
        if s.now is not None:
            _write(where / s.rel, s.now, s.mode)
    (where / "PATHS").parent.mkdir(parents=True, exist_ok=True)
    (where / "PATHS").write_text(
        "".join(f"{s.rel} {_sha(s.now)}\n" for s in swaps), encoding="utf-8"
    )
    return where


def _restore(swaps: list[Swap], backup: Path) -> list[str]:
    problems = []
    for s in swaps:
        during = _read(s.path)
        if _sha(during) not in (_sha(s.old), _sha(s.now)):
            # Someone changed the swapped file during the run: keep their bytes next to the backup.
            _write(backup / f"{s.rel}.during-run", during, None)
            problems.append(
                f"{s.rel} changed during the run; its content is in {backup}/{s.rel}.during-run"
            )
        _write(s.path, s.now, s.mode)
        if _sha(_read(s.path)) != _sha(s.now):
            problems.append(
                f"{s.rel} was not restored; the original is in {backup}/{s.rel}"
            )
    return problems


def _kill(child: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def _run(command: list[str], timeout: float) -> int | None:
    child = subprocess.Popen(command, start_new_session=True)
    try:
        rc = child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        rc = None
    finally:
        # Also on a normal exit: a process the command left behind must not outlive the swap.
        _kill(child)
    return rc


def _stop(signum: int, _frame: object) -> None:
    raise Stopped(signum)


def control(
    top: Path, rev: str, paths: list[str], command: list[str], timeout: float
) -> int:
    commit = _git(top, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
    if commit.returncode != 0:
        raise SystemExit(f"negative_control: {rev} is not a commit")
    swaps = _swaps(top, rev, paths)
    if all(_sha(s.now) == _sha(s.old) for s in swaps):
        raise SystemExit(
            f"negative_control: the files are the same at {rev}; nothing to control"
        )
    backup = _backup(top, swaps)
    print(
        f"negative_control: running on {rev} versions of {', '.join(s.rel for s in swaps)}; backup in {backup}"
    )
    rc, stopped = None, None
    for signum in SIGNALS:
        signal.signal(signum, _stop)
    try:
        for s in swaps:
            _write(s.path, s.old, s.mode)
        rc = _run(command, timeout)
    except Stopped as e:
        stopped = e.args[0]
    finally:
        for signum in SIGNALS:
            signal.signal(signum, signal.SIG_IGN)
        problems = _restore(swaps, backup)
    for p in problems:
        print(f"negative_control: {p}", file=sys.stderr)
    if problems:
        return 2
    shutil.rmtree(backup)
    return _verdict(rev, rc, stopped, timeout)


def _verdict(rev: str, rc: int | None, stopped: int | None, timeout: float) -> int:
    if stopped is not None:
        print(
            f"negative_control: stopped by signal {stopped}; files restored",
            file=sys.stderr,
        )
        return 2
    if rc is None:
        print(
            f"negative_control: the command ran past {timeout:g} s; files restored, no conclusion",
            file=sys.stderr,
        )
        return 2
    if rc == 0:
        print(
            f"negative_control: the command PASSED on the {rev} versions: the check does not detect the old code"
        )
        return 1
    print(
        f"negative_control: the command failed on the {rev} versions (exit {rc}): the check detects the old code"
    )
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--rev",
        required=True,
        help="the commit whose versions of the paths are checked",
    )
    ap.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="seconds before the command is killed (default 600)",
    )
    ap.add_argument("paths", nargs="+", help="files to swap, inside this repository")
    if "--" not in argv:
        ap.error("put the command after --")
    cut = argv.index("--")
    a = ap.parse_args(argv[:cut])
    command = argv[cut + 1 :]
    if not command or a.timeout <= 0:
        ap.error("a command after -- and a positive --timeout are needed")
    top = _git(Path.cwd(), ["rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        raise SystemExit("negative_control: run it inside a git repository")
    return control(
        Path(top.stdout.decode().strip()), a.rev, a.paths, command, a.timeout
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
