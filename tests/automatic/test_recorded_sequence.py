"""Historical files form a time series, never feedback for a changed action."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest

from levi.automatic import policy_replay as replay
from levi.automatic import recorded_sequence as sequence
from levi.automatic.recorded_providers import RecordedMeasurementProvider


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def manifest_doc(samples):
    return {
        "schema": "levi.reset_policy.samples.v1",
        "samples": samples,
        "physical_execution": False,
        "closed_loop": False,
    }


@pytest.fixture
def recording(tmp_path, monkeypatch):
    """Real parser/hash/CSV path with tiny, explicitly synthetic video timing."""
    source = tmp_path / "source"
    source.mkdir()
    metadata = {
        "policy": {
            "config": "reset_r1_pi05",
            "checkpoint_dir": "reset_r1_step20000",
            "server_metadata": {
                "artifact": "reset_r1_step20000",
                "checkpoint_step": 20000,
                "gripper_convention": "1.0=open, 0.0=closed, commanded not measured",
                "rx_output_branch": "continuous",
                "trained_prompts": [],
            },
        },
        "gripper_control": {"stroke_m": 0.08},
        "frame_count": 6,
        "task_description": "Reset: fixture",
        "cameras": {"wrist": {"serial": "fixture"}},
    }
    (source / ".complete").touch()
    (source / "metadata.json").write_text(json.dumps(metadata))
    tables = {
        name: []
        for name in (
            "frames.csv",
            "gripper_state.csv",
            "end_effector_pose.csv",
            "robot_joint_states.csv",
        )
    }
    for index in range(6):
        common = {
            "frame_index": index + 1,
            "timestamp_sec": 100 + index * 0.1 + (7.644 if index >= 4 else 0),
        }
        tables["frames.csv"].append(
            {
                **common,
                "wrist_video": "wrist_camera.mp4",
                "side_video": "side_camera.mp4",
            }
        )
        tables["gripper_state.csv"].append(
            {
                **common,
                "gripper_width": 0.08 if index == 0 else 0.03,
                "last_gripper_command": "open" if index == 0 else "close",
                "commanded_width_m": 0.08 if index == 0 else 0.0,
            }
        )
        tables["end_effector_pose.csv"].append(
            {
                **common,
                "px": 0.3,
                "py": 0.1,
                "pz": 0.2,
                "qx": 1,
                "qy": 0,
                "qz": 0,
                "qw": 0,
            }
        )
        tables["robot_joint_states.csv"].append(
            {**common, "joint_1_pos": 0.0, "joint_1_eff": "nan"}
        )
    for name, rows in tables.items():
        write_csv(source / name, rows)
    for name in ("side_camera.mp4", "wrist_camera.mp4", "events.csv"):
        (source / name).write_bytes(b"explicit-fixture-only")
    npz = tmp_path / "sample.npz"
    data = replay.read_episode(source, frames=[1])
    state = replay._state7(data, 0)
    image = np.zeros((3, 4, 3), dtype=np.uint8)
    wrist_image = np.full((3, 4, 3), 32, dtype=np.uint8)
    np.savez_compressed(npz, state7=state, image=image, wrist_image=wrist_image)
    sample = {
        "sample_id": "fixture-f1",
        "source": str(source),
        "frame_index": 1,
        "npz_path": str(npz),
        "npz_sha256": replay.sha256(npz),
        "source_hashes": {
            name: replay.sha256(source / name) for name in replay.SOURCE_FILES
        },
        "prompt": "Reset: fixture",
        "prompt_in_training": data["summary"]["prompt_in_training"],
        "recorded_wall_time_s": 100.0,
        "measured_gripper_width_m": 0.08,
        "csv_row_index_zero_based": 0,
        "state7": replay._state7(data, 0).tolist(),
    }
    manifest = tmp_path / "samples.json"
    manifest.write_text(json.dumps(manifest_doc([sample])))
    monkeypatch.setattr(
        sequence,
        "_video_timing",
        lambda path, count: [
            {
                "video_frame_index_zero_based": i,
                "decoder_pts_s": i / 10,
                "container_fps": 10.0,
                **sequence._rgb_binding(
                    image if path.name == "side_camera.mp4" else wrist_image
                ),
            }
            for i in range(count)
        ],
    )
    return manifest, source, sample


def predictions(tmp_path, sample, seeds=(17, 29)):
    path = tmp_path / "predictions.json"
    path.write_text(
        json.dumps(
            {
                "schema": "levi.reset_policy.predictions.v1",
                "checkpoint": "/fixture/reset_r1_step20000",
                "physical_execution": False,
                "closed_loop": False,
                "records": [
                    {
                        "sample_id": sample["sample_id"],
                        "seed": seed,
                        "source_sample": sample,
                        "prompt": sample["prompt"],
                        "effective_prompt": replay.normalized_prompt(sample["prompt"]),
                        "prompt_seen_in_training": False,
                        "actions": [[0.3, 0.1, 0.2, 3.14, 0, 0, 0.0]] * 10,
                    }
                    for seed in seeds
                ],
            }
        )
    )
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "levi.reset_policy.manifest.v1",
                "status": "completed",
                "physical_execution": False,
                "closed_loop": False,
                "weights_modified": False,
                "checkpoint": "/fixture/reset_r1_step20000",
                "seeds": list(seeds),
                "sample_manifest": str(tmp_path / "samples.json"),
                "sample_manifest_sha256": replay.sha256(tmp_path / "samples.json"),
                "trained_prompts": ["Reset: another fixture"],
            }
        )
    )
    return path


def test_complete_measured_sequence_preserves_unknown_and_isolates_clock_gap(recording):
    manifest, source, sample = recording
    report = sequence.build_recorded_sequence(manifest)
    ep = report["episodes"][0]
    assert report["coverage"]["frame_count"] == 6
    assert ep["coverage"]["segment_count"] == 2
    assert ep["gaps"][0]["duration_s"] == pytest.approx(7.744)
    assert ep["gaps"][0]["cross_gap_evidence_allowed"] is False
    assert all(
        frame["missing_facts"] == list(sequence.gate.FACT_NAMES)
        for frame in ep["frames"]
    )
    assert [
        frame["measurements"]["measured_gripper_width_m"] for frame in ep["frames"]
    ] == [0.08] + [0.03] * 5
    assert (
        ep["target_object_id"]
        is ep["calibration_version"]
        is ep["policy_epoch"]
        is None
    )
    assert all(frame["context"]["policy_epoch"] is None for frame in ep["frames"])
    assert ep["frames"][0]["npz_pixels_match_decoded_source"] is True
    assert ep["frames"][0]["npz_image_bindings"]["side"] == sequence._rgb_binding(
        np.zeros((3, 4, 3), dtype=np.uint8)
    )
    steps = ep["sequence_audits"][0]["steps"]
    assert steps[1]["state_before"] == steps[0]["state_after"]
    assert steps[4]["state_before"]["after_seq"] == 0
    assert steps[4]["gap_resets_evidence_state"] is True
    assert steps[4]["state_before"]["run_id"] != steps[3]["state_after"]["run_id"]
    assert (
        report["provenance"]["input_sha256"][str(source / "gripper_state.csv")]
        == sample["source_hashes"]["gripper_state.csv"]
    )
    assert report["physical_execution"] is report["closed_loop"] is False
    assert report["recorded_evidence_independently_verified"] is False
    json.dumps(report, allow_nan=False)


def test_chunks_are_bound_to_saved_observation_not_following_frames(
    recording, tmp_path
):
    manifest, _, sample = recording
    report = sequence.build_recorded_sequence(
        manifest, predictions=predictions(tmp_path, sample)
    )
    traces = report["episodes"][0]["sequence_audits"]
    assert [trace["seed"] for trace in traces] == [17, 29]
    for trace in traces:
        steps = trace["steps"]
        assert len(steps[0]["decisions"]) == 10
        assert all(
            item["reason"] == "empty_not_verified" for item in steps[0]["decisions"]
        )
        assert all(
            step["raw_chunk"] is None and not step["decisions"] for step in steps[1:]
        )
        assert all(step["phase_feedback_consumed"] is False for step in steps)
        assert steps[1]["state_before"] == steps[0]["state_after"]


def test_new_request_diverges_from_history_and_cannot_consume_feedback(
    recording, tmp_path
):
    manifest, _, sample = recording
    sample.update(target_object_id="declared-fixture-object", policy_epoch=4)
    manifest.write_text(json.dumps(manifest_doc([sample])))
    proof = tmp_path / "review.json"
    proof.write_text('{"fixture_only":true}')

    class ClaimedReview(RecordedMeasurementProvider):
        proof_root = tmp_path

        def provide(self, frame, *, episode):
            bundle = super().provide(frame, episode=episode)
            item = next(
                item for item in bundle["facts"] if item["fact"] == "empty_verified"
            )
            item.update(
                value=True,
                review_claimed=True,
                proof_bindings=[
                    {"path": "review.json", "sha256": replay.sha256(proof)}
                ],
            )
            return bundle

    report = sequence.build_recorded_sequence(
        manifest, predictions=predictions(tmp_path, sample), provider=ClaimedReview()
    )
    for trace in report["episodes"][0]["sequence_audits"]:
        steps = trace["steps"]
        assert steps[0]["decisions"][0]["required_skill"] == "open_gripper"
        assert steps[1]["status"] == "divergence"
        assert steps[1]["state_after"]["phase"] == "open"
        assert not steps[1]["decisions"]
        assert steps[1]["counterfactual_feedback_allowed"] is False
        assert steps[2]["status"] == "divergence"
    assert report["recorded_evidence_independently_verified"] is False


@pytest.mark.parametrize(
    "kind", ["csv", "npz", "clock", "selected_time", "prediction_source"]
)
def test_changed_or_misaligned_inputs_fail_closed(recording, tmp_path, kind):
    manifest, source, sample = recording
    prediction_path = None
    if kind == "csv":
        (source / "gripper_state.csv").write_text("changed")
    elif kind == "npz":
        Path(sample["npz_path"]).write_bytes(b"changed")
    elif kind == "clock":
        path = source / "end_effector_pose.csv"
        with path.open() as stream:
            rows = list(csv.DictReader(stream))
        rows[1]["timestamp_sec"] = "100.15"
        write_csv(path, rows)
        sample["source_hashes"][path.name] = replay.sha256(path)
        manifest.write_text(json.dumps(manifest_doc([sample])))
    elif kind == "selected_time":
        sample["recorded_wall_time_s"] = 99
        manifest.write_text(json.dumps(manifest_doc([sample])))
    else:
        prediction_path = predictions(tmp_path, {**sample, "npz_sha256": "0" * 64})
    with pytest.raises(ValueError):
        sequence.build_recorded_sequence(manifest, predictions=prediction_path)


def test_source_change_during_provider_call_is_not_published(recording):
    manifest, source, _ = recording

    class ChangingInput(RecordedMeasurementProvider):
        def provide(self, frame, *, episode):
            result = super().provide(frame, episode=episode)
            (source / "events.csv").write_text(
                "fixture deliberately changes after hash check"
            )
            return result

    with pytest.raises(ValueError, match="changed during audit"):
        sequence.build_recorded_sequence(manifest, provider=ChangingInput())


def test_episode_and_observation_identity_do_not_depend_on_manifest_location(
    recording, tmp_path
):
    manifest, _, _ = recording
    relocated = tmp_path / "relocated.json"
    relocated.write_bytes(manifest.read_bytes())
    first = sequence.build_recorded_sequence(manifest)["episodes"][0]
    second = sequence.build_recorded_sequence(relocated)["episodes"][0]
    assert first["episode_id"] == second["episode_id"]
    assert [frame["observation_id"] for frame in first["frames"]] == [
        frame["observation_id"] for frame in second["frames"]
    ]


@pytest.mark.parametrize(
    "change",
    [
        "checkpoint",
        "sample_hash",
        "seeds",
        "missing_prediction",
        "membership",
        "online",
    ],
)
def test_prediction_runtime_binding_and_complete_coverage_are_required(
    recording, tmp_path, change
):
    manifest, _, sample = recording
    path = predictions(tmp_path, sample)
    runtime_path = path.parent / "manifest.json"
    runtime = json.loads(runtime_path.read_text())
    doc = json.loads(path.read_text())
    if change == "checkpoint":
        runtime["checkpoint"] = "/fixture/different"
    elif change == "sample_hash":
        runtime["sample_manifest_sha256"] = "0" * 64
    elif change == "seeds":
        runtime["seeds"].append(31)
    elif change == "missing_prediction":
        doc["records"].pop()
    elif change == "membership":
        doc["records"][0]["prompt_seen_in_training"] = True
    else:
        doc["physical_execution"] = True
    runtime_path.write_text(json.dumps(runtime))
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        sequence.build_recorded_sequence(manifest, predictions=path)


def test_saved_video_decoder_retains_pts_and_rejects_wrong_count(tmp_path):
    import cv2

    path = tmp_path / "saved_fixture.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (32, 24))
    try:
        if not writer.isOpened():
            pytest.skip("saved fixture MP4 encoder unavailable")
        for index in range(4):
            bgr = np.full((24, 32, 3), (index * 30, 20, 200), dtype=np.uint8)
            writer.write(bgr)
    finally:
        writer.release()
    timing = sequence._video_timing(path, 4)
    assert [item["video_frame_index_zero_based"] for item in timing] == [0, 1, 2, 3]
    assert [item["decoder_pts_s"] for item in timing] == pytest.approx(
        [0, 0.1, 0.2, 0.3]
    )
    prepared_images, _ = replay._images(path, list(range(4)), 4)
    for index, rgb in prepared_images.items():
        assert all(
            timing[index][key] == value
            for key, value in sequence._rgb_binding(rgb).items()
        )
        assert (
            timing[index]["pixel_transform"]
            == "opencv_BGR2RGB_original_resolution_no_resize"
        )
    with pytest.raises(ValueError, match="frame count"):
        sequence._video_timing(path, 3)


@pytest.mark.parametrize("change", ["replace_side_pixels", "swap_side_and_wrist"])
def test_rehashed_npz_images_must_match_the_correct_source_camera(recording, change):
    manifest, _, sample = recording
    npz_path = Path(sample["npz_path"])
    with np.load(npz_path, allow_pickle=False) as arrays:
        state, side, wrist = (
            arrays[key].copy() for key in ("state7", "image", "wrist_image")
        )
    if change == "replace_side_pixels":
        side = np.full_like(side, 77)
    else:
        side, wrist = wrist, side
    np.savez_compressed(npz_path, state7=state, image=side, wrist_image=wrist)
    # A valid new archive digest must not bypass the original source pixels.
    sample["npz_sha256"] = replay.sha256(npz_path)
    manifest.write_text(json.dumps(manifest_doc([sample])))
    with pytest.raises(ValueError, match="pixels differ from decoded source frame"):
        sequence.build_recorded_sequence(manifest)


def test_contradictory_provider_claims_are_retained_and_resolved_missing(
    recording, tmp_path
):
    manifest, _, sample = recording
    sample.update(target_object_id="declared-fixture-object", policy_epoch=4)
    manifest.write_text(json.dumps(manifest_doc([sample])))
    proof = tmp_path / "contradictory-review.json"
    proof.write_text('{"fixture_only":true}')

    class ContradictoryReview(RecordedMeasurementProvider):
        proof_root = tmp_path

        def provide(self, frame, *, episode):
            bundle = super().provide(frame, episode=episode)
            for item in bundle["facts"]:
                if item["fact"] in {"open_measured", "closed_measured"}:
                    item.update(
                        value=True,
                        review_claimed=True,
                        proof_bindings=[
                            {"path": proof.name, "sha256": replay.sha256(proof)}
                        ],
                    )
            return bundle

    report = sequence.build_recorded_sequence(manifest, provider=ContradictoryReview())
    for frame in report["episodes"][0]["frames"]:
        assert frame["claimed_facts"]["open_measured"] is True
        assert frame["claimed_facts"]["closed_measured"] is True
        assert all(value is None for value in frame["resolved_facts"].values())
        assert "contradictory_gripper_evidence" in frame["fact_resolution_errors"]
        assert frame["missing_facts"] == list(sequence.gate.FACT_NAMES)
    assert report["recorded_evidence_independently_verified"] is False
