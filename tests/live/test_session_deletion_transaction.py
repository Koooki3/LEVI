"""Staging/rollback tests move only temporary fake rollout directories."""

import json
import os
from pathlib import Path

import pytest

from levi.dataset_management import ManagementError
from levi.live import session_deletion_transaction as tx
from levi.live.session_deletion_io import Snapshot, stamp


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setenv("LEVI_POOL_HELDOUT", "none")
    paths = []
    for number in range(2):
        folder = tmp_path / f"episode-{number}"
        folder.mkdir()
        (folder / "metadata.json").write_text(json.dumps({"eval": {"run_id": "fake"}}))
        paths.append(folder)
    journal = tmp_path / "transaction.json"
    snap = Snapshot([tmp_path])
    for path in paths:
        tx._tree(snap, path)
    tx.prepare(
        snap, journal, paths, identity={"run_id": "fake"}, fingerprint="fake-preview"
    )
    return tmp_path, paths, journal


def test_normal_stage_and_rollback_preserve_all_contents(prepared):
    root, paths, journal = prepared
    value = tx.stage([root], journal)
    assert value["phase"] == "staged"
    assert all(not p.exists() for p in paths)
    assert all(
        Path(r["backup"]).joinpath("metadata.json").exists() for r in value["entries"]
    )
    assert tx.stage([root], journal)["phase"] == "staged"
    assert tx.rollback([root], journal)["phase"] == "rolled_back"
    assert all(p.joinpath("metadata.json").exists() for p in paths)
    assert tx.rollback([root], journal)["phase"] == "rolled_back"


def test_interruption_after_rename_can_resume_without_in_memory_state(
    prepared, monkeypatch
):
    root, paths, journal = prepared
    rename = tx._rename
    calls = []

    def interrupted(*args):
        rename(*args)
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("fake process interruption after durable rename")

    monkeypatch.setattr(tx, "_rename", interrupted)
    with pytest.raises(RuntimeError):
        tx.stage([root], journal)
    assert not paths[0].exists() and paths[1].exists()
    monkeypatch.setattr(tx, "_rename", rename)
    assert tx.stage([root], journal)["phase"] == "staged"
    tx.rollback([root], journal)
    assert all(p.exists() for p in paths)


def test_interruption_mid_rollback_is_idempotently_recoverable(prepared, monkeypatch):
    root, paths, journal = prepared
    tx.stage([root], journal)
    rename = tx._rename

    def interrupted(*args):
        rename(*args)
        raise RuntimeError("fake restore interruption")

    monkeypatch.setattr(tx, "_rename", interrupted)
    with pytest.raises(RuntimeError):
        tx.rollback([root], journal)
    monkeypatch.setattr(tx, "_rename", rename)
    assert tx.rollback([root], journal)["phase"] == "rolled_back"
    assert all(p.exists() for p in paths)


def test_new_source_blocks_restore_without_overwriting_it(prepared):
    root, paths, journal = prepared
    value = tx.stage([root], journal)
    paths[0].mkdir()
    paths[0].joinpath("new-user-file").write_text("new")
    with pytest.raises(ManagementError):
        tx.rollback([root], journal)
    assert paths[0].joinpath("new-user-file").read_text() == "new"
    assert all(Path(r["backup"]).exists() for r in value["entries"])


@pytest.mark.parametrize("change", ["new", "edit", "symlink"])
def test_changed_preview_or_backup_refused_and_preserved(prepared, change):
    root, paths, journal = prepared
    if change == "new":
        paths[0].joinpath("new.file").write_text("new")
        with pytest.raises(ManagementError):
            tx.stage([root], journal)
        assert all(p.exists() for p in paths)
        return
    value = tx.stage([root], journal)
    backup = Path(value["entries"][0]["backup"])
    if change == "edit":
        backup.joinpath("metadata.json").write_text("changed")
    else:
        backup.joinpath("link").symlink_to(backup / "metadata.json")
    with pytest.raises(ManagementError):
        tx.rollback([root], journal)
    assert backup.exists()


def test_foreign_or_malformed_journal_paths_are_not_opened(prepared):
    root, paths, journal = prepared
    value = json.loads(journal.read_text())
    value["entries"][0]["backup"] = str(root.parent / "foreign")
    journal.write_text(json.dumps(value))
    with pytest.raises(ManagementError):
        tx.stage([root], journal)
    assert all(p.exists() for p in paths)


def test_atomic_no_replace_does_not_overwrite_racing_destination(tmp_path):
    source, dest = tmp_path / "source", tmp_path / "destination"
    source.write_text("original")
    dest.write_text("new")
    with (
        Snapshot([tmp_path]).open(tmp_path, directory=True) as parent,
        pytest.raises(OSError),
    ):
        tx._rename(parent, source.name, dest.name)
    assert source.read_text() == "original" and dest.read_text() == "new"


def test_existing_journal_and_nested_scope_cannot_be_overwritten(prepared):
    root, paths, journal = prepared
    original = journal.read_bytes()
    snap = Snapshot([root])
    for path in paths:
        tx._tree(snap, path)
    with pytest.raises(OSError):
        tx.prepare(snap, journal, paths, identity={}, fingerprint="fake")
    assert journal.read_bytes() == original
    with pytest.raises(ManagementError):
        tx.prepare(
            Snapshot([root]),
            root / "new.json",
            [paths[0], paths[0] / "metadata.json"],
            identity={},
            fingerprint="fake",
        )


def test_unobserved_scope_cannot_be_promoted_to_ownership_proof(tmp_path, monkeypatch):
    monkeypatch.setenv("LEVI_POOL_HELDOUT", "none")
    path = tmp_path / "episode"
    path.mkdir()
    (path / "metadata.json").write_text("{}")
    with pytest.raises(ManagementError):
        tx.prepare(
            Snapshot([tmp_path]),
            tmp_path / "journal",
            [path],
            identity={},
            fingerprint="fake",
        )
    assert not (tmp_path / "journal").exists() and path.exists()


def test_freeze_added_after_preview_blocks_stage(prepared, monkeypatch):
    root, paths, journal = prepared
    protection = root / "fake-heldout.json"
    protection.write_text(json.dumps({"episodes": [{"path": str(paths[0])}]}))
    monkeypatch.setenv("LEVI_POOL_HELDOUT", str(protection))
    with pytest.raises(ManagementError, match="Frozen test data"):
        tx.stage([root], journal)
    assert all(p.exists() for p in paths)


def test_regular_file_root_cannot_be_staged(tmp_path, monkeypatch):
    monkeypatch.setenv("LEVI_POOL_HELDOUT", "none")
    source = tmp_path / "source"
    source.write_text("AAAA")
    journal = tmp_path / "journal"
    snapshot = Snapshot([tmp_path])
    tx._tree(snapshot, source)
    with pytest.raises(ManagementError):
        tx.prepare(snapshot, journal, [source], identity={}, fingerprint="fake")
    assert source.read_text() == "AAAA" and not journal.exists()


def test_legacy_file_root_journal_rejects_ctime_bypass(tmp_path):
    transaction = "a" * 32
    source = tmp_path / "source"
    backup = tmp_path / f".levi-session-delete-{transaction}-0"
    backup.write_text("AAAA")
    old = backup.stat()
    journal = tmp_path / "journal"
    journal.write_text(
        json.dumps(
            {
                "schema": tx.SCHEMA,
                "id": transaction,
                "identity": {},
                "fingerprint": "fake",
                "phase": "staged",
                "entries": [
                    {
                        "source": str(source),
                        "backup": str(backup),
                        "tree": {".": stamp(old)},
                    }
                ],
            }
        )
    )
    backup.write_text("BBBB")
    os.utime(backup, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert backup.stat().st_ctime_ns != old.st_ctime_ns
    for operation in (tx.stage, tx.rollback):
        with pytest.raises(ManagementError):
            operation([tmp_path], journal)
    assert not source.exists() and backup.read_text() == "BBBB"
    assert json.loads(journal.read_text())["phase"] == "staged"


def test_backup_rebind_at_rename_is_quarantined_not_restored(prepared, monkeypatch):
    root, paths, journal = prepared
    value = tx.stage([root], journal)
    row = value["entries"][-1]
    backup = Path(row["backup"])
    original = root / "original-backup"
    rename = tx._rename

    def rebound(parent, source, target):
        if source == backup.name:
            backup.rename(original)
            backup.mkdir()
            (backup / "metadata.json").write_text("foreign")
        return rename(parent, source, target)

    monkeypatch.setattr(tx, "_rename", rebound)
    with pytest.raises(ManagementError):
        tx.rollback([root], journal)
    failed = json.loads(journal.read_text())
    assert failed["phase"] == "recovery_required"
    assert not paths[-1].exists()
    assert (
        Path(failed["entries"][-1]["quarantine"]).joinpath("metadata.json").read_text()
        == "foreign"
    )
    assert original.joinpath("metadata.json").read_text() != "foreign"
    for operation in (tx.stage, tx.rollback):
        with pytest.raises(ManagementError):
            operation([root], journal)


def test_replacement_after_restore_preserves_new_writer_node(prepared, monkeypatch):
    root, paths, journal = prepared
    value = tx.stage([root], journal)
    backup = Path(value["entries"][-1]["backup"])
    restored = root / "original-restored"
    rename = tx._rename

    def replaced(parent, source, target):
        moved = rename(parent, source, target)
        if source == backup.name:
            paths[-1].rename(restored)
            paths[-1].mkdir()
            paths[-1].joinpath("new-writer").write_text("new")
        return moved

    monkeypatch.setattr(tx, "_rename", replaced)
    with pytest.raises(ManagementError):
        tx.rollback([root], journal)
    assert paths[-1].joinpath("new-writer").read_text() == "new"
    assert restored.joinpath("metadata.json").exists()
    failed = json.loads(journal.read_text())
    assert (
        failed["phase"] == "recovery_required"
        and "quarantine" not in failed["entries"][-1]
    )


@pytest.mark.parametrize(
    "operation,change",
    [
        ("stage", "source_rebuilt"),
        ("stage", "backup_edited"),
        ("rollback", "restored_edited"),
    ],
)
def test_final_batch_recheck_does_not_complete_partial_changed_moves(
    prepared, monkeypatch, operation, change
):
    root, paths, journal = prepared
    if operation == "rollback":
        tx.stage([root], journal)
    value = json.loads(journal.read_text())
    rows = value["entries"]
    moved = tx._moved
    calls = []

    def changed(*args):
        moved(*args)
        calls.append(True)
        if len(calls) != 2:
            return
        if change == "source_rebuilt":
            paths[0].mkdir()
            paths[0].joinpath("new-writer").write_text("new")
        else:
            target = Path(rows[0]["backup"]) if change == "backup_edited" else paths[-1]
            target.joinpath("metadata.json").write_text("changed")

    monkeypatch.setattr(tx, "_moved", changed)
    with pytest.raises(ManagementError):
        getattr(tx, operation)([root], journal)
    assert json.loads(journal.read_text())["phase"] == "recovery_required"
    if change == "source_rebuilt":
        assert paths[0].joinpath("new-writer").read_text() == "new"
        assert Path(rows[0]["backup"]).joinpath("metadata.json").exists()
    elif change == "backup_edited":
        assert (
            Path(rows[0]["backup"]).joinpath("metadata.json").read_text() == "changed"
        )
    else:
        assert paths[-1].joinpath("metadata.json").read_text() == "changed"


def test_failure_after_partial_restore_keeps_both_original_nodes(prepared, monkeypatch):
    root, paths, journal = prepared
    value = tx.stage([root], journal)
    moved = tx._moved
    calls = []

    def fail(*args):
        calls.append(True)
        if len(calls) == 2:
            raise OSError("fake failure before second restore")
        return moved(*args)

    monkeypatch.setattr(tx, "_moved", fail)
    with pytest.raises(OSError):
        tx.rollback([root], journal)
    assert json.loads(journal.read_text())["phase"] == "rolling_back"
    assert paths[-1].joinpath("metadata.json").exists()
    assert Path(value["entries"][0]["backup"]).joinpath("metadata.json").exists()
    monkeypatch.setattr(tx, "_moved", moved)
    assert tx.rollback([root], journal)["phase"] == "rolled_back"
