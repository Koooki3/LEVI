"""The objects of a simulated episode, for the 3D replay.

A simulation episode exported in the robot-capture layout (SimBench's
``bench_export.py`` in usdcraft ``real_capture_v8``) may log where the scene's
objects were: ``sim_object_poses.csv`` next to ``end_effector_pose.csv``, one
row per (frame, object), and ``metadata.json`` ``sim.objects`` names each
object and the box that stands for it. A conversion or browsing view carries
them as

- ``meta/levi_sim_objects/episode_NNNNNN.json`` (``SIDECAR``): for every row
  the episode keeps, each object's pose ``[x, y, z, qx, qy, qz, qw]``. A side
  file, not a column: the annotation agents read every float vector column of
  a dataset (``levi/agent/signals.py``), and object poses must not change
  what they are given;
- the declarations in ``meta/levi_replay.json`` (``replay_meta.record``): per
  episode the objects (name, words, role, box extents and centre) and, from
  ``metadata.json`` ``sim``, that the episode is a simulation (run, task,
  seed, outcome, progress).

The capture file (``COLUMNS``): ``tick`` is the ``frame_index`` of the
``end_effector_pose.csv`` row the pose belongs to (the same video frame; not
called ``frame_index``, which would make LEVI hold the file to the pose rows
one for one); ``object`` a short name, stable over the episode (SimBench: the
MuJoCo body name); the pose is the object's frame in the robot base frame,
metres, quaternion ``[x, y, z, w]``. Every object has exactly one row per pose
row. A box is ``extents`` (metres, along the object frame's axes) centred at
``center`` (in the object frame); ``extents_assumed`` marks a size the
capture says it does not know (a placeholder).

Read only, never inferred: a malformed file, row or declaration is not
repaired. The file is optional, so it never costs an episode: an unusable one
leaves the episode without objects, and ``levi_replay.json`` says why
(``objects_error``). An object the capture gives no usable size for is carried
with ``extents: null`` and not drawn.
"""

import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

FILE = "sim_object_poses.csv"
COLUMNS = ["tick", "object", "x", "y", "z", "qx", "qy", "qz", "qw"]
SCHEMA = "levi.sim_objects.v1"
SIDECAR = "meta/levi_sim_objects/episode_{episode_index:06d}.json"
# What levi_replay.json says about the side files, for the viewer.
DECLARATION = {
    "file": SIDECAR,
    "schema": SCHEMA,
    "quaternion": "xyzw",
    "frame": "the robot base frame of the pose columns, metres",
    "box": "extents along the object frame's axes, centred at center (object frame)",
}
NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
MAX_OBJECTS = 64
TEXT_MAX = 80
# A box longer than this is not an object on a table (units, not metres).
MAX_EXTENT_M = 5.0
ROLES = ("task", "distractor", "object")
# Free-text fields of metadata.json "sim" that the replay shows, and numbers.
SIM_TEXT = ("source", "run", "bench_version", "suite", "task", "item", "outcome")
SIM_NUMBERS = ("seed", "init", "max_progress", "final_progress", "steps", "horizon")
DIGITS = 6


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


def _text(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = " ".join(value.split())
    return text if len(text) <= TEXT_MAX else text[: TEXT_MAX - 1].rstrip() + "…"


def simulation(meta: dict) -> dict | None:
    """What ``metadata.json`` ``sim`` says about the episode, or None when it
    has no ``sim`` block (a real capture). Only short text and finite numbers
    of the known fields are kept; a block with none of them is still a
    simulation (``{}``)."""
    block = meta.get("sim")
    if not isinstance(block, dict):
        return None
    out = {}
    for key in SIM_TEXT:
        text = _text(block.get(key))
        if text:
            out[key] = text
    for key in SIM_NUMBERS:
        if _finite(block.get(key)):
            out[key] = block[key]
    if isinstance(block.get("success"), bool):
        out["success"] = block["success"]
    return out


def _triple(value, positive=False) -> list[float] | None:
    if not (isinstance(value, list) and len(value) == 3 and all(map(_finite, value))):
        return None
    if positive and not all(0 < v <= MAX_EXTENT_M for v in value):
        return None
    return [float(v) for v in value]


def declarations(meta: dict) -> dict[str, dict]:
    """``{name: declaration}`` from ``metadata.json`` ``sim.objects``; an entry
    without a usable name is left out, one without a usable size keeps its
    name with ``extents: None``."""
    block = meta.get("sim")
    items = block.get("objects") if isinstance(block, dict) else None
    out = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in out:
            continue
        extents = _triple(item.get("extents_m"), positive=True)
        center = _triple(item.get("center_offset_m")) or [0.0, 0.0, 0.0]
        role = item.get("role") if item.get("role") in ROLES else "object"
        known = item.get("extents_known")
        out[name] = {
            "name": name,
            "label": _text(item.get("label")) or name,
            "role": role,
            "extents": extents,
            "center": center if extents else None,
            "extents_assumed": bool(extents) and known is False,
        }
    return out


def read(demo: Path, frame_ids) -> dict | None:
    """The demo's object poses, one row per pose row: ``None`` without the
    file, else ``{"objects": [declaration...], "poses": {name: (rows, 7)}}``,
    or ``{"error": reason}`` when the file cannot be used.

    ``frame_ids`` are the ``frame_index`` values of ``end_effector_pose.csv``
    in row order."""
    path = Path(demo) / FILE
    if not path.is_file():
        return None
    try:
        return _read(path, _metadata(demo), np.asarray(frame_ids))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"error": f"{FILE}: {exc}"}


def _read(path: Path, meta: dict, frame_ids: np.ndarray) -> dict:
    frame = pd.read_csv(path, dtype={"object": str})
    missing = [c for c in COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"missing columns {missing}")
    if frame.empty:
        raise ValueError("no rows")
    ticks = pd.to_numeric(frame["tick"], errors="raise").to_numpy(float)
    if not np.isfinite(ticks).all() or (ticks != np.floor(ticks)).any():
        raise ValueError("tick must be an integer frame_index")
    names = frame["object"].astype(str)
    order = list(dict.fromkeys(names))
    if len(order) > MAX_OBJECTS:
        raise ValueError(f"{len(order)} objects (at most {MAX_OBJECTS})")
    bad = [n for n in order if not NAME.fullmatch(n)]
    if bad:
        raise ValueError(f"object name {bad[0][:70]!r} is not a short identifier")
    values = frame[COLUMNS[2:]].apply(pd.to_numeric, errors="raise").to_numpy(float)
    if not np.isfinite(values).all():
        raise ValueError("a pose value is not a finite number")
    norm = np.linalg.norm(values[:, 3:], axis=1)
    if (norm < 1e-8).any():
        raise ValueError("a quaternion is zero")
    values[:, 3:] /= norm[:, None]
    position = {int(t): i for i, t in enumerate(frame_ids.tolist())}
    rows = len(frame_ids)
    poses = {}
    for name in order:
        mine = (names == name).to_numpy()
        at = [position.get(int(t)) for t in ticks[mine]]
        if None in at:
            raise ValueError(f"{name}: a tick that is no frame_index of the pose rows")
        if len(at) != rows or len(set(at)) != rows:
            raise ValueError(
                f"{name}: {len(at)} rows for {rows} pose rows (one per frame needed)"
            )
        track = np.empty((rows, 7))
        track[at] = values[mine]
        poses[name] = track
    declared = declarations(meta)
    objects = [
        declared.get(name)
        or {
            "name": name,
            "label": name,
            "role": "object",
            "extents": None,
            "center": None,
            "extents_assumed": False,
        }
        for name in order
    ]
    return {"objects": objects, "poses": poses}


def select(found: dict | None, positions) -> dict | None:
    """The rows a conversion keeps (``positions`` into the pose rows)."""
    if not found or "poses" not in found:
        return found
    index = np.asarray(positions, dtype=int)
    return {
        "objects": found["objects"],
        "poses": {name: track[index] for name, track in found["poses"].items()},
    }


def write(root: Path, episode_index: int, found: dict, fps: float) -> str:
    """Write the episode's side file under the dataset ``root``; returns its
    relative path. Row ``k`` is the episode's frame ``k`` (``timestamp`` k / fps)."""
    relative = SIDECAR.format(episode_index=episode_index)
    rows = len(next(iter(found["poses"].values())))
    record = {
        "schema": SCHEMA,
        "episode_index": episode_index,
        "rows": rows,
        "quaternion": "xyzw",
        "timestamp": [round(k / fps, DIGITS) for k in range(rows)],
        "objects": {
            name: np.round(track, DIGITS).tolist()
            for name, track in found["poses"].items()
        },
    }
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(record, separators=(",", ":"), allow_nan=False), encoding="utf-8"
    )
    return relative
