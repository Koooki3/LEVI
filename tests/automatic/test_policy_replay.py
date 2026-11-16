"""Saved-source contracts; synthetic files are confined to pytest's workspace."""

import csv
import json

import numpy as np
import pytest

from levi.automatic import policy_replay as replay


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def episode(directory, *, count=12):
    directory.mkdir(parents=True)
    (directory / ".complete").touch()
    metadata = {
        "policy": {
            "config": "reset_r1_pi05",
            "checkpoint_dir": "/fixture/reset_r1_step20000",
            "server_metadata": {
                "artifact": "reset_r1_step20000",
                "checkpoint_step": 20000,
                "gripper_convention": "1.0=open, 0.0=closed, commanded not measured",
                "rx_output_branch": "continuous",
                "trained_prompts": ["Reset: known"],
                "prompt_policy": "any",
            },
        },
        "gripper_control": {"stroke_m": 0.08},
        "frame_count": count,
        "task_description": "Reset: unseen",
        "eval": {"operator_outcome": "failure", "run_id": "fixture"},
    }
    (directory / "metadata.json").write_text(json.dumps(metadata))
    frames, poses, grips, joints = [], [], [], []
    for index in range(count):
        common = {"frame_index": index + 1, "timestamp_sec": 100 + index * 0.1}
        frames.append(
            {
                **common,
                "side_video": "side_camera.mp4",
                "wrist_video": "wrist_camera.mp4",
            }
        )
        # Rotation of pi about x; pose fields deliberately use xyzw order.
        poses.append(
            {
                **common,
                "px": 0.3,
                "py": 0.1,
                "pz": 0.2,
                "qx": 1.0,
                "qy": 0.0,
                "qz": 0.0,
                "qw": 0.0,
            }
        )
        grips.append(
            {
                **common,
                "gripper_width": 0.04,
                "last_gripper_command": "open" if index < 2 else "close",
                "commanded_width_m": 0.08 if index < 2 else 0.0,
            }
        )
        joints.append({**common, "joint_1_pos": 0.0})
    for name, rows in (
        ("frames.csv", frames),
        ("end_effector_pose.csv", poses),
        ("gripper_state.csv", grips),
        ("robot_joint_states.csv", joints),
    ):
        write_csv(directory / name, rows)
    for name in ("side_camera.mp4", "wrist_camera.mp4", "events.csv"):
        (directory / name).write_bytes(b"fixture-only")
    return directory


def selection_manifest(path, entries):
    path.write_text(
        json.dumps({"schema": "levi.reset_policy.selection.v1", "episodes": entries})
    )
    return path


def fake_images(path, selected, expected_count):
    return (
        {index: np.full((3, 4, 3), index, dtype=np.uint8) for index in selected},
        {
            index: {
                "video_frame_index_zero_based": index,
                "decoder_pts_s": index / 10,
                "container_fps": 10.0,
            }
            for index in selected
        },
    )


def test_selection_uses_command_transition_not_measured_aperture(tmp_path):
    data = replay.read_episode(episode(tmp_path / "episode"))
    assert data["selected"] == [1, 2, 10]
    assert data["summary"]["first_close_frame_index"] == 3
    assert data["summary"]["close_command_rows"] == 10
    assert data["summary"]["reopen_after_first_close"] is False
    assert data["summary"]["prompt_in_training"] is False
    assert data["summary"]["holding_status"] == "unknown"
    before, after = replay._state7(data, 1), replay._state7(data, 2)
    np.testing.assert_allclose(before, [0.3, 0.1, 0.2, np.pi, 0, 0, 1], atol=1e-6)
    assert after[6] == 0  # Aperture remains 0.04 m / 50%; it is not the model state.


@pytest.mark.parametrize(
    "file", ["end_effector_pose.csv", "gripper_state.csv", "robot_joint_states.csv"]
)
def test_cross_csv_clock_mismatch_is_refused(tmp_path, file):
    path = episode(tmp_path / "episode")
    with (path / file).open() as stream:
        rows = list(csv.DictReader(stream))
    rows[3]["timestamp_sec"] = 100.35
    write_csv(path / file, rows)
    with pytest.raises(ValueError, match="CSV clock mismatch"):
        replay.read_episode(path)


@pytest.mark.parametrize(
    "mutation",
    ["duplicate_index", "duplicate_time", "count", "nonfinite", "unknown_command"],
)
def test_invalid_source_rows_fail_closed(tmp_path, mutation):
    path = episode(tmp_path / "episode")
    with (path / "gripper_state.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    if mutation == "duplicate_index":
        rows[3]["frame_index"] = rows[2]["frame_index"]
    elif mutation == "duplicate_time":
        rows[3]["timestamp_sec"] = rows[2]["timestamp_sec"]
    elif mutation == "count":
        rows.pop()
    elif mutation == "nonfinite":
        rows[3]["gripper_width"] = "nan"
    else:
        rows[3]["last_gripper_command"] = "unknown"
    write_csv(path / "gripper_state.csv", rows)
    with pytest.raises(ValueError):
        replay.read_episode(path)


def test_unsupported_checkpoint_and_invalid_rotation_refused(tmp_path):
    path = episode(tmp_path / "episode")
    data = replay.read_episode(path)
    data["rows"]["end_effector_pose.csv"][0]["qx"] = "0"
    with pytest.raises(ValueError, match="quaternion"):
        replay._state7(data, 0)
    meta = json.loads((path / "metadata.json").read_text())
    meta["policy"]["config"] = "different_model"
    (path / "metadata.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="contract mismatch"):
        replay.read_episode(path)


def test_gimbal_lock_is_refused_instead_of_guessing_a_branch(tmp_path):
    data = replay.read_episode(episode(tmp_path / "episode"))
    row = data["rows"]["end_effector_pose.csv"][0]
    row.update(qx=0, qy=2**-0.5, qz=0, qw=2**-0.5)
    with pytest.raises(ValueError, match="gimbal-lock"):
        replay._state7(data, 0)


def test_preparation_preserves_sources_and_separates_inputs(tmp_path, monkeypatch):
    source = tmp_path / "source"
    for task in replay.TASKS:
        for index in range(5):
            episode(source / task / f"demo_{index:04d}")
    before = {
        str(path): replay.sha256(path) for path in source.rglob("*") if path.is_file()
    }

    def images(path, selected, expected_count):
        assert expected_count == 12
        marker = 12 if path.name == "side_camera.mp4" else 24
        return (
            {
                index: np.full((3, 4, 3), marker + index, dtype=np.uint8)
                for index in selected
            },
            {
                index: {
                    "video_frame_index_zero_based": index,
                    "decoder_pts_s": index / 10,
                    "container_fps": 10.0,
                }
                for index in selected
            },
        )

    monkeypatch.setattr(replay, "_images", images)
    output = tmp_path / "output"
    samples = replay.prepare_samples(output, source_root=source)
    assert len(samples) == 30
    assert [row["sample_id"] for row in samples] == [
        f"{task}__demo_{index:04d}__f{frame:04d}"
        for task in replay.TASKS
        for index in range(5)
        for frame in (2, 3, 11)
    ]
    assert [row["phase"] for row in samples] == [
        "pre_close",
        "first_close",
        "post_close_8",
    ] * 10
    assert all(row["allow_unknown_prompt_required"] for row in samples)
    assert all(row["holding_status"] == "unknown" for row in samples)
    with np.load(samples[1]["npz_path"], allow_pickle=False) as npz:
        assert set(npz.files) == {"image", "wrist_image", "state7"}
        assert npz["image"][0, 0, 0] == 14
        assert npz["wrist_image"][0, 0, 0] == 26
        assert npz["state7"][6] == 0
    manifest = json.loads((output / "samples.json").read_text())
    assert manifest["source_summary"]["protected_inputs_unchanged"] is True
    assert manifest["closed_loop"] is False
    assert manifest["selection"]["mode"].startswith("legacy_")
    assert manifest["selection_coverage"]["selected_sample_count"] == 30
    assert {
        str(path): replay.sha256(path) for path in source.rglob("*") if path.is_file()
    } == before
    with pytest.raises(FileExistsError):
        replay.prepare_samples(output, source_root=source)
    with pytest.raises(ValueError, match="disjoint"):
        replay.prepare_samples(source / "derived", source_root=source)


def test_manifest_selects_arbitrary_tasks_and_no_close_recording(tmp_path, monkeypatch):
    source = tmp_path / "source"
    first = episode(source / "arbitrary_task" / "demo_custom")
    episode(source / "another_task" / "short", count=1)
    metadata_path = first / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    original_prompt = " Reset: known_task\n "
    metadata["task_description"] = original_prompt
    metadata["policy"]["server_metadata"]["trained_prompts"] = ["Reset: known task"]
    metadata_path.write_text(json.dumps(metadata))
    entries = [
        {"path": "arbitrary_task/demo_custom", "frames": [12, 1, 3]},
        {"path": "another_task/short", "frames": [1]},
    ]
    manifest_path = selection_manifest(tmp_path / "selection.json", entries)
    protected = {
        path: replay.sha256(path) for path in source.rglob("*") if path.is_file()
    }
    monkeypatch.setattr(replay, "_images", fake_images)
    output = tmp_path / "output"
    samples = replay.prepare_samples(
        output, source_root=source, selection_manifest=manifest_path
    )
    assert len(samples) == 4
    assert len({row["sample_id"] for row in samples}) == 4
    assert [row["frame_index"] for row in samples] == [12, 1, 3, 1]
    assert all(row["phase"] == "selected_frame" for row in samples)
    assert [row["prompt"] for row in samples[:3]] == [original_prompt] * 3
    assert [row["prompt_in_training"] for row in samples] == [True] * 3 + [False]
    assert samples[0]["commanded_gripper_open_fraction"] == 0
    assert samples[0]["measured_gripper_open_fraction"] == 0.5
    assert samples[1]["commanded_gripper_open_fraction"] == 1
    assert samples[0]["source_hashes"]["metadata.json"] == protected[metadata_path]
    with np.load(samples[0]["npz_path"], allow_pickle=False) as data:
        assert data["state7"][6] == 0
        assert data["image"][0, 0, 0] == 11
    data = json.loads((output / "samples.json").read_text())
    assert data["selection"]["manifest_sha256"] == replay.sha256(manifest_path)
    assert data["selection"]["manifest"]["episodes"] == entries
    coverage = data["selection_coverage"]
    assert coverage["selected_episode_count"] == 2
    assert coverage["selected_task_directory_count"] == 2
    assert coverage["selected_recording_frame_count"] == 13
    assert coverage["seen_prompt_episode_count"] == 1
    assert coverage["unseen_prompt_episode_count"] == 1
    assert coverage["seen_prompt_sample_count"] == 3
    assert coverage["unseen_prompt_sample_count"] == 1
    assert coverage["success_rate"] is None
    assert data["source_summary"]["episodes"][1]["first_close_frame_index"] is None
    assert {path: replay.sha256(path) for path in protected} == protected


@pytest.mark.parametrize(
    "frames",
    [
        [],
        [True],
        [1.0],
        [float("nan")],
        [float("inf")],
        [0],
        [-1],
        [13],
        [1, 1],
        "1",
        None,
        [{"frame": 1}],
    ],
)
def test_manifest_refuses_invalid_frame_selectors_before_writing(tmp_path, frames):
    source = tmp_path / "source"
    episode(source / "task" / "demo")
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": "task/demo", "frames": frames}]
    )
    output = tmp_path / "output"
    with pytest.raises(ValueError):
        replay.prepare_samples(output, source_root=source, selection_manifest=manifest)
    assert not output.exists()


@pytest.mark.parametrize(
    "relative",
    [
        "../outside/demo",
        "/absolute",
        "task/../demo",
        "./task/demo",
        "task//demo",
        "task/demo/",
        "task\\demo",
        "",
    ],
)
def test_manifest_refuses_noncanonical_paths(tmp_path, relative):
    source = tmp_path / "source"
    source.mkdir()
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": relative, "frames": [1]}]
    )
    with pytest.raises(ValueError, match="source-relative"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )


@pytest.mark.parametrize(
    "escape", ["directory", "metadata.json", "side_camera.mp4", ".complete"]
)
def test_manifest_refuses_symlink_escape(tmp_path, escape):
    source = tmp_path / "source"
    directory = episode(source / "task" / "demo")
    if escape == "directory":
        outside = episode(tmp_path / "outside")
        (source / "alias").symlink_to(outside, target_is_directory=True)
        relative = "alias"
    else:
        outside = tmp_path / "outside-file"
        outside.write_bytes((directory / escape).read_bytes())
        (directory / escape).unlink()
        (directory / escape).symlink_to(outside)
        relative = "task/demo"
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": relative, "frames": [1]}]
    )
    with pytest.raises(ValueError, match="escapes source root"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("alias", [False, True])
def test_manifest_refuses_duplicate_episode_identity(tmp_path, alias):
    source = tmp_path / "source"
    directory = episode(source / "task" / "demo")
    if alias:
        (source / "alias").symlink_to(directory, target_is_directory=True)
    entries = [
        {"path": "task/demo", "frames": [1]},
        {"path": "alias" if alias else "task/demo", "frames": [2]},
    ]
    manifest = selection_manifest(tmp_path / "selection.json", entries)
    with pytest.raises(ValueError, match="duplicate episode"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )


@pytest.mark.parametrize("missing", [".complete", *replay.SOURCE_FILES])
def test_manifest_missing_input_fails_before_writing(tmp_path, missing):
    source = tmp_path / "source"
    directory = episode(source / "task" / "demo")
    (directory / missing).unlink()
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": "task/demo", "frames": [1]}]
    )
    with pytest.raises(ValueError, match="missing complete source input"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    "content",
    [
        '{"schema":"levi.reset_policy.selection.v1","episodes":[],"extra":1}',
        '{"schema":"levi.reset_policy.selection.v1","episodes":[]}',
        '{"schema":"wrong","episodes":[{"path":"task/demo","frames":[1]}]}',
        '{"schema":"levi.reset_policy.selection.v1","episodes":[{"path":"task/demo","frames":[1],"extra":1}]}',
        '{"schema":"levi.reset_policy.selection.v1","episodes":[{"path":"task/demo"}]}',
        '{"schema":"levi.reset_policy.selection.v1","episodes":[],"episodes":[]}',
    ],
)
def test_strict_manifest_schema(tmp_path, content):
    manifest = tmp_path / "selection.json"
    manifest.write_text(content)
    with pytest.raises(ValueError):
        replay.prepare_samples(
            tmp_path / "output",
            source_root=tmp_path / "source",
            selection_manifest=manifest,
        )


def test_manifest_refuses_mismatched_clock_before_writing(tmp_path):
    source = tmp_path / "source"
    directory = episode(source / "task" / "demo")
    path = directory / "end_effector_pose.csv"
    with path.open() as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["timestamp_sec"] = "99.9"
    write_csv(path, rows)
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": "task/demo", "frames": [1]}]
    )
    with pytest.raises(ValueError, match="CSV clock mismatch"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )
    assert not (tmp_path / "output").exists()


def test_manifest_mutation_during_extraction_is_refused(tmp_path, monkeypatch):
    source = tmp_path / "source"
    episode(source / "task" / "demo")
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": "task/demo", "frames": [1]}]
    )

    def mutating_images(*args):
        manifest.write_text(manifest.read_text() + "\n")
        return fake_images(*args)

    monkeypatch.setattr(replay, "_images", mutating_images)
    with pytest.raises(ValueError, match="selection manifest changed"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )
    assert not (tmp_path / "output/samples.json").exists()


def test_source_mutation_during_manifest_extraction_is_refused(tmp_path, monkeypatch):
    source = tmp_path / "source"
    directory = episode(source / "task" / "demo")
    manifest = selection_manifest(
        tmp_path / "selection.json", [{"path": "task/demo", "frames": [1]}]
    )

    def mutating_images(*args):
        (directory / "events.csv").write_bytes(b"changed")
        return fake_images(*args)

    monkeypatch.setattr(replay, "_images", mutating_images)
    with pytest.raises(ValueError, match="source changed"):
        replay.prepare_samples(
            tmp_path / "output", source_root=source, selection_manifest=manifest
        )
    assert not (tmp_path / "output/samples.json").exists()


def test_prepare_cli_passes_selection_manifest(tmp_path, monkeypatch):
    from scripts import offline_reset_policy as runner

    calls = []

    def prepare(output, **kwargs):
        calls.append((output, kwargs))
        return []

    monkeypatch.setenv("LEVI_OFFLINE_POLICY_CHILD", "1")
    monkeypatch.setattr(runner, "deny_network", lambda: None)
    monkeypatch.setattr(replay, "prepare_samples", prepare)
    output, source, selection = (
        tmp_path / name for name in ("out", "source", "selection.json")
    )
    assert (
        runner.main(
            [
                "--prepare-only",
                "--output",
                str(output),
                "--source-root",
                str(source),
                "--selection-manifest",
                str(selection),
            ]
        )
        == 0
    )
    assert calls == [(output, {"source_root": source, "selection_manifest": selection})]
    with pytest.raises(SystemExit):
        runner.main(
            ["--infer", "--output", str(output), "--selection-manifest", str(selection)]
        )
    with pytest.raises(SystemExit):
        runner.main(
            [
                "--prepare-only",
                "--output",
                str(output),
                "--source-root",
                str(source),
                "--selection-manifest",
                str(output / "selection.json"),
            ]
        )
    assert len(calls) == 1


def test_actual_saved_video_mapping_is_rgb_and_zero_based(tmp_path):
    import cv2

    path = tmp_path / "saved.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (32, 32))
    assert writer.isOpened(), "local OpenCV must be able to write the test fixture"
    for index in range(12):
        frame = np.zeros((32, 32, 3), np.uint8)
        frame[:] = (index * 10, 20, 100)
        writer.write(frame)
    writer.release()
    images, timing = replay._images(path, [1, 2, 10], 12)
    assert images[10].shape == (32, 32, 3)
    # mp4v is lossy; decoded RGB red is ~100 and blue tracks the frame index.
    np.testing.assert_allclose(images[2][16, 16], [100, 20, 20], atol=8)
    assert timing[2]["video_frame_index_zero_based"] == 2
    with pytest.raises(ValueError, match="frame count mismatch"):
        replay._images(path, [1], 11)


def test_action_summary_is_proposal_description_not_success():
    actions = np.tile([0.3, 0.1, 0.2, np.pi, 0, 0, 0.2], (10, 1))
    summary = replay.summarize_action_chunk(actions, [0.3, 0.1, 0.2, -np.pi, 0, 0, 1])
    assert summary["close_proposal_rows"] == 10
    assert summary["all_rows_propose_close"] is True
    assert summary["holding_status"] == "unknown"
    assert summary["premature_close_ground_truth"] == "unavailable"
    np.testing.assert_allclose(summary["first_rotation_modulo_delta_rad"], [0, 0, 0])
    actions[:, 6] = 0.5
    assert (
        replay.summarize_action_chunk(actions, np.zeros(7))["close_proposal_rows"] == 0
    )
    actions[0, 6] = -0.2
    assert (
        replay.summarize_action_chunk(actions, np.zeros(7))[
            "gripper_outside_unit_interval_rows"
        ]
        == 1
    )


def test_action_summary_refuses_bad_shape_and_nonfinite():
    for actions in [
        np.zeros((7,)),
        np.zeros((2, 8)),
        np.zeros((0, 7)),
        np.full((2, 7), np.nan),
    ]:
        with pytest.raises(ValueError):
            replay.summarize_action_chunk(actions, np.zeros(7))


def test_prediction_identity_is_bound_to_samples():
    samples = [
        {
            "sample_id": "one",
            "phase": "first_close",
            "prompt_in_training": False,
            "state7": [0] * 7,
        }
    ]
    predictions = [{"sample_id": "one", "seed": 3, "actions": np.zeros((10, 7))}]
    result = replay.summarize_policy_outputs(samples, predictions)
    assert result["success_rate"] is None and result["physical_execution"] is False
    with pytest.raises(ValueError, match="repeated"):
        replay.summarize_policy_outputs(samples, predictions * 2)
    with pytest.raises(ValueError, match="unknown"):
        replay.summarize_policy_outputs(
            samples, [{**predictions[0], "sample_id": "other"}]
        )
