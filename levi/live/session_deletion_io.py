"""Bounded, no-follow filesystem observations for session deletion planning.

Reads use one physical descriptor, and every consumed generation is checked
again before the caller may use the checkpoint. This module never deletes.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import stat
from pathlib import Path

from ..dataset_management import ManagementError

MAX_JSON_BYTES = 1024 * 1024
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_JSON_VALUES = 100000
MAX_JSON_DEPTH = 64
MAX_ENTRIES = 4096


def _changed():
    return ManagementError(
        409,
        "Deletion inputs changed or contain a symbolic link/unsafe path; preview again",
    )


def stamp(st):
    return [
        st.st_dev,
        st.st_ino,
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
        st.st_mode,
        st.st_nlink,
    ]


class BudgetExceeded(ManagementError):
    """Exhaustion cannot be converted into a partial ownership preview."""


class RequestBudget:
    """One preview's cumulative IO/JSON/observation budget, across retries."""

    def __init__(self, *, max_entries=MAX_ENTRIES):
        self.bytes = 0
        self.values = 0
        self.entries = 0
        self.max_entries = max_entries


class Snapshot:
    def __init__(self, roots, *, max_entries=MAX_ENTRIES, budget=None):
        self.roots = tuple(Path(p).absolute() for p in roots)
        if not self.roots or any(p == Path("/") or ".." in p.parts for p in self.roots):
            raise _changed()
        self.max_entries = max_entries
        self.entries = {}
        self.ancestors = {}
        self.raw = {}
        self.parsed = {}
        self.budget = (
            budget if budget is not None else RequestBudget(max_entries=max_entries)
        )

    def _path(self, path):
        path = Path(path).absolute()
        if ".." in path.parts or not any(
            path == root or path.is_relative_to(root) for root in self.roots
        ):
            raise _changed()
        return path

    @contextlib.contextmanager
    def open(self, path, *, directory=False):
        path = self._path(path)
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        parent = Path("/")
        try:
            for part in path.parts[1:-1]:
                child = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
                os.close(fd)
                fd = child
                parent /= part
                st = os.fstat(fd)
                identity = (st.st_dev, st.st_ino, st.st_mode)
                if parent in self.ancestors and self.ancestors[parent] != identity:
                    raise _changed()
                self.ancestors[parent] = identity
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            if directory:
                flags |= os.O_DIRECTORY
            child = os.open(path.name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            if not (
                stat.S_ISDIR(st.st_mode)
                if directory
                else (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode))
            ):
                raise _changed()
            yield fd
        finally:
            os.close(fd)

    def _record(self, path, st, names=None):
        record = {"stamp": stamp(st) if st else None, "names": names}
        if path in self.entries:
            previous = self.entries[path]
            if previous["stamp"] != record["stamp"]:
                raise _changed()
            if (
                previous["names"] is not None
                and names is not None
                and previous["names"] != names
            ):
                raise _changed()
            if names is None:
                record["names"] = previous["names"]
        else:
            if (
                len(self.entries) >= self.max_entries
                or self.budget.entries >= self.budget.max_entries
            ):
                raise BudgetExceeded(409, "Deletion planning scan limit exceeded")
            self.budget.entries += 1
        self.entries[path] = record

    def _check_leaf(self, path, expected):
        try:
            with self.open(path) as fd:
                if stamp(os.fstat(fd)) != expected:
                    raise _changed()
        except OSError as exc:
            raise _changed() from exc

    def stat(self, path, *, optional=False):
        path = self._path(path)
        try:
            with self.open(path) as fd:
                st = os.fstat(fd)
                self._record(path, st)
                return st
        except FileNotFoundError:
            if optional:
                self._record(path, None)
                return None
            raise _changed() from None
        except OSError as exc:
            raise _changed() from exc

    def _names(self, fd):
        names = []
        with os.scandir(fd) as entries:
            for entry in entries:
                names.append(entry.name)
                if len(names) > self.max_entries:
                    raise BudgetExceeded(409, "Deletion planning scan limit exceeded")
        return sorted(names)

    def listdir(self, path, *, optional=False):
        path = self._path(path)
        try:
            with self.open(path, directory=True) as fd:
                before = os.fstat(fd)
                names = self._names(fd)
                if stamp(before) != stamp(os.fstat(fd)):
                    raise _changed()
                self._record(path, before, names)
            self._check_leaf(path, stamp(before))
            return names
        except FileNotFoundError:
            if optional:
                self._record(path, None)
                return []
            raise _changed() from None
        except OSError as exc:
            raise _changed() from exc

    def read(self, path, *, optional=False):
        path = self._path(path)
        if path in self.raw:
            return self.raw[path]
        try:
            with self.open(path) as fd:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode):
                    raise _changed()
                remaining = MAX_REQUEST_BYTES - self.budget.bytes
                limit = min(MAX_JSON_BYTES, remaining)
                if before.st_size > limit:
                    raise BudgetExceeded(409, "Deletion JSON byte budget exceeded")
                chunks, size = [], 0
                while size < limit:
                    block = os.read(fd, min(65536, limit - size))
                    if not block:
                        break
                    chunks.append(block)
                    size += len(block)
                    self.budget.bytes += len(block)
                if size != before.st_size:
                    raise _changed()
                if stamp(before) != stamp(os.fstat(fd)):
                    raise _changed()
                raw = b"".join(chunks)
                self._record(path, before)
            self._check_leaf(path, stamp(before))
        except FileNotFoundError:
            if not optional:
                raise _changed() from None
            self._record(path, None)
            raw = None
        except OSError as exc:
            raise _changed() from exc
        self.raw[path] = raw
        return raw

    def json(self, path, *, optional=False):
        path = self._path(path)
        if path in self.parsed:
            return self.parsed[path]
        raw = self.read(path, optional=optional)
        if raw is None:
            return None

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON member")
                result[key] = value
            return result

        def finite(_):
            raise ValueError("Nonfinite JSON")

        try:
            value = json.loads(raw, object_pairs_hook=unique, parse_constant=finite)
            pending = [(value, 0)]
            while pending:
                node, depth = pending.pop()
                self.budget.values += 1
                if self.budget.values > MAX_JSON_VALUES or depth > MAX_JSON_DEPTH:
                    raise BudgetExceeded(409, "Deletion JSON structure budget exceeded")
                if isinstance(node, float) and not math.isfinite(node):
                    raise ValueError("Nonfinite JSON")
                if isinstance(node, dict):
                    pending.extend((v, depth + 1) for v in node.values())
                elif isinstance(node, list):
                    pending.extend((v, depth + 1) for v in node)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise ManagementError(
                409, "Deletion JSON is invalid or exceeds its structure budget"
            ) from exc
        self.parsed[path] = value
        return value

    def assert_unchanged(self, *, added_locks=()):
        try:
            self._assert_unchanged(added_locks=added_locks)
        except OSError as exc:
            raise _changed() from exc

    def _assert_unchanged(self, *, added_locks=()):
        for path, record in list(self.entries.items()):
            if record["stamp"] is None:
                try:
                    with self.open(path):
                        raise _changed()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise _changed() from exc
            else:
                additions = {
                    Path(p).name for p in added_locks if Path(p).parent == path
                }
                if additions and record["names"] is not None:
                    with self.open(path, directory=True) as fd:
                        current = stamp(os.fstat(fd))
                        if (
                            current[:2] != record["stamp"][:2]
                            or current[5] != record["stamp"][5]
                        ):
                            raise _changed()
                        if set(self._names(fd)) != set(record["names"]) | additions:
                            raise _changed()
                else:
                    self._check_leaf(path, record["stamp"])
                    if record["names"] is not None:
                        with self.open(path, directory=True) as fd:
                            if self._names(fd) != record["names"]:
                                raise _changed()

    def checkpoint(self):
        return [
            {
                "path": str(path),
                **record,
                "sha256": hashlib.sha256(self.raw[path]).hexdigest()
                if self.raw.get(path) is not None
                else None,
            }
            for path, record in sorted(self.entries.items())
        ]

    @contextlib.contextmanager
    def lock(self, path):
        """Use the same management lock inode, without following a leaf link."""
        path = self._path(path)
        try:
            with self.open(path.parent, directory=True) as parent:
                fd = os.open(
                    path.name,
                    os.O_RDWR
                    | os.O_CREAT
                    | os.O_NOFOLLOW
                    | os.O_CLOEXEC
                    | os.O_NONBLOCK,
                    0o600,
                    dir_fd=parent,
                )
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise _changed()
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise ManagementError(
                            409,
                            "The dataset is being updated; try again after the task finishes",
                        ) from exc
                    expected = stamp(os.fstat(fd))
                    self._check_leaf(path, expected)
                    yield
                    self._check_leaf(path, expected)
                finally:
                    os.close(fd)
        except OSError as exc:
            raise _changed() from exc
