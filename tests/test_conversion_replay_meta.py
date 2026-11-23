"""What a conversion or browsing view declares for the 3D replay
(``meta/levi_replay.json``, ``levi/conversion/replay_meta.py``).

The synthetic capture of ``test_conversion_joints`` (12 frames, one camera),
with ``metadata.json`` the way the policy rollout client writes it: the
end-effector frame under ``policy.server_metadata.ee_frame`` and a per-demo
``safety`` block. Nothing real is read or written.
"""

import json
import math
import re
from pathlib import Path

from test_conversion_joints import ROOT, build_capture, options, read_json

from levi.conversion import replay_meta
from levi.conversion.engine import execute

SAFETY = {
    "min_z": 0.025,
    "max_xy": 0.85,
    "max_step_m": 0.1,
    "max_step_rad": 0.35,
    "rx_range": [1.5, 4.03],
    "ry_range": [-0.74, 0.96],
    "rz_range": [-2.44, 0.77],
    "binarize_gripper": True,
    "note": "Poses are commanded and recorded in the Desk 'Franka Hand' TCP frame.",
}


def declare(demo: Path, **meta):
    path = demo / "metadata.json"
    current = json.loads(path.read_text()) if path.is_file() else {}
    path.write_text(json.dumps({**current, **meta}))


def rollout(frame="franka_hand_tcp", safety=SAFETY):
    meta = {"policy": {"server_metadata": {"ee_frame": frame}}} if frame else {}
    if safety is not None:
        meta["safety"] = safety
    return meta


def test_a_conversion_carries_the_declared_frame_and_safety(tmp_path):
    capture = build_capture(
        tmp_path / "capture", demos=("demo_001", "demo_002", "demo_003")
    )
    task = capture / "task"
    declare(task / "demo_001", **rollout())
    declare(task / "demo_002", **rollout(safety={**SAFETY, "min_z": 0.05}))
    # A teleoperation demo declares neither: nothing is inferred for it.
    result = execute("pipeline", capture, tmp_path / "out", options())
    record = read_json(Path(result["dataset_path"]) / replay_meta.FILE)
    assert record["schema"] == "levi.replay.v1"
    assert record["pose_features"] == ["observation.state", "action"]
    assert record["gripper"] == {
        "features": ["observation.state", "action"],
        "name": "gripper",
        "meaning": "command",
        "open": 1.0,
        "closed": 0.0,
    }
    assert record["ee_frames"] == {
        "franka_hand_tcp": {
            "parent": "fr3_link8",
            "xyz": [0.0, 0.0, 0.1034],
            "rpy": [0.0, 0.0, -math.pi / 4],
        }
    }
    # Distinct blocks once; episodes in output order (demo_001 is episode 0).
    assert record["safety"] == [SAFETY, {**SAFETY, "min_z": 0.05}]
    assert record["episodes"] == {
        "0": {"ee_frame": "franka_hand_tcp", "safety": 0},
        "1": {"ee_frame": "franka_hand_tcp", "safety": 1},
    }


def test_a_browsing_view_carries_them_too(tmp_path):
    capture = build_capture(tmp_path / "capture")
    declare(capture / "task/demo_001", **rollout())
    view = Path(execute("view", capture, tmp_path / "view", options())["dataset_path"])
    record = read_json(view / replay_meta.FILE)
    assert record["episodes"] == {"0": {"ee_frame": "franka_hand_tcp", "safety": 0}}
    assert "franka_hand_tcp" in record["ee_frames"]


def test_nothing_declared_writes_a_file_that_declares_nothing(tmp_path):
    capture = build_capture(tmp_path / "capture", video=True)
    result = execute("pipeline", capture, tmp_path / "out", options())
    record = read_json(Path(result["dataset_path"]) / replay_meta.FILE)
    assert record["episodes"] == {} and record["ee_frames"] == {}
    assert record["safety"] == []
    # the gripper is still LEVI's command, declared for the whole dataset
    assert record["gripper"]["meaning"] == "command"


def test_an_unknown_frame_is_kept_as_a_name_without_a_transform(tmp_path):
    demo = tmp_path / "demo"
    demo.mkdir()
    declare(demo, **rollout(frame="robotiq_fingertip_guess", safety=None))
    found = replay_meta.read_demo(demo)
    assert found == {"ee_frame": "robotiq_fingertip_guess", "safety": None}
    record = replay_meta.record([found])
    assert record["episodes"] == {"0": {"ee_frame": "robotiq_fingertip_guess"}}
    assert record["ee_frames"] == {}


def test_the_frame_is_read_where_the_policy_server_declares_it(tmp_path):
    # The key the training pool's embodiment rules read too; nothing else.
    demo = tmp_path / "demo"
    demo.mkdir()
    declare(demo, ee_frame="franka_hand_tcp", safety=None)
    assert replay_meta.read_demo(demo)["ee_frame"] is None
    declare(demo, **rollout(frame="  franka_hand_tcp "))
    assert replay_meta.read_demo(demo)["ee_frame"] == "franka_hand_tcp"
    declare(demo, policy={"server_metadata": {"ee_frame": 3}})
    assert replay_meta.read_demo(demo)["ee_frame"] is None


def test_malformed_safety_entries_are_left_out_not_repaired(tmp_path):
    block = {
        "min_z": "0.02",  # a string, not a number
        "max_xy": 0.85,
        "rx_range": [4.0, 1.5],  # reversed
        "ry_range": [-0.7, float("nan")],
        "rz_range": [-2.4, 0.8],
        "binarize_gripper": "yes",
        "note": "  ",
    }
    assert replay_meta.safety({"safety": block}) == {
        "max_xy": 0.85,
        "rz_range": [-2.4, 0.8],
    }
    assert replay_meta.safety({"safety": {"min_z": None}}) is None
    assert replay_meta.safety({"safety": [1, 2]}) is None
    assert replay_meta.safety({}) is None
    # no metadata.json, or one that does not parse: nothing declared
    assert replay_meta.read_demo(Path("/nonexistent")) == {
        "ee_frame": None,
        "safety": None,
    }


def test_the_viewer_reads_the_file_the_writer_names():
    """``src/lib/replay/declarations.ts`` reads this file: same path and schema,
    the same flange frame, and the transform the viewer's FK is checked with."""
    source = (ROOT / "src/lib/replay/declarations.ts").read_text()

    def constant(name):
        found = re.search(rf'export const {name} = "([^"]+)";', source)
        assert found, f"{name} not found in declarations.ts: update this test"
        return found[1]

    assert constant("REPLAY_META_FILE") == replay_meta.FILE
    assert constant("REPLAY_META_SCHEMA") == replay_meta.SCHEMA
    kinematics = (ROOT / "src/lib/robot-studio/fr3-kinematics.ts").read_text()
    flange = re.search(r'FR3_FLANGE_FRAME = "([^"]+)"', kinematics)
    assert flange and all(
        frame["parent"] == flange[1] for frame in replay_meta.EE_FRAMES.values()
    )


def test_free_text_from_the_capture_is_bounded():
    # a frame name is a short identifier; anything else is not one
    for name in ("x" * 65, "franka hand tcp", "tcp\nrx", "<b>tcp</b>"):
        meta = {"policy": {"server_metadata": {"ee_frame": name}}}
        assert replay_meta.ee_frame(meta) is None, name
    assert (
        replay_meta.ee_frame({"policy": {"server_metadata": {"ee_frame": "x" * 64}}})
        == "x" * 64
    )
    # the client's note is kept, shortened
    long = "Poses are recorded in the Desk TCP frame. " * 40
    note = replay_meta.safety({"safety": {"min_z": 0.02, "note": long}})["note"]
    assert len(note) == replay_meta.NOTE_MAX and note.endswith("…")
    assert note.startswith("Poses are recorded in the Desk TCP frame.")
    short = replay_meta.safety({"safety": {"min_z": 0.02, "note": "short"}})
    assert short["note"] == "short"
