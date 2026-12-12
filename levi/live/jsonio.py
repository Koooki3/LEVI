"""Small JSON state files shared by the supervisor, its worker and the API.

Reads never block. Writes are atomic (temp file + rename) and, for
read-modify-write, serialised by an ``flock`` on a sibling ``.lock`` file, so
two processes updating one file cannot lose each other's change. A log line is
written, and the log rotated, under the ``flock`` of the file that is current,
so two writers never rotate one file twice. ``update`` keeps a file it cannot parse as
``<name>.corrupt-<ns>`` before it writes the default over it.
"""

import contextlib
import fcntl
import json
import logging
import os
import time
from pathlib import Path


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write(path, value, *, indent=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        temp.write_text(
            json.dumps(value, ensure_ascii=False, indent=indent, allow_nan=False)
        )
        os.replace(temp, path)
    finally:
        with contextlib.suppress(OSError):
            temp.unlink()


@contextlib.contextmanager
def locked(path):
    """Exclusive cross-process lock named after ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def read_or_keep(path, default=None):
    """Read ``path`` once, under the lock of the write that follows. Missing:
    ``default``. Present but unreadable or not JSON: moved aside as
    ``<name>.corrupt-<ns>``, then ``default`` (its rows are the only copy,
    INV-06). The decision rests on that one read, so a file that read fine is
    never replaced by the default; if it cannot be moved aside the error is
    raised and nothing is written over it."""
    path = Path(path)
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        kept = path.with_name(f"{path.name}.corrupt-{time.time_ns()}")
        try:
            os.replace(path, kept)
        except FileNotFoundError:  # removed since the read: nothing left to keep
            return default
        logging.getLogger(__name__).warning(
            "%s could not be read; kept as %s, starting from the default", path, kept
        )
        return default


def update(path, change, default=None):
    """Read, apply ``change(value) -> value|None`` and write back under the
    lock; returns the stored value. ``change`` may edit in place and return
    nothing. A file that does not parse is kept beside it (``.corrupt-<ns>``)
    and the change starts from ``default``."""
    path = Path(path)
    with locked(path):
        value = read_or_keep(path, default() if callable(default) else default)
        result = change(value)
        value = value if result is None else result
        write(path, value, indent=1)
        return value


def append_line(path, record, *, max_bytes=None, keep=3):
    """Append one JSON line (an audit or event log). With ``max_bytes`` the
    file rotates to ``.1``, ``.2``... so it never grows without bound."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, allow_nan=False, default=str)
    # The size check, the rotation and the write happen while holding the lock of
    # the file that is current at that moment: two writers that both saw an
    # oversized file used to rotate it twice (the second os.replace raised
    # FileNotFoundError and its line was lost, INV-07). A writer that waited on a
    # file someone rotated meanwhile finds another inode at ``path`` and retries.
    while True:
        with path.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                held = os.fstat(handle.fileno())
                try:
                    now = os.stat(path)
                except FileNotFoundError:
                    continue  # rotated away while we waited
                if (now.st_dev, now.st_ino) != (held.st_dev, held.st_ino):
                    continue
                # A size of 0 or less means no rotation: below 0 every file,
                # even an empty one, is "too big" and this loop never ended.
                if max_bytes is not None and 0 < max_bytes < held.st_size:
                    for n in range(keep - 1, 0, -1):
                        older = path.with_name(f"{path.name}.{n}")
                        if older.exists():
                            os.replace(older, path.with_name(f"{path.name}.{n + 1}"))
                    os.replace(path, path.with_name(path.name + ".1"))
                    with contextlib.suppress(OSError):
                        path.with_name(f"{path.name}.{keep + 1}").unlink()
                    continue  # write into the new current file, under its lock
                handle.write(line + "\n")
                handle.flush()  # inside the lock, not at close
                return
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
