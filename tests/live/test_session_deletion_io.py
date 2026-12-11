"""Pinned observations use only pytest temporary files and fake metadata."""

import os

import pytest

from levi.dataset_management import ManagementError
from levi.live import session_deletion_io as io


def test_stable_checkpoint_and_optional_missing(tmp_path):
    path = tmp_path / "meta.json"
    path.write_text('{"run_id":"fake"}')
    snap = io.Snapshot([tmp_path])
    assert snap.json(path) == {"run_id": "fake"}
    assert snap.json(tmp_path / "missing", optional=True) is None
    snap.assert_unchanged()
    assert snap.checkpoint()[0]["sha256"]
    (tmp_path / "missing").write_text("new")
    with pytest.raises(ManagementError):
        snap.assert_unchanged()


@pytest.mark.parametrize("kind", ["leaf", "parent", "fifo", "outside"])
def test_unsafe_paths_fail_without_following(tmp_path, kind):
    folder = tmp_path / "real"
    folder.mkdir()
    path = folder / "meta"
    path.write_text("{}")
    snap = io.Snapshot([tmp_path])
    if kind == "leaf":
        candidate = tmp_path / "leaf"
        candidate.symlink_to(path)
    elif kind == "parent":
        (tmp_path / "link").symlink_to(folder, target_is_directory=True)
        candidate = tmp_path / "link/meta"
    elif kind == "fifo":
        candidate = tmp_path / "fifo"
        os.mkfifo(candidate)
    else:
        candidate = tmp_path / "../foreign"
    with pytest.raises(ManagementError):
        snap.read(candidate)


@pytest.mark.parametrize("payload", ['{"a":1,"a":2}', "[NaN]", "[Infinity]", "\xff"])
def test_ambiguous_or_invalid_json_rejected(tmp_path, payload):
    path = tmp_path / "meta"
    path.write_bytes(payload.encode("latin1"))
    with pytest.raises(ManagementError, match="JSON is invalid"):
        io.Snapshot([tmp_path]).json(path)


def test_file_and_aggregate_byte_limits_checked_before_read(tmp_path, monkeypatch):
    path = tmp_path / "a"
    path.write_text("{}")
    other = tmp_path / "b"
    other.write_text("{}")
    monkeypatch.setattr(io, "MAX_REQUEST_BYTES", 3)
    snap = io.Snapshot([tmp_path])
    assert snap.read(path) == b"{}"

    def unexpected(*args):
        pytest.fail("oversized input must be rejected before reading bytes")

    monkeypatch.setattr(io.os, "read", unexpected)
    with pytest.raises(ManagementError, match="byte budget"):
        snap.read(other)
    monkeypatch.setattr(io, "MAX_JSON_BYTES", 1)
    with pytest.raises(ManagementError, match="byte budget"):
        io.Snapshot([tmp_path]).read(path)


@pytest.mark.parametrize("limit", ["depth", "values"])
def test_json_structure_budget(tmp_path, monkeypatch, limit):
    path = tmp_path / "meta"
    path.write_text("[[[0]]]")
    monkeypatch.setattr(
        io, "MAX_JSON_DEPTH" if limit == "depth" else "MAX_JSON_VALUES", 2
    )
    with pytest.raises(ManagementError, match="structure budget"):
        io.Snapshot([tmp_path]).json(path)


def test_leaf_replacement_during_read_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "meta"
    path.write_text('{"identity":"A"}')
    actual_read = io.os.read
    seen = []

    def replaced(fd, size):
        if not seen:
            path.rename(tmp_path / "original")
            path.write_text('{"identity":"B"}')
        data = actual_read(fd, size)
        seen.append(data)
        return data

    monkeypatch.setattr(io.os, "read", replaced)
    with pytest.raises(ManagementError):
        io.Snapshot([tmp_path]).json(path)
    assert b'"B"' not in b"".join(seen)


def test_parent_rebinding_and_cached_read_are_rechecked(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    path = folder / "meta"
    path.write_text("{}")
    snap = io.Snapshot([tmp_path])
    snap.read(path)
    folder.rename(tmp_path / "old")
    folder.mkdir()
    path.write_text("{}")
    with pytest.raises(ManagementError):
        snap.assert_unchanged()


def test_directory_and_entry_budget(tmp_path):
    (tmp_path / "a").write_text("{}")
    (tmp_path / "b").write_text("{}")
    with pytest.raises(ManagementError, match="scan limit"):
        io.Snapshot([tmp_path], max_entries=1).listdir(tmp_path)
    snap = io.Snapshot([tmp_path])
    snap.listdir(tmp_path)
    (tmp_path / "new").write_text("{}")
    with pytest.raises(ManagementError):
        snap.assert_unchanged()


def test_lock_addition_is_exact_and_lock_rebinding_rejected(tmp_path):
    snap = io.Snapshot([tmp_path])
    snap.listdir(tmp_path)
    lock = tmp_path / "catalogue.lock"
    with snap.lock(lock):
        snap.assert_unchanged(added_locks=[lock])
        (tmp_path / "unexpected").write_text("new")
        with pytest.raises(ManagementError):
            snap.assert_unchanged(added_locks=[lock])
    with pytest.raises(ManagementError), io.Snapshot([tmp_path]).lock(lock):
        lock.rename(tmp_path / "old-lock")
        lock.write_text("")


def test_descriptors_close_when_read_fails(tmp_path, monkeypatch):
    path = tmp_path / "meta"
    path.write_text("{}")
    opened = set()
    actual_open, actual_close = io.os.open, io.os.close

    def tracked_open(*a, **kw):
        fd = actual_open(*a, **kw)
        opened.add(fd)
        return fd

    def tracked_close(fd):
        opened.discard(fd)
        return actual_close(fd)

    def broken_read(*a):
        raise OSError("fake read failure")

    monkeypatch.setattr(io.os, "open", tracked_open)
    monkeypatch.setattr(io.os, "close", tracked_close)
    monkeypatch.setattr(io.os, "read", broken_read)
    with pytest.raises(ManagementError):
        io.Snapshot([tmp_path]).read(path)
    assert not opened


@pytest.mark.parametrize("payload", ["1e309", "-1e309", '{"nested":[1e309]}'])
def test_exponent_overflow_rejected(tmp_path, payload):
    path = tmp_path / "meta"
    path.write_text(payload)
    with pytest.raises(ManagementError, match="JSON is invalid"):
        io.Snapshot([tmp_path]).json(path)


def test_finite_exponents_remain_valid(tmp_path):
    path = tmp_path / "meta"
    path.write_text("[1e308,-1e308,1e-309]")
    assert io.Snapshot([tmp_path]).json(path) == [1e308, -1e308, 1e-309]


@pytest.mark.parametrize("kind", ["bytes", "values", "entries"])
def test_request_budget_shared_by_fresh_snapshots(tmp_path, monkeypatch, kind):
    path = tmp_path / "meta"
    path.write_text("[0]")
    budget = io.RequestBudget(max_entries=1 if kind == "entries" else 10)
    monkeypatch.setattr(io, "MAX_REQUEST_BYTES", 5 if kind == "bytes" else 100)
    monkeypatch.setattr(io, "MAX_JSON_VALUES", 3 if kind == "values" else 100)
    assert io.Snapshot([tmp_path], budget=budget).json(path) == [0]
    with pytest.raises(ManagementError):
        io.Snapshot([tmp_path], budget=budget).json(path)


def test_cached_reads_are_charged_once_within_same_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "meta"
    path.write_text("[0]")
    monkeypatch.setattr(io, "MAX_REQUEST_BYTES", 3)
    monkeypatch.setattr(io, "MAX_JSON_VALUES", 2)
    budget = io.RequestBudget(max_entries=1)
    snapshot = io.Snapshot([tmp_path], budget=budget)
    for _ in range(3):
        assert snapshot.json(path) == [0]
    assert (budget.bytes, budget.values, budget.entries) == (3, 2, 1)
