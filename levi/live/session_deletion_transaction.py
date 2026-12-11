"""Recoverable staging only; not an API and not deletion authorization.

The caller must hold management locks and supply a complete pinned ownership
snapshot. This layer moves proven nodes to adjacent backups and can restore
uncommitted moves after interruption. It never purges a backup or grants writer
eligibility. Integration and membership-aware commit remain separate.
"""

from __future__ import annotations

import ctypes
import json
import os
import stat
import uuid
from pathlib import Path

from .. import dataset_management as dm
from .session_deletion_io import MAX_JSON_BYTES, Snapshot, stamp

SCHEMA = "levi.live.session-data-transaction.v1"
_LIBC = ctypes.CDLL(None, use_errno=True)


def _reject():
    return dm.ManagementError(
        409, "Deletion staging inputs changed; recovery must preserve remaining backups"
    )


def _rename(parent, source, target):
    """Linux atomic no-replace rename: rollback never overwrites a new node."""
    method = getattr(_LIBC, "renameat2", None)
    if method is None:
        raise dm.ManagementError(409, "Safe no-replace staging is unavailable")
    result = method(
        ctypes.c_int(parent),
        ctypes.c_char_p(os.fsencode(source)),
        ctypes.c_int(parent),
        ctypes.c_char_p(os.fsencode(target)),
        ctypes.c_uint(1),
    )
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    os.fsync(parent)
    return stamp(os.stat(target, dir_fd=parent, follow_symlinks=False))


def _save(snapshot, journal, value):
    raw = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode()
    if len(raw) > MAX_JSON_BYTES:
        raise dm.ManagementError(409, "Deletion journal byte budget exceeded")
    with snapshot.open(journal.parent, directory=True) as parent:
        temp = f".{journal.name}.{uuid.uuid4().hex}.partial"
        fd = os.open(
            temp,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            # The journal is private to this transaction and its lock; replacing
            # its own prior generation does not replace source or backup data.
            os.replace(temp, journal.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            try:
                os.unlink(temp, dir_fd=parent)
            except FileNotFoundError:
                pass


def _tree(snapshot, path):
    out, pending = {}, [path]
    while pending:
        node = pending.pop()
        st = snapshot.stat(node)
        out[str(node.relative_to(path))] = stamp(st)
        if stat.S_ISDIR(st.st_mode):
            pending.extend(node / name for name in snapshot.listdir(node))
    return out


def _same_tree(current, expected):
    if current.keys() != expected.keys():
        return False
    for key, value in current.items():
        previous = expected[key]
        # A rename changes the moved node's ctime, not its contents. Child
        # generations remain exact; changing a child invalidates recovery.
        indices = (0, 1, 2, 3, 5, 6) if key == "." else range(7)
        if any(value[i] != previous[i] for i in indices):
            return False
    return True


def prepare(snapshot, journal, paths, *, identity, fingerprint):
    """Record bounded directory trees; ordinary file roots are not supported."""
    journal = snapshot._path(journal)
    paths = sorted({snapshot._path(p) for p in paths})
    if (
        not paths
        or not isinstance(identity, dict)
        or not isinstance(fingerprint, str)
        or not fingerprint
    ):
        raise _reject()
    if any(a != b and a.is_relative_to(b) for a in paths for b in paths):
        raise _reject()
    if any(
        p in snapshot.roots or journal == p or journal.is_relative_to(p) for p in paths
    ):
        raise _reject()
    dm._protect(paths)
    snapshot.assert_unchanged()
    transaction = uuid.uuid4().hex
    entries = []
    for number, path in enumerate(paths):
        pinned = set(snapshot.entries)
        before = _tree(snapshot, path)
        # A directory root has exact child generations; an ordinary file root
        # lacks that independent evidence when rename changes its ctime.
        if not stat.S_ISDIR(before["."][5]):
            raise _reject()
        if any(path / relative not in pinned for relative in before):
            raise _reject()
        # Every tree must already have been observed by the ownership planner.
        entries.append(
            {
                "source": str(path),
                "backup": str(
                    path.with_name(f".levi-session-delete-{transaction}-{number}")
                ),
                "tree": before,
            }
        )
    snapshot.assert_unchanged()
    value = {
        "schema": SCHEMA,
        "id": transaction,
        "identity": identity,
        "fingerprint": fingerprint,
        "phase": "prepared",
        "entries": entries,
    }
    # Reserve the journal name without overwriting another transaction.
    with snapshot.open(journal.parent, directory=True) as parent:
        fd = os.open(
            journal.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        os.close(fd)
    _save(snapshot, journal, value)
    return value


def _load(roots, journal):
    snapshot = Snapshot(roots)
    value = snapshot.json(journal)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "id", "identity", "fingerprint", "phase", "entries"}
        or value["schema"] != SCHEMA
    ):
        raise _reject()
    if (
        value["phase"]
        not in {
            "prepared",
            "staging",
            "staged",
            "rolling_back",
            "rolled_back",
            "recovery_required",
        }
        or not isinstance(value["id"], str)
        or len(value["id"]) != 32
        or any(c not in "0123456789abcdef" for c in value["id"])
    ):
        raise _reject()
    if (
        not isinstance(value["identity"], dict)
        or not isinstance(value["fingerprint"], str)
        or not value["fingerprint"]
    ):
        raise _reject()
    entries = value["entries"]
    if not isinstance(entries, list) or not entries or len(entries) > 4096:
        raise _reject()
    sources = []
    for number, row in enumerate(entries):
        if not isinstance(row, dict) or set(row) not in (
            {"source", "backup", "tree"},
            {"source", "backup", "tree", "quarantine"},
        ):
            raise _reject()
        if not isinstance(row["source"], str) or not isinstance(row["backup"], str):
            raise _reject()
        source = snapshot._path(row["source"])
        backup = snapshot._path(row["backup"])
        if (
            backup != source.with_name(f".levi-session-delete-{value['id']}-{number}")
            or not isinstance(row["tree"], dict)
            or "." not in row["tree"]
        ):
            raise _reject()
        if "quarantine" in row:
            if not isinstance(row["quarantine"], str):
                raise _reject()
            quarantine = snapshot._path(row["quarantine"])
            prefix = f".levi-session-delete-{value['id']}-rejected-"
            suffix = quarantine.name.removeprefix(prefix)
            if (
                quarantine.parent != source.parent
                or not quarantine.name.startswith(prefix)
                or len(suffix) != 32
                or any(c not in "0123456789abcdef" for c in suffix)
            ):
                raise _reject()
        for key, generation in row["tree"].items():
            if (
                not isinstance(key, str)
                or Path(key).is_absolute()
                or ".." in Path(key).parts
                or not isinstance(generation, list)
                or len(generation) != 7
                or any(
                    isinstance(n, bool) or not isinstance(n, int) for n in generation
                )
            ):
                raise _reject()
        if not stat.S_ISDIR(row["tree"]["."][5]):
            raise _reject()
        if (
            source in snapshot.roots
            or Path(journal) == source
            or Path(journal).is_relative_to(source)
        ):
            raise _reject()
        sources.append(source)
    if len(set(sources)) != len(sources) or any(
        a != b and a.is_relative_to(b) for a in sources for b in sources
    ):
        raise _reject()
    snapshot.assert_unchanged()
    return snapshot, value


def _locations(snapshot, value):
    locations = []
    for row in value["entries"]:
        source, backup = Path(row["source"]), Path(row["backup"])
        present = [
            p for p in (source, backup) if snapshot.stat(p, optional=True) is not None
        ]
        if len(present) != 1 or not _same_tree(
            _tree(snapshot, present[0]), row["tree"]
        ):
            raise _reject()
        locations.append(present[0])
    snapshot.assert_unchanged()
    return locations


def _moved(roots, journal, value, row, present, target):
    """Verify actual moved contents; preserve anomalous nodes without completion."""
    current = Snapshot(roots)
    if not _same_tree(_tree(current, present), row["tree"]):
        raise _reject()
    current.assert_unchanged()
    moved = None
    try:
        with current.open(present.parent, directory=True) as parent:
            moved = _rename(parent, present.name, target.name)
        after = Snapshot(roots)
        if not _same_tree(_tree(after, target), row["tree"]):
            raise _reject()
        after.assert_unchanged()
    except (dm.ManagementError, OSError):
        # Only isolate the exact node observed by the actual rename. A newly
        # created/rebound target is preserved at its name, never overwritten
        # or moved on the strength of an expected pathname.
        if moved is not None:
            quarantine = target.with_name(
                f".levi-session-delete-{value['id']}-rejected-{uuid.uuid4().hex}"
            )
            guard = Snapshot(roots)
            try:
                with guard.open(target.parent, directory=True) as parent:
                    if (
                        stamp(
                            os.stat(target.name, dir_fd=parent, follow_symlinks=False)
                        )
                        == moved
                    ):
                        _rename(parent, target.name, quarantine.name)
                        row["quarantine"] = str(quarantine)
            except (OSError, dm.ManagementError):
                pass  # Keep every remaining node; no cleanup or retry is safe.
        value["phase"] = "recovery_required"
        _save(Snapshot(roots), Path(journal), value)
        raise _reject() from None


def _complete(roots, journal, value, expected_name, phase):
    """Recheck the whole batch, not just the last moved node."""
    final = Snapshot(roots)
    try:
        locations = _locations(final, value)
        if any(
            str(p) != row[expected_name]
            for p, row in zip(locations, value["entries"], strict=True)
        ):
            raise _reject()
        final.assert_unchanged()
    except (dm.ManagementError, OSError):
        value["phase"] = "recovery_required"
        _save(Snapshot(roots), Path(journal), value)
        raise _reject() from None
    value["phase"] = phase
    _save(Snapshot(roots), Path(journal), value)
    return value


def stage(roots, journal):
    """Resume planned directory moves; stop on any anomalous actual node."""
    snapshot, value = _load(roots, journal)
    if value["phase"] in {"rolling_back", "rolled_back", "recovery_required"}:
        raise _reject()
    dm._protect([Path(row["source"]) for row in value["entries"]])
    locations = _locations(snapshot, value)
    value["phase"] = "staging"
    _save(snapshot, Path(journal), value)
    for row, present in zip(value["entries"], locations, strict=True):
        if str(present) != row["backup"]:
            _moved(roots, journal, value, row, present, Path(row["backup"]))
    return _complete(roots, journal, value, "backup", "staged")


def rollback(roots, journal):
    """Restore exact uncommitted directories, preserving collisions/anomalies."""
    snapshot, value = _load(roots, journal)
    if value["phase"] == "recovery_required":
        raise _reject()
    locations = _locations(snapshot, value)
    value["phase"] = "rolling_back"
    _save(snapshot, Path(journal), value)
    for row, present in reversed(list(zip(value["entries"], locations, strict=True))):
        if str(present) != row["source"]:
            _moved(roots, journal, value, row, present, Path(row["source"]))
    return _complete(roots, journal, value, "source", "rolled_back")
