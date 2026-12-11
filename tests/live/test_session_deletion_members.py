"""Derived ownership uses synthetic source state and real local report publisher."""

import hashlib
import json
from pathlib import Path

import pytest
from test_results_live_export import sources

from levi.dataset_management import ManagementError
from levi.evaluation_results import export_live
from levi.live import session_deletion_members as members
from levi.live.session_deletion_io import Snapshot


def scope(root):
    return {
        "root": str(root),
        "group": "model",
        "task_folder": "task",
        "run_id": "run",
        "session_id": "session",
    }


def test_native_indices_require_complete_source_and_unique_mapping(tmp_path):
    identity = scope(tmp_path)
    source = tmp_path / "model/task"
    state = {
        "root": str(tmp_path),
        "group": "model",
        "task_folder": "task",
        "source": str(source),
        "demos": {
            "demo_0000": {"episode_index": 0, "run_id": "run"},
            "demo_0001": {"episode_index": 1, "run_id": "other"},
        },
    }
    assert members.episode_members({"ds": state}, [source / "demo_0000"], identity) == {
        "ds": [0]
    }
    state["demos"]["demo_0001"]["episode_index"] = 0
    with pytest.raises(ManagementError, match="ambiguous"):
        members.episode_members({"ds": state}, [source / "demo_0000"], identity)


def test_alias_follows_recorded_base_and_canonical_capture(tmp_path):
    workspace = tmp_path / "workspace"
    folder = workspace / "outputs/LEVI/workbench"
    folder.mkdir(parents=True)
    capture, view = workspace / "captures/ds", folder / "views/ds"
    catalog = {
        "ds": {"path": str(capture), "view": str(view)},
        "ds--namespace": {"base": "ds", "path": str(capture), "view": str(view)},
    }
    file = folder / "datasets.json"
    file.write_text(json.dumps(catalog))
    state = {"ds": {"capture": str(capture)}}
    actual = members.catalog_members(
        Snapshot([workspace]), workspace, state, {"ds": [0]}
    )
    assert actual["ds--namespace"] == {"base": "ds", "indices": [0]}
    catalog["ds--namespace"]["path"] = str(workspace / "foreign")
    file.write_text(json.dumps(catalog))
    with pytest.raises(ManagementError, match="alias"):
        members.catalog_members(Snapshot([workspace]), workspace, state, {"ds": [0]})


def test_annotations_select_payload_verified_member_and_retain_foreign(tmp_path):
    for ep in [0, 1]:
        (tmp_path / f"episode_{ep:06d}.json").write_text(
            json.dumps({"episode_index": ep, "atoms": []})
        )
    (tmp_path / "outcomes").mkdir()
    (tmp_path / "outcomes/episode_000000.json").write_text(
        '{"episode_index":0,"outcome":"success"}'
    )
    owned, retained = members.annotation_files(Snapshot([tmp_path]), tmp_path, [0])
    assert {Path(x["path"]).name for x in owned} == {"episode_000000.json"}
    assert len(owned) == 2 and any(x["reason"] == "another_episode" for x in retained)
    (tmp_path / "episode_000000.json").write_text('{"episode_index":1,"atoms":[]}')
    with pytest.raises(ManagementError, match="Annotation payload"):
        members.annotation_files(Snapshot([tmp_path]), tmp_path, [0])


@pytest.fixture
def values(tmp_path):
    folder = tmp_path / "values"
    version = folder / "models/value-r1/v/v1"
    version.mkdir(parents=True)
    (version.parent.parent / "head.json").write_text('{"version":"v1"}')
    record = {
        "schema": "levi.recap_value.result.v1",
        "dataset": "ds",
        "model": "value-r1",
        "version": "v1",
        "episode_indices": [0, 1],
        "episodes": 2,
        "frames": 2,
    }
    (version / "result.json").write_text(json.dumps(record))
    (version / "summary.json").write_text(
        json.dumps({"episodes": {"0": {"frames": 1}, "1": {"frames": 1}}})
    )
    for file in [
        "episode-000000.parquet",
        "episode-000001.parquet",
        "advantages.parquet",
    ]:
        (version / file).write_bytes(b"fake parquet member, metadata-only attribution")
    return folder, version, record


def test_value_mixed_version_plans_member_filter_without_whole_library(values):
    folder, version, _ = values
    plan = members.value_versions(
        Snapshot([folder]), folder, "ds", [0], known_indices=[0, 1]
    )
    assert plan[0]["remove_indices"] == [0] and plan[0]["retain_indices"] == [1]
    assert plan[0]["episode_files"] == [str(version / "episode-000000.parquet")]
    assert plan[0]["shared_table"] == str(version / "advantages.parquet")
    assert plan[0]["requires_member_filter"] is True


@pytest.mark.parametrize("change", ["foreign_dataset", "membership", "head", "symlink"])
def test_value_unknown_or_rebound_sources_refused(values, change):
    folder, version, record = values
    if change == "foreign_dataset":
        record["dataset"] = "foreign"
        (version / "result.json").write_text(json.dumps(record))
    elif change == "membership":
        (version / "summary.json").write_text('{"episodes":{"0":{}}}')
    elif change == "head":
        (version.parent.parent / "head.json").write_text('{"version":"unknown"}')
    else:
        (version / "episode-000000.parquet").unlink()
        (version / "episode-000000.parquet").symlink_to(
            version / "episode-000001.parquet"
        )
    with pytest.raises(ManagementError):
        members.value_versions(
            Snapshot([folder]), folder, "ds", [0], known_indices=[0, 1]
        )


@pytest.fixture
def published(tmp_path):
    args = sources(tmp_path)
    state_file = args["live_dir"] / "datasets/dataset-a.json"
    state = json.loads(state_file.read_text())
    state["demos"]["demo_0000"]["episode_index"] = 0
    state_file.write_text(json.dumps(state))
    demo = args["rollout_root"] / "model-a/task-a/demo_0000"
    demo.mkdir()
    (demo / "metadata.json").write_text(
        '{"eval":{"run_id":"run-a","session_id":"session-a"}}'
    )
    row = export_live(**args)
    identity = {
        "root": str(args["rollout_root"]),
        "group": "model-a",
        "task_folder": "task-a",
        "run_id": "run-a",
        "session_id": "session-a",
    }
    return args, state, row, identity


def reports(args, state, identity):
    snap = Snapshot([args["rollout_root"], args["root"], args["live_dir"]])
    return members.report_versions(
        snap,
        args["root"],
        identity,
        {"dataset-a": state},
        {"demo_0000"},
        live_dir=args["live_dir"],
    )


def test_real_publisher_hash_verified_exact_session_report(published):
    args, state, row, identity = published
    plan = reports(args, state, identity)
    assert plan[0]["path"] == row["report"]["directory"]
    assert plan[0]["requires_reference_update"] is True


@pytest.mark.parametrize(
    "change", ["artifact", "source", "canonical_revision", "foreign_record"]
)
def test_report_hash_source_or_membership_mismatch_blocks(published, change):
    args, state, row, identity = published
    folder = Path(row["report"]["directory"])
    if change == "artifact":
        (folder / "figures/success.svg").write_text("modified")
    elif change == "canonical_revision":
        args["session_file"].write_text(args["session_file"].read_text() + " ")
    elif change == "foreign_record":
        state["demos"]["demo_0000"]["run_id"] = "other-run"
    else:
        manifest = json.loads((folder / "manifest.json").read_text())
        manifest["source"]["rollout_directory"] = str(args["rollout_root"] / "foreign")
        raw = (
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        replacement = folder.with_name(hashlib.sha256(raw).hexdigest())
        folder.rename(replacement)
        (replacement / "manifest.json").write_bytes(raw)
    with pytest.raises(ManagementError):
        reports(args, state, identity)


def test_foreign_root_same_demo_name_is_not_source_proof(tmp_path):
    identity = scope(tmp_path)
    source = tmp_path / "model/task"
    state = {
        "root": str(tmp_path),
        "group": "model",
        "task_folder": "task",
        "source": str(source),
        "demos": {"demo_0000": {"episode_index": 0, "run_id": "run"}},
    }
    with pytest.raises(ManagementError, match="complete source"):
        members.episode_members(
            {"ds": state}, [tmp_path / "foreign/demo_0000"], identity
        )


def test_value_foreign_unknown_shared_index_is_rejected(values):
    folder, _, _ = values
    with pytest.raises(ManagementError, match="unverified native"):
        members.value_versions(Snapshot([folder]), folder, "ds", [0], known_indices=[0])


def test_report_extra_file_or_canonical_capture_rebind_is_rejected(published):
    args, state, row, identity = published
    folder = Path(row["report"]["directory"])
    (folder / "extra-private-file").write_text("new")
    with pytest.raises(ManagementError, match="directory membership"):
        reports(args, state, identity)
    (folder / "extra-private-file").unlink()
    demo = args["rollout_root"] / "model-a/task-a/demo_0000"
    (demo / "metadata.json").write_text(
        '{"eval":{"run_id":"foreign","session_id":"session-a"}}'
    )
    with pytest.raises(ManagementError, match="capture identity"):
        reports(args, state, identity)
