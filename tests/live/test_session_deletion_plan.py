"""Only temporary rollout planning; no source deletion or real process action."""

import json
from pathlib import Path

import pytest
import test_live_management

from levi import dataset_management as dm
from levi.live import jsonio, session_deletion, sessions

live = test_live_management.live
session = test_live_management.session


@pytest.fixture
def planned(live, monkeypatch):
    monkeypatch.setenv("LEVI_POOL_HELDOUT", "none")
    monkeypatch.setattr(dm, "assert_idle", lambda *a, **kw: None)
    monkeypatch.setattr(sessions, "_alive", lambda *a: False)
    identity, path, value = session(live, pid=987654)
    identity["run_id"] = "run-1"
    jsonio.write(
        live["source"] / "demo_0000/metadata.json",
        {"eval": {"run_id": "run-1", "session_id": "s-1"}},
    )
    return live, identity, path, value


def test_exact_fake_preview_is_never_apply_permission_and_does_not_delete(planned):
    data, identity, _, _ = planned
    plan = session_deletion.plan(data["config"], identity)
    assert plan["ready_for_deletion"] is False and "confirmation" not in plan
    assert plan["source_candidates"] == [str(data["source"] / "demo_0000")]
    assert plan["files"] == 3 and plan["bytes"] > 0
    assert {x["kind"] for x in plan["retained"]} >= {
        "value",
        "viewer",
        "mirror",
        "published_analysis",
        "analysis_log",
        "canonical_session",
    }
    assert len(plan["blockers"]) == 4
    assert all(Path(p).exists() for p in plan["source_files"])
    assert (
        session_deletion.assert_current(
            data["config"], identity, plan["plan_fingerprint"]
        )
        == plan
    )


@pytest.mark.parametrize("alive", [True, None])
def test_terminal_does_not_bypass_writer_proof(planned, monkeypatch, alive):
    data, identity, _, _ = planned
    monkeypatch.setattr(sessions, "_alive", lambda *a: alive)
    with pytest.raises(dm.ManagementError, match="writer"):
        session_deletion.plan(data["config"], identity)


@pytest.mark.parametrize("field,value", [("run_id", "other"), ("session_id", "other")])
def test_complete_identity_rebound_rejected(planned, field, value):
    data, identity, _, _ = planned
    identity[field] = value
    with pytest.raises(dm.ManagementError):
        session_deletion.plan(data["config"], identity)


def test_other_run_retained_unknown_or_mismatched_ownership_blocks(planned):
    data, identity, _, _ = planned
    path = data["source"] / "demo_0001/metadata.json"
    jsonio.write(path, {"eval": {"run_id": "other-run"}})
    plan = session_deletion.plan(data["config"], identity)
    assert any(r.get("reason") == "another_run" for r in plan["retained"])
    jsonio.write(path, {})
    with pytest.raises(dm.ManagementError, match="unknown"):
        session_deletion.plan(data["config"], identity)
    jsonio.write(path, {"eval": {"run_id": "run-1", "session_id": "other-session"}})
    with pytest.raises(dm.ManagementError, match="does not match"):
        session_deletion.plan(data["config"], identity)


def test_duplicate_run_pointer_and_symlink_rejected(planned):
    data, identity, path, value = planned
    other = path.with_name("other__task.json")
    jsonio.write(other, value)
    with pytest.raises(dm.ManagementError, match="another session pointer"):
        session_deletion.plan(data["config"], identity)
    other.unlink()
    link = data["source"] / "demo_0000/link"
    link.symlink_to(data["source"] / "demo_0000/video.mp4")
    with pytest.raises(dm.ManagementError, match="link"):
        session_deletion.plan(data["config"], identity)


def test_new_source_file_invalidates_planning_fingerprint(planned):
    data, identity, _, _ = planned
    plan = session_deletion.plan(data["config"], identity)
    (data["source"] / "demo_0000/new.file").write_text("new")
    with pytest.raises(dm.ManagementError, match="preview"):
        session_deletion.assert_current(
            data["config"], identity, plan["plan_fingerprint"]
        )


def test_existing_frozen_protection_reused_with_only_fake_manifest(
    planned, monkeypatch, tmp_path
):
    data, identity, _, _ = planned
    heldout = tmp_path / "fake-heldout.json"
    heldout.write_text(
        json.dumps({"episodes": [{"path": str(data["source"] / "demo_0000")}]})
    )
    monkeypatch.setenv("LEVI_POOL_HELDOUT", str(heldout))
    with pytest.raises(dm.ManagementError, match="Frozen test data"):
        session_deletion.plan(data["config"], identity)


def test_idle_gate_and_missing_identity_are_not_bypassed(planned, monkeypatch):
    data, identity, _, _ = planned
    with pytest.raises(dm.ManagementError, match="complete"):
        session_deletion.plan(
            data["config"], {k: v for k, v in identity.items() if k != "run_id"}
        )

    def busy(*a, **kw):
        raise dm.Busy("fake writer busy")

    monkeypatch.setattr(dm, "assert_idle", busy)
    with pytest.raises(dm.Busy, match="fake writer busy"):
        session_deletion.plan(data["config"], identity)


@pytest.mark.parametrize(
    "changes",
    [{"host": "remote-fake-host"}, {"pid": None}, {"pid": True}, {"state": "running"}],
)
def test_missing_or_remote_or_nonterminal_writer_is_unknown(planned, changes):
    data, identity, path, value = planned
    jsonio.write(path, {**value, **changes})
    with pytest.raises(dm.ManagementError):
        session_deletion.plan(data["config"], identity)


def test_pipeline_rebind_and_scan_limit_block(planned, monkeypatch):
    from levi.live import mirror

    data, identity, _, _ = planned
    path = mirror.state_path(data["config"], data["name"])
    original = jsonio.read(path)
    changed = json.loads(json.dumps(original))
    changed["demos"]["demo_0000"]["run_id"] = "foreign-run"
    jsonio.write(path, changed)
    with pytest.raises(dm.ManagementError, match="mirrored episode"):
        session_deletion.plan(data["config"], identity)
    jsonio.write(path, original)
    monkeypatch.setattr(session_deletion, "MAX_FILES", 1)
    with pytest.raises(dm.ManagementError, match="scan limit"):
        session_deletion.plan(data["config"], identity)


def test_pinned_derived_preview_lists_owned_annotation_and_keeps_other_member(planned):
    data, identity, _, _ = planned
    folder = (
        data["config"].workspace / "outputs/LEVI/workbench/annotations" / data["name"]
    )
    folder.mkdir(parents=True)
    jsonio.write(folder / "episode_000000.json", {"episode_index": 0, "atoms": []})
    jsonio.write(folder / "episode_000001.json", {"episode_index": 1, "atoms": []})
    plan = session_deletion.plan(data["config"], identity)
    assert any(
        row["path"] == str(folder / "episode_000000.json")
        for row in plan["derived"]["exclusive"]
    )
    assert any(
        row["path"] == str(folder / "episode_000001.json")
        for row in plan["derived"]["retained"]
    )
    assert plan["ready_for_deletion"] is False
    assert (folder / "episode_000000.json").exists()


def test_preview_byte_budget_includes_initial_and_locked_snapshots(
    planned, monkeypatch
):
    from levi.live import session_deletion_io as io

    data, identity, path, _ = planned
    state = data["config"].live_dir / "datasets" / (data["name"] + ".json")
    metadata = data["source"] / "demo_0000/metadata.json"
    limit = path.stat().st_size + state.stat().st_size + metadata.stat().st_size + 1
    monkeypatch.setattr(io, "MAX_REQUEST_BYTES", limit)
    actual_read, sizes = io.os.read, []

    def track(fd, size):
        block = actual_read(fd, size)
        sizes.append(len(block))
        return block

    monkeypatch.setattr(io.os, "read", track)
    with pytest.raises(dm.ManagementError, match="byte budget"):
        session_deletion.plan(data["config"], identity)
    assert sum(sizes) <= limit


def test_preview_json_structure_budget_includes_both_snapshots(planned, monkeypatch):
    from levi.live import session_deletion_io as io

    data, identity, _, _ = planned
    original = io.Snapshot.json
    first_counts = []

    def tracking(snapshot, *args, **kwargs):
        value = original(snapshot, *args, **kwargs)
        if len(first_counts) < 2:
            first_counts.append(snapshot.budget.values)
        return value

    monkeypatch.setattr(io.Snapshot, "json", tracking)
    session_deletion.plan(data["config"], identity)
    monkeypatch.setattr(io, "MAX_JSON_VALUES", first_counts[-1] + 1)
    with pytest.raises(dm.ManagementError, match="structure budget"):
        session_deletion.plan(data["config"], identity)


def test_derived_budget_exhaustion_is_not_a_partial_success(planned, monkeypatch):
    from levi.live.session_deletion_io import BudgetExceeded

    data, identity, _, _ = planned

    def exhausted(*args, **kwargs):
        raise BudgetExceeded(409, "Deletion JSON byte budget exceeded")

    monkeypatch.setattr(session_deletion.session_deletion_members, "preview", exhausted)
    with pytest.raises(BudgetExceeded):
        session_deletion.plan(data["config"], identity)
