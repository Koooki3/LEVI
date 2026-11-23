"""Measured joint angles in a browsing view (``views.build``).

A view is what the viewer, the annotation agents and SAM3 read for a raw
capture. It carries the capture's measured joint angles as
``observation.joint_positions`` (and says ``franka_fr3``) only when every
episode has usable joints shown to be FR3 joints, never the measured gripper
width, and a joint file never costs the view an episode. The annotation
agents' signals must not change: ``test_the_annotation_signals_*`` compares
them with and without the column, byte for byte.

The synthetic capture of ``test_conversion_joints`` (12 frames, one camera).
"""

import json
from pathlib import Path

import pandas as pd
from test_conversion_joints import (
    OFFSETS,
    ROWS,
    build_capture,
    episode_frame,
    mutate,
    options,
    read_json,
)

from levi.agent import signals
from levi.conversion.engine import execute
from levi.conversion.joint_states import FR3_NAMES, GRIPPER_FEATURE, JOINT_FEATURE
from levi.events import signal_profiles


def view(capture: Path, target: Path, **changes) -> Path:
    return Path(execute("view", capture, target, options(**changes))["dataset_path"])


def test_a_view_of_fr3_joints_carries_the_joint_angles_only(tmp_path):
    capture = build_capture(
        tmp_path / "capture", demos=("demo_001", "demo_002"), names=FR3_NAMES
    )
    out = view(capture, tmp_path / "view")
    info = read_json(out / "meta/info.json")
    assert info["robot_type"] == "franka_fr3"
    assert info["features"][JOINT_FEATURE]["names"] == [
        f"joint_{i}" for i in range(1, 8)
    ]
    assert GRIPPER_FEATURE not in info["features"]
    frame = episode_frame(out)
    assert GRIPPER_FEATURE not in frame.columns
    # every captured row, row for row: a view keeps all frames
    angles = frame[JOINT_FEATURE].tolist()
    assert len(angles) == ROWS
    for row, values in enumerate(angles):
        for joint, value in enumerate(values):
            assert abs(value - (OFFSETS[joint] + 0.01 * row)) < 1e-6
    record = read_json(out / "meta/levi_conversion.json")["joint_positions"]
    assert record["robot_type"] == "franka_fr3"
    assert record["gripper_width"]["exported"] is False
    assert "annotation" in record["gripper_width"]["reason"]
    meta = read_json(out / "meta/levi_view.json")
    assert meta["joint_positions"]["exported"] is True


def test_a_view_without_fr3_evidence_is_what_it_was(tmp_path):
    capture = build_capture(tmp_path / "capture", names=["a1", "a2", "a3"] + ["x"] * 4)
    out = view(capture, tmp_path / "view")
    info = read_json(out / "meta/info.json")
    assert info["robot_type"] == "generic_arm"
    assert JOINT_FEATURE not in info["features"]
    assert JOINT_FEATURE not in episode_frame(out).columns
    reason = read_json(out / "meta/levi_view.json")["joint_positions"]
    assert reason["exported"] is False and "fr3_joint1..7" in reason["reason"]


def test_a_bad_joint_file_never_costs_the_view_an_episode(tmp_path):
    capture = build_capture(
        tmp_path / "capture", demos=("demo_001", "demo_002"), names=FR3_NAMES
    )

    def hole(frame: pd.DataFrame):
        frame.loc[3, "joint_4_pos"] = float("nan")

    mutate(capture / "task/demo_002", hole)
    out = view(capture, tmp_path / "view")
    info = read_json(out / "meta/info.json")
    assert info["total_episodes"] == 2  # both episodes are in the view
    assert JOINT_FEATURE not in info["features"]
    assert info["robot_type"] == "generic_arm"
    meta = read_json(out / "meta/levi_view.json")
    assert meta["joint_positions"]["exported"] is False
    assert "task/demo_002" in meta["joint_positions"]["reason"]
    assert meta["skipped"] == {}


def test_joints_in_only_some_demos_leave_the_view_without_them(tmp_path):
    capture = build_capture(
        tmp_path / "capture", demos=("demo_001", "demo_002"), names=FR3_NAMES
    )
    (capture / "task/demo_002/robot_joint_states.csv").unlink()
    out = view(capture, tmp_path / "view")
    info = read_json(out / "meta/info.json")
    assert info["total_episodes"] == 2
    assert JOINT_FEATURE not in info["features"]
    reason = read_json(out / "meta/levi_view.json")["joint_positions"]["reason"]
    assert "1 of 2" in reason


def test_export_joints_false_keeps_a_view_as_it_was(tmp_path):
    capture = build_capture(tmp_path / "capture", names=FR3_NAMES)
    out = view(capture, tmp_path / "view", export_joints=False)
    info = read_json(out / "meta/info.json")
    assert info["robot_type"] == "generic_arm"
    assert JOINT_FEATURE not in info["features"]


def _signals(dataset: Path):
    info = read_json(dataset / "meta/info.json")
    stats = read_json(dataset / "meta/stats.json")
    out = []
    for part in sorted((dataset / "data").rglob("*.parquet")):
        table = pd.read_parquet(part)
        out.append(signals.summarize(table, info, stats))
    profile = signal_profiles.infer(info).model_dump()
    return json.dumps(out, sort_keys=True), json.dumps(profile, sort_keys=True)


def test_the_annotation_signals_are_byte_identical_with_the_joint_column(tmp_path):
    capture = build_capture(
        tmp_path / "capture", demos=("demo_001", "demo_002"), names=FR3_NAMES
    )
    # Before: the view as it was built before joint angles (no column at all).
    before = view(capture, tmp_path / "before", export_joints=False)
    after = view(capture, tmp_path / "after")
    assert JOINT_FEATURE not in read_json(before / "meta/info.json")["features"]
    assert JOINT_FEATURE in read_json(after / "meta/info.json")["features"]
    lines_before, profile_before = _signals(before)
    lines_after, profile_after = _signals(after)
    assert '"lines": []' not in lines_before  # there is something to compare
    assert lines_after == lines_before
    assert profile_after == profile_before
    # The joint column is a float vector the readers see, and none of its
    # names is a gripper, a position or a rotation.
    columns = signals.vector_columns(read_json(after / "meta/info.json"))
    names = columns[JOINT_FEATURE]
    assert names and not any(
        signals.GRIPPER.search(n) or signals.AXIS.match(n) for n in names
    )
