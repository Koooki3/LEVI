"""What a dataset says about its own poses, for the 3D replay:
``meta/levi_replay.json``.

The episode viewer reads ``info.json`` and the parquet rows; it cannot read a
capture's ``metadata.json``. Two things recorded there change what the replay
may draw, so a conversion or browsing view carries them into this one small
file next to ``info.json`` (the viewer's reader is
``src/lib/replay/declarations.ts``):

- **The end-effector frame** of the pose columns (``x, y, z`` + rotation of
  ``observation.state`` and ``action``): ``policy.server_metadata.ee_frame``,
  as the policy rollout client records the policy server's declaration (the
  training pool's embodiment rules read the same key). A known name is
  written with its transform from the FR3 flange ``fr3_link8``
  (``EE_FRAMES``); an unknown name is kept as a name only. Teleoperation
  captures declare none, and nothing is inferred for them.
- **The safety limits** the client enforced while it recorded the demo
  (``safety``: ``min_z``, ``max_xy``, the ``rx``/``ry``/``rz`` ranges, ...),
  per episode: they change between sessions of one capture.

- **Simulation** (only for a capture that says so): ``metadata.json``
  ``sim`` marks the episode as simulated (run, task, seed, outcome,
  progress), and its objects with their boxes (``sim_objects.py``), whose
  poses are in ``meta/levi_sim_objects/``. A real capture has neither, and its
  file is what it was before these keys existed.

and, for the whole dataset, what the ``gripper`` dimension of
``observation.state`` / ``action`` is: the open = 1 / closed = 0 *command*
LEVI's conversion always writes there (``levi_conversion.json`` says the same
in words). The viewer cannot tell that from ``robot_type`` once a view is
``franka_fr3``.

Read only, never inferred: a demo without a declaration is "not declared",
and a malformed value is left out rather than repaired.
"""

import json
import math
import re
from pathlib import Path

from . import sim_objects

SCHEMA = "levi.replay.v1"
FILE = "meta/levi_replay.json"
# The features whose x, y, z and rotation columns hold the recorded
# end-effector pose (pipeline._names) and so are in the declared frame.
POSE_FEATURES = ["observation.state", "action"]
GRIPPER = {
    "features": ["observation.state", "action"],
    "name": "gripper",
    "meaning": "command",
    "open": 1.0,
    "closed": 0.0,
}
# Frames the viewer can place on the FR3: the fixed transform from the flange
# fr3_link8 (URDF convention: translate by xyz, then rotate by roll, pitch,
# yaw about the fixed X, Y, Z axes).
EE_FRAMES = {
    # Desk's "Franka Hand" end effector: fr3_hand is the flange turned -45
    # degrees about z, and its TCP is 0.1034 m further along z. The rig's
    # recorded poses equal FK(joints) times this transform to well under a
    # millimetre (docs/REPLAY_3D.md, "Which frame a pose is in").
    "franka_hand_tcp": {
        "parent": "fr3_link8",
        "xyz": [0.0, 0.0, 0.1034],
        "rpy": [0.0, 0.0, -math.pi / 4],
    },
}
SAFETY_NUMBERS = ("min_z", "max_xy", "max_step_m", "max_step_rad")
# Free text copied from a capture is bounded: a frame is a short identifier
# (anything else is not a frame name and is left out), and the client's note
# is shortened, so an odd capture cannot blow up a file every page loads.
FRAME_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
NOTE_MAX = 300
SAFETY_RANGES = ("rx_range", "ry_range", "rz_range")


def _metadata(demo: Path) -> dict:
    try:
        meta = json.loads((Path(demo) / "metadata.json").read_text())
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _finite(value) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def ee_frame(meta: dict) -> str | None:
    """The declared end-effector frame name, or None."""
    policy = meta.get("policy")
    server = policy.get("server_metadata") if isinstance(policy, dict) else None
    value = server.get("ee_frame") if isinstance(server, dict) else None
    if not isinstance(value, str) or not FRAME_NAME.fullmatch(value.strip()):
        return None
    return value.strip()


def safety(meta: dict) -> dict | None:
    """The demo's safety block with only well-formed entries, or None."""
    block = meta.get("safety")
    if not isinstance(block, dict):
        return None
    out = {}
    for key in SAFETY_NUMBERS:
        if _finite(block.get(key)):
            out[key] = float(block[key])
    for key in SAFETY_RANGES:
        value = block.get(key)
        if (
            isinstance(value, list)
            and len(value) == 2
            and all(_finite(v) for v in value)
            and value[0] <= value[1]
        ):
            out[key] = [float(value[0]), float(value[1])]
    if isinstance(block.get("binarize_gripper"), bool):
        out["binarize_gripper"] = block["binarize_gripper"]
    if isinstance(block.get("note"), str) and block["note"].strip():
        note = block["note"].strip()
        if len(note) > NOTE_MAX:
            note = note[: NOTE_MAX - 1].rstrip() + "…"
        out["note"] = note
    return out or None


def read_demo(demo: Path) -> dict:
    """``{"ee_frame": name | None, "safety": block | None}`` of one demo, plus
    ``"simulation"`` when its metadata has a ``sim`` block."""
    meta = _metadata(demo)
    found = {"ee_frame": ee_frame(meta), "safety": safety(meta)}
    simulated = sim_objects.simulation(meta)
    if simulated is not None:
        found["simulation"] = simulated
    return found


def record(per_episode: list[dict]) -> dict:
    """``meta/levi_replay.json`` for episodes 0..n-1 (``read_demo`` each, in
    episode order, with ``objects`` / ``objects_error`` from
    ``sim_objects.read`` when the pipeline found the file). Distinct safety
    blocks are listed once; an episode names the index of its block.
    Episodes that declare nothing are left out, and the simulation keys
    (``sim_objects`` for the dataset; ``simulation``, ``objects``,
    ``objects_error`` per episode) appear only when an episode has them."""
    blocks: list[dict] = []
    keys: dict[str, int] = {}
    episodes = {}
    for index, found in enumerate(per_episode):
        entry = {}
        if found.get("ee_frame"):
            entry["ee_frame"] = found["ee_frame"]
        if found.get("safety"):
            key = json.dumps(found["safety"], sort_keys=True)
            if key not in keys:
                keys[key] = len(blocks)
                blocks.append(found["safety"])
            entry["safety"] = keys[key]
        for key in ("simulation", "objects", "objects_error"):
            if found.get(key) is not None:
                entry[key] = found[key]
        if entry:
            episodes[str(index)] = entry
    named = sorted({e["ee_frame"] for e in episodes.values() if "ee_frame" in e})
    out = {
        "schema": SCHEMA,
        "pose_features": list(POSE_FEATURES),
        "gripper": dict(GRIPPER),
        "ee_frames": {name: EE_FRAMES[name] for name in named if name in EE_FRAMES},
        "safety": blocks,
        "episodes": episodes,
    }
    if any("objects" in e for e in episodes.values()):
        out["sim_objects"] = dict(sim_objects.DECLARATION)
    return out
