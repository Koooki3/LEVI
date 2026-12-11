"""What each recorded channel of a dataset means: a signal profile.

A profile lists the channels the event readers use -- grippers, positions,
rotations -- and for each one the vector column and dimension it lives in,
the actor (which arm) it belongs to, whether it is measured or commanded,
its units and frame and, for a gripper, which end of its range is open.

Profiles come from two places:

- ``infer(info)``: read from ``meta/info.json`` with the rules the signal
  lines have always used (``agent.signals``): a gripper is a float-vector
  dimension whose name matches ``GRIPPER``; a position is one named
  ``x``/``y``/``z`` (``AXIS``), the first of each axis in a column; ``action``
  is commanded, ``observation.*`` measured. Nothing about which end of a
  gripper is open can be inferred, so ``open_level`` stays None and readers
  fall back to the level the episode starts at -- the rule that reads an
  episode that starts with a closed gripper upside down.
- a declaration (a ``SignalProfile`` as JSON, for example a dataset's
  ``meta/levi_signal_profile.json``, or ``from_action_contract`` for an
  embodiment registered in ``levi.counterfactual``). ``resolve`` lays it over
  the inferred profile channel by channel: a declared channel replaces the
  inferred one at the same (feature, index), adds one the names did not
  reveal, or (``role="ignore"``) removes one they wrongly suggested.

A declared ``open_level`` is what reads an episode that starts closed the
right way up: ``open_levels(profile)`` gives it in the form
``agent.signals.summarize(open_levels=...)`` takes.

A rotation's numbers mean nothing physical until it is known how they store
it: a rotation channel may declare its ``rotation_representation``
(``ROTATION_REPRESENTATIONS``; its ``axis`` is then the axis its angle turns
about, or the component it is, ``w`` included for a quaternion). Nothing
about it is inferred from names such as rx/ry/rz, so an inferred rotation's
representation is None (unknown) and the change-point features read it only
as a proxy (``change_points.features``). ``rotations(profile)`` gives each
actor's rotation with its representation.
"""

import json
import re
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from ..agent.schema import Contract

SCHEMA = "levi.signal_profile.v1"
# The optional declaration a dataset may carry.
DECLARATION = Path("meta") / "levi_signal_profile.json"

# Rotation dimensions: rx/ry/rz or roll/pitch/yaw (with an optional prefix).
ROTATION = re.compile(
    r"^(?:.*[_.\s-])?(?:rot(?:ation)?[_.\s-]?)?(r[xyz]|roll|pitch|yaw)$",
    re.IGNORECASE,
)
# An actor named in a dimension: left/right, or a numbered arm or robot.
ACTOR = re.compile(
    r"(?:^|[_.\s-])(left|right|(?:arm|robot)[_-]?\d+)(?=[_.\s-]|$)", re.IGNORECASE
)
DEFAULT_ACTOR = "arm_0"
# How a rotation's channels store it (``ChannelSpec.rotation_representation``):
# - ``euler_xyz_extrinsic``: angles (a, b, c) about the fixed x, y, z axes,
#   applied in that order: R = Rz(c) Ry(b) Rx(a);
# - ``euler_zyx_intrinsic``: about z, then the new y, then the new x, the
#   angle of each channel being the one about its ``axis``: the same
#   R = Rz(c) Ry(b) Rx(a) (roll-pitch-yaw), named either way by datasets;
# - ``rotvec``: the rotation vector (axis times angle), components x, y, z;
# - ``quaternion_xyzw`` / ``quaternion_wxyz``: a quaternion stored in that
#   order (the channels' indices must follow it), unit after normalising.
ROTATION_REPRESENTATIONS = (
    "euler_xyz_extrinsic",
    "euler_zyx_intrinsic",
    "rotvec",
    "quaternion_xyzw",
    "quaternion_wxyz",
)
RotationRepresentation = Literal[
    "euler_xyz_extrinsic",
    "euler_zyx_intrinsic",
    "rotvec",
    "quaternion_xyzw",
    "quaternion_wxyz",
]
_QUATERNION_ORDER = {"quaternion_xyzw": "xyzw", "quaternion_wxyz": "wxyz"}
_ROTATION_AXIS = {
    "rx": "x",
    "ry": "y",
    "rz": "z",
    "roll": "x",
    "pitch": "y",
    "yaw": "z",
}
# How a registered action contract (``levi.counterfactual.schema``, by its
# ``ref``) stores its rotation. Kept here, not on the contract, because the
# contract's ``describe()`` is part of approved AERI plans and jobs.
# fr3-robotiq@1: rx, ry, rz are roll, pitch, yaw of the end-effector
# quaternion, R = Rz(rz) Ry(ry) Rx(rx): raw2lerobot.py quaternion_to_euler,
# levi/conversion/raw.py euler() and openpi's fr3_env.py
# Rotation.as_euler("xyz") (scipy's lower-case "xyz" is extrinsic) all compute
# it. Roll stored on [0, 2*pi), unwrapped along time, or shifted by the
# training rebase (Rx(pi) on the right) leaves every relative rotation's
# angle unchanged.
CONTRACT_ROTATIONS: dict[str, RotationRepresentation] = {
    "fr3-robotiq@1": "euler_xyz_extrinsic",
}


class ChannelSpec(Contract):
    role: Literal["gripper", "position", "rotation", "ignore"]
    feature: str = Field(min_length=1, max_length=200)
    # Position in the feature's vector; the declared name, when it has one.
    index: int = Field(ge=0)
    dimension: str | None = Field(default=None, max_length=200)
    actor_id: str = Field(default=DEFAULT_ACTOR, pattern=r"^[A-Za-z0-9_.-]{1,40}$")
    # None: "commanded" for ``action``, "measured" otherwise.
    kind: Literal["measured", "commanded"] | None = None
    units: str | None = Field(default=None, max_length=40)
    frame: str | None = Field(default=None, max_length=80)
    # Positions and rotations: which axis (``w``: a quaternion's scalar part).
    axis: Literal["x", "y", "z", "w"] | None = None
    # Rotations: how the channels store the rotation; None = not known.
    rotation_representation: RotationRepresentation | None = None
    # Grippers: which end of the range is open; None = not known.
    open_level: Literal["high", "low"] | None = None
    # The channel's valid range, when declared (used as the gripper's range).
    valid_range: tuple[float, float] | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.kind is None:
            self.kind = "commanded" if self.feature == "action" else "measured"
        if self.open_level is not None and self.role != "gripper":
            raise ValueError("open_level is only for a gripper channel")
        if self.role in {"position", "rotation"} and self.axis is None:
            raise ValueError(f"A {self.role} channel needs an axis")
        if self.rotation_representation is not None and self.role != "rotation":
            raise ValueError("rotation_representation is only for a rotation channel")
        if self.axis == "w" and self.rotation_representation not in _QUATERNION_ORDER:
            raise ValueError("Axis w is only for a declared quaternion rotation")
        if self.valid_range is not None:
            lo, hi = self.valid_range
            if not (np.isfinite([lo, hi]).all() and hi > lo):
                raise ValueError("valid_range must be finite with max > min")
        return self

    @property
    def key(self):
        return (self.feature, self.index)


class SignalProfile(Contract):
    schema_version: Literal["levi.signal_profile.v1"] = SCHEMA
    origin: Literal["inferred", "declared", "resolved"] = "declared"
    channels: list[ChannelSpec] = Field(default_factory=list, max_length=512)
    # Inferred channels a declaration replaced (``resolve``).
    overridden: list[ChannelSpec] = Field(default_factory=list, max_length=512)

    @model_validator(mode="after")
    def unique(self):
        keys = [c.key for c in self.channels]
        if len(keys) != len(set(keys)):
            raise ValueError("A (feature, index) appears twice in the profile")
        return self


class SignalProfileWarning(UserWarning):
    """A declaration replaced inferred channels at other indices."""


def _slot(channel):
    """What a channel stands for, within its feature: one slot per actor and
    axis for positions and rotations, per actor and kind for grippers."""
    if channel.role == "gripper":
        return (channel.feature, channel.actor_id, "gripper", channel.kind)
    return (channel.feature, channel.actor_id, channel.role, channel.axis)


def actor_of(name):
    """The actor a dimension name points at (``left``, ``right``, ``arm_1``),
    lower-cased with ``-`` as ``_``; the default actor when it names none."""
    m = ACTOR.search(name or "")
    return m.group(1).lower().replace("-", "_") if m else DEFAULT_ACTOR


def infer(info):
    """The profile ``meta/info.json`` implies, with the signal lines' rules.
    Channels are listed in the order those lines read them: recorded state
    columns before the command, by name."""
    from ..agent.signals import AXIS, GRIPPER, vector_columns

    columns = vector_columns(info)
    channels = []
    for key in sorted(columns, key=lambda k: (k == "action", k)):
        names = columns[key]
        if not names:
            continue
        seen = set()
        for d, name in enumerate(names):
            if not name:
                continue
            actor = actor_of(name)
            if GRIPPER.search(name):
                channels.append(
                    ChannelSpec(
                        role="gripper",
                        feature=key,
                        index=d,
                        dimension=name,
                        actor_id=actor,
                    )
                )
                continue
            m = AXIS.match(name)
            if m:
                axis = m.group(1).lower()
                # The first dimension per axis (and actor) in a column, as the
                # signal lines take it.
                if ("position", actor, axis) not in seen:
                    seen.add(("position", actor, axis))
                    channels.append(
                        ChannelSpec(
                            role="position",
                            feature=key,
                            index=d,
                            dimension=name,
                            actor_id=actor,
                            axis=axis,
                        )
                    )
                continue
            m = ROTATION.match(name)
            if m:
                axis = _ROTATION_AXIS[m.group(1).lower()]
                if ("rotation", actor, axis) not in seen:
                    seen.add(("rotation", actor, axis))
                    channels.append(
                        ChannelSpec(
                            role="rotation",
                            feature=key,
                            index=d,
                            dimension=name,
                            actor_id=actor,
                            axis=axis,
                        )
                    )
    return SignalProfile(origin="inferred", channels=channels)


def resolve(info, declared=None):
    """The inferred profile with ``declared`` (a ``SignalProfile`` or its JSON
    form) laid over it. Declarations win:

    - a declared channel replaces the inferred one at the same (feature,
      index), or adds one; ``role="ignore"`` removes it;
    - an inferred channel standing for the same thing in the same feature at
      another index (same actor and axis for a position or rotation, same
      actor and kind for a gripper) is dropped, recorded in ``overridden``
      and reported with a ``SignalProfileWarning``;
    - declared channels come first, so a reader that takes one channel per
      role (``positions``, the change-point gripper) takes the declared one.

    A declared channel must name a float vector column the dataset has and an
    index inside it; a declaration that names one axis of one actor twice is
    refused."""
    import warnings

    from ..agent.signals import vector_columns

    inferred = infer(info)
    if declared is None:
        return inferred
    declared = SignalProfile.model_validate(
        declared.model_dump() if isinstance(declared, SignalProfile) else declared
    )
    columns = vector_columns(info)
    shapes = {
        key: int(((info.get("features") or {}).get(key) or {}).get("shape", [0])[0])
        for key in columns
    }
    seen = {}
    for channel in declared.channels:
        if channel.role in {"position", "rotation"}:
            slot = (channel.actor_id, channel.role, channel.axis)
            if slot in seen:
                raise ValueError(
                    f"The declaration names the {channel.role} {channel.axis} of "
                    f"{channel.actor_id!r} twice"
                )
            seen[slot] = channel
    chosen = []
    for channel in declared.channels:
        if channel.feature not in columns:
            raise ValueError(
                f"Declared channel {channel.feature!r} is not a float vector "
                "column of this dataset"
            )
        if channel.index >= shapes[channel.feature]:
            raise ValueError(
                f"Declared index {channel.index} is outside {channel.feature!r}"
            )
        names = columns[channel.feature]
        if names and len(names) != shapes[channel.feature]:
            raise ValueError(
                f"{channel.feature!r} declares {len(names)} names for "
                f"{shapes[channel.feature]} dimensions"
            )
        if names and channel.dimension and names[channel.index] != channel.dimension:
            raise ValueError(
                f"Declared dimension {channel.dimension!r} is not dimension "
                f"{channel.index} of {channel.feature!r} ({names[channel.index]!r})"
            )
        if channel.dimension is None and names:
            channel = channel.model_copy(update={"dimension": names[channel.index]})
        chosen.append(channel)
    declared_keys = {c.key for c in chosen}
    declared_slots = {_slot(c) for c in chosen if c.role != "ignore"}
    kept, overridden = [], []
    for channel in inferred.channels:
        if channel.key in declared_keys:
            continue
        if _slot(channel) in declared_slots:
            overridden.append(channel)
        else:
            kept.append(channel)
    if overridden:
        warnings.warn(
            "The signal profile declaration replaces inferred channels: "
            + ", ".join(
                f"{c.feature}[{c.index}] {c.dimension or ''} ({c.role})".replace(
                    "  ", " "
                )
                for c in overridden
            ),
            SignalProfileWarning,
            stacklevel=2,
        )
    return SignalProfile(
        origin="resolved",
        channels=[c for c in chosen if c.role != "ignore"] + kept,
        overridden=overridden,
    )


def from_action_contract(contract, feature="action"):
    """A declaration from a registered action contract
    (``levi.counterfactual.schema``): its dimension order, units, frame and
    which gripper value is open, and the rotation representation
    ``CONTRACT_ROTATIONS`` records for it (else unknown). ``feature`` is the
    vector column laid out that way (the action, and on FR3 conversions the
    state as well)."""
    representation = CONTRACT_ROTATIONS.get(contract.ref)
    values = tuple(float(v) for v in contract.gripper_values)
    open_value = float(contract.gripper_open_value)
    if open_value == max(values):
        open_level = "high"
    elif open_value == min(values):
        open_level = "low"
    else:
        raise ValueError("The contract's open gripper value is not an end of its range")
    channels = []
    for d, name in enumerate(contract.dimension_names):
        if d == contract.gripper_index:
            channels.append(
                ChannelSpec(
                    role="gripper",
                    feature=feature,
                    index=d,
                    dimension=name,
                    open_level=open_level,
                    valid_range=(min(values), max(values)),
                )
            )
        elif name in {"x", "y", "z"}:
            channels.append(
                ChannelSpec(
                    role="position",
                    feature=feature,
                    index=d,
                    dimension=name,
                    axis=name,
                    units=contract.position_unit,
                    frame=contract.frame,
                )
            )
        elif name.lower() in _ROTATION_AXIS:
            channels.append(
                ChannelSpec(
                    role="rotation",
                    feature=feature,
                    index=d,
                    dimension=name,
                    axis=_ROTATION_AXIS[name.lower()],
                    units=contract.rotation_unit,
                    frame=contract.frame,
                    rotation_representation=representation,
                )
            )
    return SignalProfile(origin="declared", channels=channels)


def read_declared(root):
    """A dataset's own declaration (``meta/levi_signal_profile.json``), or
    None when it has none. Never written by LEVI: a person or a converter
    puts it there."""
    path = Path(root) / DECLARATION
    if not path.is_file():
        return None
    return SignalProfile.model_validate(json.loads(path.read_text()))


def for_dataset(root, info=None):
    """The resolved profile of a LeRobot dataset folder."""
    root = Path(root)
    if info is None:
        info = json.loads((root / "meta" / "info.json").read_text())
    return resolve(info, read_declared(root))


def open_levels(profile):
    """``{"<feature>.<dimension>": "high" | "low"}`` for every gripper channel
    whose open end is known, as ``agent.signals.summarize`` takes it."""
    return {
        f"{c.feature}.{c.dimension}": c.open_level
        for c in profile.channels
        if c.role == "gripper" and c.open_level and c.dimension
    }


def grippers(profile):
    return [c for c in profile.channels if c.role == "gripper"]


def rotations(profile):
    """``{actor: (feature, dims, representation)}``: per actor, the first
    column (in profile order) holding a whole rotation. ``representation``
    is the one its channels declare (``ROTATION_REPRESENTATIONS``), with
    ``dims`` in the order it reads them (x, y, z; a quaternion in its stored
    order), or None when one of them declares none (unknown; ``dims`` then
    x, y, z). Raises ``ValueError`` when the channels of one rotation
    declare different representations, or a quaternion's indices do not
    follow the order its name states."""
    found = {}
    for actor in dict.fromkeys(c.actor_id for c in profile.channels):
        by_feature = {}
        for c in profile.channels:
            if c.role == "rotation" and c.actor_id == actor:
                by_feature.setdefault(c.feature, {}).setdefault(c.axis, c)
        for feature, axes in by_feature.items():
            declared = {c.rotation_representation for c in axes.values()}
            known = declared - {None}
            if len(known) > 1:
                raise ValueError(
                    f"The rotation channels of {actor!r} in {feature!r} declare "
                    f"different representations: {sorted(known)}"
                )
            representation = None if None in declared else next(iter(known), None)
            order = _QUATERNION_ORDER.get(representation, "xyz")
            if not set(order) <= set(axes):
                continue
            dims = [axes[a].index for a in order]
            if representation in _QUATERNION_ORDER and dims != sorted(dims):
                raise ValueError(
                    f"The {representation} rotation of {actor!r} in {feature!r} "
                    f"stores its components at {dict(zip(order, dims))}, not in "
                    f"the order {order}"
                )
            found[actor] = (feature, dims, representation)
            break
    return found


def positions(profile, role="position"):
    """``{actor: (feature, [ix, iy, iz])}``: per actor, the first column (in
    profile order) with all three axes."""
    found = {}
    for actor in dict.fromkeys(c.actor_id for c in profile.channels):
        axes_by_feature = {}
        for c in profile.channels:
            if c.role == role and c.actor_id == actor:
                axes_by_feature.setdefault(c.feature, {}).setdefault(c.axis, c.index)
        for feature, axes in axes_by_feature.items():
            if {"x", "y", "z"} <= set(axes):
                found[actor] = (feature, [axes["x"], axes["y"], axes["z"]])
                break
    return found
