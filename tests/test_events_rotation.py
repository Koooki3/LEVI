"""Rotation semantics of the change-point features (L2-EVT-ROTATION): a
physical ``angular_speed`` (the angle of the relative rotation
``R_{t-1}^T R_t`` over the step's time) only when the signal profile
declares how the rotation is stored; otherwise a proxy named
``rotation_channel_change``, never a guess from the names rx/ry/rz."""

import math

import numpy as np
import pandas as pd
import pytest

from levi.events import candidates
from levi.events import change_points as cp
from levi.events.signal_profiles import (
    ROTATION_REPRESENTATIONS,
    ChannelSpec,
    infer,
    resolve,
    rotations,
)

# --- an independent oracle: unit quaternions (x, y, z, w) -------------------


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array(
        [
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz,
        ]
    )


def _qangle(a, b):
    """Angle of the rotation from ``a`` to ``b`` (both unit quaternions)."""
    conj = np.array([-a[0], -a[1], -a[2], a[3]])
    r = _qmul(conj, b)
    return 2 * math.atan2(float(np.linalg.norm(r[:3])), abs(float(r[3])))


def _random_quaternions(n, seed=0):
    q = np.random.default_rng(seed).normal(size=(n, 4))
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    return q


def _matrix(q):
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def _euler_xyz(q):
    """Angles about x, y, z with R = Rz(c) Ry(b) Rx(a)."""
    r = _matrix(q)
    return np.array(
        [
            math.atan2(r[2, 1], r[2, 2]),
            math.asin(max(-1.0, min(1.0, -r[2, 0]))),
            math.atan2(r[1, 0], r[0, 0]),
        ]
    )


def _rotvec(q):
    x, y, z, w = q if q[3] >= 0 else -q
    s = math.sqrt(x * x + y * y + z * z)
    if s < 1e-15:
        return np.zeros(3)
    return 2 * math.atan2(s, w) * np.array([x, y, z]) / s


# --- the reviewer's counterexample ------------------------------------------


def test_one_attitude_written_twice_does_not_turn():
    """(0, pi/2, 0) and (0.4, pi/2, 0.4) are the same attitude (gimbal
    lock): their components differ by 0.566, the rotation between them is
    about zero."""
    angles = np.array([[0.0, math.pi / 2, 0.0], [0.4, math.pi / 2, 0.4]])
    component = float(np.linalg.norm(np.diff(np.unwrap(angles, axis=0), axis=0)))
    assert component > 0.5
    for representation in ("euler_xyz_extrinsic", "euler_zyx_intrinsic"):
        (turn,) = cp.relative_angles(angles, representation)
        assert turn == pytest.approx(0.0, abs=1e-9)


def test_an_attitude_flipping_between_equivalent_triples_has_no_angular_speed():
    times = np.arange(20) / 10
    rows = np.array(
        [
            [0.0, math.pi / 2, 0.0] if i % 2 else [0.4, math.pi / 2, 0.4]
            for i in range(20)
        ]
    )
    speed = cp.angular_speed(times, rows, "euler_xyz_extrinsic", 10.0)
    assert np.allclose(speed, 0.0, atol=1e-7)
    # The old proxy reads a fast turn there.
    proxy = cp.motion.speeds(times, np.unwrap(rows, axis=0), 10.0)
    assert np.all(proxy > 5)


# --- four representations, one rotation -------------------------------------


def test_every_representation_gives_the_same_relative_angle():
    q = _random_quaternions(40, seed=1)
    reference = np.array([_qangle(q[i], q[i + 1]) for i in range(len(q) - 1)])
    euler = np.array([_euler_xyz(r) for r in q])
    values = {
        "quaternion_xyzw": q,
        "quaternion_wxyz": q[:, [3, 0, 1, 2]],
        "rotvec": np.array([_rotvec(r) for r in q]),
        "euler_xyz_extrinsic": euler,
        # The same angles about the same axes: intrinsic z-y'-x'' composes
        # to the same Rz(c) Ry(b) Rx(a).
        "euler_zyx_intrinsic": euler,
    }
    assert set(values) == set(ROTATION_REPRESENTATIONS)
    for representation, v in values.items():
        got = cp.relative_angles(v, representation)
        assert got == pytest.approx(reference, abs=1e-9), representation


def test_a_quaternion_and_its_negation_are_one_rotation():
    q = _random_quaternions(5, seed=2)
    pairs = np.stack([q, -q], axis=1).reshape(-1, 4)
    turns = cp.relative_angles(pairs, "quaternion_xyzw")
    assert turns[0::2] == pytest.approx(0.0, abs=1e-9)


def test_matrices_are_rotations():
    q = _random_quaternions(10, seed=3)
    for representation, v in (
        ("quaternion_xyzw", q),
        ("rotvec", np.array([_rotvec(r) for r in q])),
        ("euler_xyz_extrinsic", np.array([_euler_xyz(r) for r in q])),
    ):
        m = cp.rotation_matrices(v, representation)
        assert m.shape == (10, 3, 3)
        assert np.allclose(m @ np.transpose(m, (0, 2, 1)), np.eye(3), atol=1e-12)
        assert np.allclose(np.linalg.det(m), 1.0)
        assert np.allclose(m, np.array([_matrix(r) for r in q]), atol=1e-12)


def test_small_turns_keep_their_precision():
    """1e-8 rad about z: an arccos of the trace would lose it."""
    rows = np.array([[0.1, 0.2, 0.3], [0.1, 0.2, 0.3 + 1e-8]])
    (turn,) = cp.relative_angles(rows, "euler_xyz_extrinsic")
    assert turn == pytest.approx(1e-8, rel=1e-4)


def test_a_steady_turn_reads_its_rate():
    times = np.arange(50) / 10
    yaw = 0.5 * times  # 0.5 rad/s about z
    rows = np.stack([0 * times, 0 * times, yaw], axis=1)
    speed = cp.angular_speed(times, rows, "euler_xyz_extrinsic", 10.0)
    assert speed == pytest.approx(np.full(50, 0.5), abs=1e-9)
    # On an uneven table each step uses its own time.
    uneven = np.delete(times, [10, 11])
    speed = cp.angular_speed(uneven, np.delete(rows, [10, 11], axis=0), "rotvec", 10.0)
    assert speed == pytest.approx(np.full(48, 0.5), abs=1e-9)


@pytest.mark.parametrize("representation", ["euler_xyz_extrinsic", "rotvec"])
def test_scipy_agrees_when_it_is_installed(representation):
    rotation = pytest.importorskip("scipy.spatial.transform").Rotation
    r = rotation.random(30, random_state=4)
    v = r.as_euler("xyz") if representation.startswith("euler") else r.as_rotvec()
    reference = [(r[i].inv() * r[i + 1]).magnitude() for i in range(29)]
    assert cp.relative_angles(v, representation) == pytest.approx(reference, abs=1e-9)


# --- the profile contract -----------------------------------------------------

QUAT_INFO = {
    "fps": 10,
    "features": {
        "observation.state": {
            "dtype": "float32",
            "shape": [8],
            "names": ["x", "y", "z", "qx", "qy", "qz", "qw", "gripper"],
        }
    },
}
FR3_INFO = {
    "fps": 10,
    "features": {
        "observation.state": {
            "dtype": "float32",
            "shape": [7],
            "names": ["x", "y", "z", "rx", "ry", "rz", "gripper"],
        }
    },
}


def _rotation_channels(representation, indices, axes, units=None):
    return {
        "channels": [
            {
                "role": "rotation",
                "feature": "observation.state",
                "index": i,
                "axis": a,
                "rotation_representation": representation,
                **({"units": units} if units else {}),
            }
            for i, a in zip(indices, axes, strict=True)
        ]
    }


def test_inferred_rotations_have_no_representation():
    """rx/ry/rz names say an axis, not how the rotation is stored."""
    profile = infer(FR3_INFO)
    assert {c.rotation_representation for c in profile.channels} == {None}
    assert rotations(profile) == {"arm_0": ("observation.state", [3, 4, 5], None)}


def test_a_declared_representation_is_read_with_its_axes():
    profile = resolve(
        QUAT_INFO, _rotation_channels("quaternion_xyzw", (3, 4, 5, 6), "xyzw")
    )
    assert rotations(profile) == {
        "arm_0": ("observation.state", [3, 4, 5, 6], "quaternion_xyzw")
    }
    wxyz = resolve(
        QUAT_INFO, _rotation_channels("quaternion_wxyz", (3, 4, 5, 6), "wxyz")
    )
    assert rotations(wxyz) == {
        "arm_0": ("observation.state", [3, 4, 5, 6], "quaternion_wxyz")
    }


def test_a_quaternion_whose_order_contradicts_its_name_is_refused():
    profile = resolve(
        QUAT_INFO, _rotation_channels("quaternion_wxyz", (3, 4, 5, 6), "xyzw")
    )
    with pytest.raises(ValueError, match="quaternion_wxyz"):
        rotations(profile)


def test_channels_of_one_rotation_must_agree_on_its_representation():
    channels = _rotation_channels("rotvec", (3, 4, 5), "xyz")
    channels["channels"][2]["rotation_representation"] = "euler_xyz_extrinsic"
    with pytest.raises(ValueError, match="representation"):
        rotations(resolve(FR3_INFO, channels))


def test_the_contract_refuses_what_does_not_fit():
    with pytest.raises(ValueError, match="rotation channel"):
        ChannelSpec(
            role="gripper",
            feature="observation.state",
            index=6,
            rotation_representation="rotvec",
        )
    with pytest.raises(ValueError, match="quaternion"):
        ChannelSpec(
            role="rotation",
            feature="observation.state",
            index=6,
            axis="w",
            rotation_representation="rotvec",
        )
    with pytest.raises(ValueError):
        ChannelSpec(
            role="rotation",
            feature="observation.state",
            index=3,
            axis="x",
            rotation_representation="euler_xyz",  # not a contract name
        )


# --- features -----------------------------------------------------------------


def _turning_table(n=120):
    t = np.arange(n) / 10
    rows = [
        [0.4, 0.0, 0.1, 0.2 * math.sin(ti), 0.1, 0.3 * math.sin(0.7 * ti), 1.0]
        for ti in t
    ]
    return pd.DataFrame({"timestamp": t, "observation.state": rows})


def test_without_a_representation_only_the_proxy_is_read():
    names, matrix, _ = cp.features(_turning_table(), FR3_INFO)["arm_0"]
    assert "observation.state.rotation_channel_change" in names
    assert not any(name.endswith("angular_speed") for name in names)
    assert np.isfinite(matrix).all()


def test_a_declared_representation_gives_angular_speed():
    profile = resolve(
        FR3_INFO, _rotation_channels("euler_xyz_extrinsic", (3, 4, 5), "xyz")
    )
    names, matrix, sources = cp.features(_turning_table(), FR3_INFO, profile)["arm_0"]
    assert names[-1] == "observation.state.angular_speed"
    assert "observation.state.rotation_channel_change" not in names
    assert [s.index for s in sources[-1]] == [3, 4, 5]
    assert np.isfinite(matrix).all()


def test_declared_degrees_read_as_the_same_rotation():
    table = _turning_table()
    degrees = table.copy()
    degrees["observation.state"] = [
        [*r[:3], *np.rad2deg(r[3:6]).tolist(), r[6]] for r in table["observation.state"]
    ]
    rad = resolve(FR3_INFO, _rotation_channels("euler_xyz_extrinsic", (3, 4, 5), "xyz"))
    deg = resolve(
        FR3_INFO, _rotation_channels("euler_xyz_extrinsic", (3, 4, 5), "xyz", "deg")
    )
    a = cp.features(table, FR3_INFO, rad)["arm_0"][1]
    b = cp.features(degrees, FR3_INFO, deg)["arm_0"][1]
    assert a == pytest.approx(b, abs=1e-6)


def test_the_change_point_version_moved_with_the_rotation_contract(monkeypatch):
    assert cp.VERSION == "levi.events.change_points.v3"
    before = candidates.algorithm()
    assert before["constants"]["change_points.VERSION"] == cp.VERSION
    monkeypatch.setattr(cp, "VERSION", "levi.events.change_points.v2")
    assert candidates.algorithm()["sha256"] != before["sha256"]
