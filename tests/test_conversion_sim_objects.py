"""Simulated object poses in a conversion or browsing view (sim_objects.py).

The synthetic capture of ``test_conversion_joints`` (12 frames, one camera)
with a ``sim_object_poses.csv`` and a ``metadata.json`` ``sim`` block the way
SimBench's ``bench_export.py`` (usdcraft ``real_capture_v8``) writes them.
Every pose encodes its source row (``x = 0.1 + 0.01 * row``), so a dropped or
shifted row shows up as a wrong number. Nothing real is read or written.
"""

import json
import math
import re
from pathlib import Path

import pandas as pd
import pytest
from test_conversion_joints import (
    CONFIGS,
    ROOT,
    ROWS,
    build_capture,
    options,
    read_json,
    read_json_lines,
    tree_hashes,
)
from test_view_joints import _signals

from levi.conversion import replay_meta, sim_objects
from levi.conversion.engine import execute

OBJECTS = [
    {
        "name": "purple_eggplant",
        "asset": "tennis_ball_seed113032",
        "role": "task",
        "label": "tennis ball",
        "extents_m": [0.0675, 0.0675, 0.0675],
        "center_offset_m": [0.0, 0.0, 0.03375],
        "extents_known": True,
    },
    {
        "name": "distractor_0",
        "asset": None,
        "role": "distractor",
        "label": "distractor 0",
        "extents_m": [0.05, 0.05, 0.05],
        "center_offset_m": [0.0, 0.0, 0.0],
        "extents_known": False,
    },
]
SIM = {
    "source": "simbench",
    "run": "pi05_xval",
    "bench_version": "c681fc3/s59ec5c7557e4",
    "task": "xv_tennis_white_d0",
    "seed": 36142000,
    "outcome": "timeout",
    "success": False,
    "max_progress": 0.5,
    "objects": OBJECTS,
}
# What a capture without any of this wrote before (and must still write).
PLAIN_KEYS = {"schema", "pose_features", "gripper", "ee_frames", "safety", "episodes"}


def pose_row(name: str, row: int) -> list[float]:
    """Object ``name`` at source row ``row``: x encodes the row, a turn about z
    by 0.1 rad per row (quaternion xyzw), written unnormalised x2."""
    k = 0 if name == "purple_eggplant" else 1
    half = 0.05 * row
    return [
        0.1 + 0.01 * row,
        0.2 * k,
        0.03,
        0.0,
        0.0,
        2 * math.sin(half),
        2 * math.cos(half),
    ]


def add_objects(demo: Path, names=("purple_eggplant", "distractor_0"), sim=SIM):
    rows = [
        [frame, name, *pose_row(name, frame - 1)]
        for frame in range(1, ROWS + 1)
        for name in names
    ]
    pd.DataFrame(rows, columns=sim_objects.COLUMNS).to_csv(
        demo / sim_objects.FILE, index=False
    )
    path = demo / "metadata.json"
    meta = json.loads(path.read_text()) if path.is_file() else {}
    meta["sim"] = sim
    path.write_text(json.dumps(meta))


def sim_capture(root: Path, demos=("demo_001",)) -> Path:
    capture = build_capture(root, joints=False, demos=demos)
    for demo in demos:
        add_objects(capture / "task" / demo)
    return capture


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    root = tmp_path_factory.mktemp("sim_objects")
    capture = sim_capture(root / "capture")
    before = tree_hashes(capture)
    datasets = {
        name: Path(
            execute("pipeline", capture, root / name, options(**plan))["dataset_path"]
        )
        for name, plan in CONFIGS.items()
    }
    assert tree_hashes(capture) == before, "the source capture is read-only"
    return datasets


@pytest.mark.parametrize("plan", CONFIGS)
def test_object_poses_follow_the_retained_rows(converted, plan):
    dataset = converted[plan]
    fps = read_json(dataset / "meta/info.json")["fps"]
    rows = read_json_lines(dataset / "meta/levi_provenance.jsonl")[0][
        "source_positions"
    ]
    side = read_json(dataset / "meta/levi_sim_objects/episode_000000.json")
    assert side["schema"] == "levi.sim_objects.v1"
    assert side["quaternion"] == "xyzw" and side["rows"] == len(rows)
    assert side["timestamp"] == [round(k / fps, 6) for k in range(len(rows))]
    assert list(side["objects"]) == ["purple_eggplant", "distractor_0"]
    for name, track in side["objects"].items():
        assert len(track) == len(rows)
        for kept, pose in zip(rows, track):
            expected = pose_row(name, kept)
            assert pose[:3] == pytest.approx(expected[:3], abs=1e-6)
            # normalised, same rotation, order x, y, z, w
            assert pose[3:] == pytest.approx(
                [0, 0, math.sin(0.05 * kept), math.cos(0.05 * kept)], abs=1e-6
            )
    if plan == "filtered":
        assert 9 not in rows and 10 not in rows  # a non-regular stride


def test_the_declarations_name_the_objects_and_the_simulation(converted):
    record = read_json(converted["retime"] / replay_meta.FILE)
    assert record["sim_objects"] == {
        "file": "meta/levi_sim_objects/episode_{episode_index:06d}.json",
        "schema": "levi.sim_objects.v1",
        "quaternion": "xyzw",
        "frame": "the robot base frame of the pose columns, metres",
        "box": "extents along the object frame's axes, centred at center (object frame)",
    }
    episode = record["episodes"]["0"]
    assert episode["objects"] == [
        {
            "name": "purple_eggplant",
            "label": "tennis ball",
            "role": "task",
            "extents": [0.0675, 0.0675, 0.0675],
            "center": [0.0, 0.0, 0.03375],
            "extents_assumed": False,
        },
        {
            "name": "distractor_0",
            "label": "distractor 0",
            "role": "distractor",
            "extents": [0.05, 0.05, 0.05],
            "center": [0.0, 0.0, 0.0],
            "extents_assumed": True,  # the capture says it does not know the size
        },
    ]
    assert episode["simulation"] == {
        "source": "simbench",
        "run": "pi05_xval",
        "bench_version": "c681fc3/s59ec5c7557e4",
        "task": "xv_tennis_white_d0",
        "outcome": "timeout",
        "seed": 36142000,
        "max_progress": 0.5,
        "success": False,
    }


def test_a_browsing_view_carries_them_too(tmp_path):
    capture = sim_capture(tmp_path / "capture")
    out = Path(execute("view", capture, tmp_path / "view", options())["dataset_path"])
    side = read_json(out / "meta/levi_sim_objects/episode_000000.json")
    assert side["rows"] == ROWS
    record = read_json(out / replay_meta.FILE)
    assert [o["name"] for o in record["episodes"]["0"]["objects"]] == [
        "purple_eggplant",
        "distractor_0",
    ]


def test_a_capture_without_the_file_converts_as_before(tmp_path):
    """No sim_object_poses.csv and no ``sim`` block: no side file and the
    declarations LEVI wrote before (the same keys, nothing per episode)."""
    capture = build_capture(tmp_path / "capture", joints=False)
    for stage in ("pipeline", "view"):
        out = Path(execute(stage, capture, tmp_path / stage, options())["dataset_path"])
        assert not (out / "meta/levi_sim_objects").exists()
        record = read_json(out / replay_meta.FILE)
        assert set(record) == PLAIN_KEYS
        assert record["episodes"] == {}
        assert record == replay_meta.record([{"ee_frame": None, "safety": None}])


def test_a_sim_block_alone_marks_the_episode_without_objects(tmp_path):
    capture = build_capture(tmp_path / "capture", joints=False)
    (capture / "task/demo_001/metadata.json").write_text(
        json.dumps({"sim": {"source": "mujoco_physical_replay", "task": "eggplant"}})
    )
    out = Path(
        execute("pipeline", capture, tmp_path / "out", options())["dataset_path"]
    )
    record = read_json(out / replay_meta.FILE)
    assert record["episodes"] == {
        "0": {"simulation": {"source": "mujoco_physical_replay", "task": "eggplant"}}
    }
    assert "sim_objects" not in record
    assert not (out / "meta/levi_sim_objects").exists()


@pytest.mark.parametrize(
    "damage, reason",
    [
        (lambda f: f.drop(columns=["qw"]), "missing columns"),
        (lambda f: f.iloc[:-1], "11 rows for 12 pose rows"),
        (lambda f: f.assign(tick=f.tick + 100), "no frame_index"),
        (lambda f: f.assign(x=float("nan")), "finite"),
        (lambda f: f.assign(qx=0.0, qy=0.0, qz=0.0, qw=0.0), "zero"),
        (lambda f: f.assign(object="two words"), "short identifier"),
    ],
)
def test_an_unusable_file_never_costs_the_episode(tmp_path, damage, reason):
    capture = sim_capture(tmp_path / "capture", demos=("demo_001", "demo_002"))
    path = capture / "task/demo_002" / sim_objects.FILE
    damage(pd.read_csv(path)).to_csv(path, index=False)
    out = Path(
        execute("pipeline", capture, tmp_path / "out", options())["dataset_path"]
    )
    assert read_json(out / "meta/info.json")["total_episodes"] == 2
    assert (out / "meta/levi_sim_objects/episode_000000.json").is_file()
    assert not (out / "meta/levi_sim_objects/episode_000001.json").exists()
    episode = read_json(out / replay_meta.FILE)["episodes"]["1"]
    assert "objects" not in episode
    assert episode["objects_error"].startswith("sim_object_poses.csv: ")
    assert reason in episode["objects_error"]
    assert episode["simulation"]["task"] == "xv_tennis_white_d0"


def test_declarations_are_read_not_repaired():
    meta = {
        "sim": {
            "objects": [
                {"name": "a", "extents_m": [0.1, 0.1, 0.1], "label": "  cup  "},
                {"name": "b", "extents_m": [0.1, -0.1, 0.1]},  # not a size
                {"name": "c", "extents_m": [0.1, 0.1, 50.0]},  # not metres
                {"name": "two words", "extents_m": [0.1, 0.1, 0.1]},
                {"name": "d", "extents_m": [0.1, 0.1, 0.1], "role": "boss"},
                "not an object",
            ]
        }
    }
    found = sim_objects.declarations(meta)
    assert list(found) == ["a", "b", "c", "d"]
    assert found["a"]["label"] == "cup" and found["a"]["center"] == [0.0, 0.0, 0.0]
    assert found["a"]["extents_assumed"] is False  # no flag: the size is given
    assert found["b"]["extents"] is None and found["b"]["center"] is None
    assert found["c"]["extents"] is None
    assert found["d"]["role"] == "object"
    assert sim_objects.declarations({}) == {}
    assert sim_objects.simulation({}) is None
    assert sim_objects.simulation({"sim": "yes"}) is None
    assert sim_objects.simulation({"sim": {"seed": float("nan"), "x": 1}}) == {}
    long = sim_objects.simulation({"sim": {"run": "r" * 300}})["run"]
    assert len(long) == sim_objects.TEXT_MAX and long.endswith("…")


def test_an_object_without_a_declared_size_is_carried_without_a_box(tmp_path):
    capture = build_capture(tmp_path / "capture", joints=False)
    add_objects(capture / "task/demo_001", sim={**SIM, "objects": OBJECTS[:1]})
    out = Path(
        execute("pipeline", capture, tmp_path / "out", options())["dataset_path"]
    )
    objects = read_json(out / replay_meta.FILE)["episodes"]["0"]["objects"]
    assert objects[1] == {
        "name": "distractor_0",
        "label": "distractor_0",
        "role": "object",
        "extents": None,
        "center": None,
        "extents_assumed": False,
    }
    side = read_json(out / "meta/levi_sim_objects/episode_000000.json")
    assert list(side["objects"]) == ["purple_eggplant", "distractor_0"]


def test_the_annotation_signals_are_byte_identical_with_the_objects(tmp_path):
    with_objects = sim_capture(tmp_path / "with", demos=("demo_001", "demo_002"))
    without = sim_capture(tmp_path / "without", demos=("demo_001", "demo_002"))
    for demo in ("demo_001", "demo_002"):
        (without / "task" / demo / sim_objects.FILE).unlink()
    after = Path(
        execute("view", with_objects, tmp_path / "a", options())["dataset_path"]
    )
    before = Path(execute("view", without, tmp_path / "b", options())["dataset_path"])
    assert (after / "meta/levi_sim_objects/episode_000001.json").is_file()
    assert not (before / "meta/levi_sim_objects").exists()
    lines_after, profile_after = _signals(after)
    lines_before, profile_before = _signals(before)
    assert '"lines": []' not in lines_before  # there is something to compare
    assert lines_after == lines_before and profile_after == profile_before
    # The object poses are no column: info.json and the parquet are unchanged.
    assert read_json(after / "meta/info.json") == read_json(before / "meta/info.json")
    for part in ("data/chunk-000/episode_000000.parquet",):
        assert (after / part).read_bytes() == (before / part).read_bytes()


def test_the_viewer_reads_the_files_the_writer_names():
    """``src/lib/replay/sim-objects.ts`` reads the side files."""
    source = (ROOT / "src/lib/replay/sim-objects.ts").read_text()

    def constant(name):
        found = re.search(rf'export const {name} = "([^"]+)";', source)
        assert found, f"{name} not found in sim-objects.ts: update this test"
        return found[1]

    assert constant("SIM_OBJECTS_SCHEMA") == sim_objects.SCHEMA
    assert constant("SIM_OBJECTS_DIR") + "/episode_{episode_index:06d}.json" == (
        sim_objects.SIDECAR
    )
