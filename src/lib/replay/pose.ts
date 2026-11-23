// Pose columns -> orientation, for the 3D replay's coordinate axes.
//
// The converted datasets store orientation as rx, ry, rz from
// `levi/conversion/raw.py::euler`: roll = atan2(2(wx+yz), 1-2(x²+y²)),
// pitch = asin(2(wy-zx)), yaw = atan2(2(wz+xy), 1-2(y²+z²)), unwrapped. That
// is the aerospace roll-pitch-yaw: rotate about the FIXED X by roll, then the
// fixed Y by pitch, then the fixed Z by yaw, i.e. R = Rz(yaw)·Ry(pitch)·Rx(roll)
// (extrinsic XYZ).
//
// three.js `Euler(x, y, z, "XYZ")` is the opposite order, R = Rx·Ry·Rz
// (intrinsic XYZ), so `new Euler(rx, ry, rz)` draws every rotation that uses
// two axes wrong. The matching three order for these angles is "ZYX" (the
// URDF `rpy` convention, which `fr3-kinematics.ts` already uses). This module
// computes the quaternion directly so that no order has to be chosen at the
// call site; `__tests__/pose.test.ts` pins it with known rotations.
//
// Quaternions are [x, y, z, w], the order of `observation.state | qx..qw` and
// of three.js `Quaternion.set`.

export type Quat = [number, number, number, number];

/** Quaternion of roll/pitch/yaw radians, extrinsic XYZ (R = Rz·Ry·Rx). */
export function quaternionFromRpy(
  roll: number,
  pitch: number,
  yaw: number,
  out: Quat | number[] = [0, 0, 0, 1],
): Quat {
  const cr = Math.cos(roll / 2);
  const sr = Math.sin(roll / 2);
  const cp = Math.cos(pitch / 2);
  const sp = Math.sin(pitch / 2);
  const cy = Math.cos(yaw / 2);
  const sy = Math.sin(yaw / 2);
  out[0] = sr * cp * cy - cr * sp * sy;
  out[1] = cr * sp * cy + sr * cp * sy;
  out[2] = cr * cp * sy - sr * sp * cy;
  out[3] = cr * cp * cy + sr * sp * sy;
  return out as Quat;
}

/** Unit-length copy of a stored quaternion; an all-zero one becomes identity. */
export function normalizedQuaternion(
  x: number,
  y: number,
  z: number,
  w: number,
  out: Quat | number[] = [0, 0, 0, 1],
): Quat {
  const norm = Math.hypot(x, y, z, w);
  if (!(norm > 1e-12)) {
    out[0] = out[1] = out[2] = 0;
    out[3] = 1;
    return out as Quat;
  }
  out[0] = x / norm;
  out[1] = y / norm;
  out[2] = z / norm;
  out[3] = w / norm;
  return out as Quat;
}

/** Rotate the vector v by the unit quaternion q (used by tests and by checks). */
export function rotateVector(
  q: readonly number[],
  v: readonly [number, number, number],
): [number, number, number] {
  const [qx, qy, qz, qw] = q;
  const [vx, vy, vz] = v;
  // t = 2 q.xyz × v;  v' = v + w t + q.xyz × t
  const tx = 2 * (qy * vz - qz * vy);
  const ty = 2 * (qz * vx - qx * vz);
  const tz = 2 * (qx * vy - qy * vx);
  return [
    vx + qw * tx + (qy * tz - qz * ty),
    vy + qw * ty + (qz * tx - qx * tz),
    vz + qw * tz + (qx * ty - qy * tx),
  ];
}

/** a·b (apply b, then a), [x, y, z, w]; `out` may be `a` or `b`. */
export function multiplyQuaternions(
  a: ArrayLike<number>,
  b: ArrayLike<number>,
  out: Quat | number[] | Float64Array = [0, 0, 0, 1],
): Quat {
  const [ax, ay, az, aw] = [a[0], a[1], a[2], a[3]];
  const [bx, by, bz, bw] = [b[0], b[1], b[2], b[3]];
  out[0] = aw * bx + ax * bw + ay * bz - az * by;
  out[1] = aw * by - ax * bz + ay * bw + az * bx;
  out[2] = aw * bz + ax * by - ay * bx + az * bw;
  out[3] = aw * bw - ax * bx - ay * by - az * bz;
  return out as Quat;
}

/**
 * Roll, pitch, yaw (extrinsic XYZ, radians) of a unit quaternion: what
 * `levi/conversion/raw.py::euler` gives for one row, before its unwrap.
 */
export function rpyFromQuaternion(
  q: ArrayLike<number>,
): [number, number, number] {
  const [x, y, z, w] = [q[0], q[1], q[2], q[3]];
  return [
    Math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)),
    Math.asin(Math.max(-1, Math.min(1, 2 * (w * y - z * x)))),
    Math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)),
  ];
}

/** A rigid transform: translation (metres) and rotation [x, y, z, w]. */
export interface RigidTransform {
  position: readonly [number, number, number];
  rotation: Quat;
}

/**
 * The pose of a frame fixed to a moving one: `parent ∘ child`, i.e. position
 * p + R(q)·t and orientation q·r. Writes into the two out buffers.
 */
export function composePose(
  position: ArrayLike<number>,
  quaternion: ArrayLike<number>,
  child: RigidTransform,
  outPosition: Float64Array | number[],
  outQuaternion: Float64Array | number[],
): void {
  // t = R(q)·child.position, as in rotateVector, without allocating.
  const [qx, qy, qz, qw] = [
    quaternion[0],
    quaternion[1],
    quaternion[2],
    quaternion[3],
  ];
  const [vx, vy, vz] = child.position;
  const tx = 2 * (qy * vz - qz * vy);
  const ty = 2 * (qz * vx - qx * vz);
  const tz = 2 * (qx * vy - qy * vx);
  const px = position[0];
  const py = position[1];
  const pz = position[2];
  outPosition[0] = px + vx + qw * tx + (qy * tz - qz * ty);
  outPosition[1] = py + vy + qw * ty + (qz * tx - qx * tz);
  outPosition[2] = pz + vz + qw * tz + (qx * ty - qy * tx);
  multiplyQuaternions(quaternion, child.rotation, outQuaternion);
}

/** The inverse of a rigid transform (for a pose given in the child frame). */
export function invertTransform(transform: RigidTransform): RigidTransform {
  const [x, y, z, w] = transform.rotation;
  const inverse: Quat = [-x, -y, -z, w];
  const t = rotateVector(inverse, [
    transform.position[0],
    transform.position[1],
    transform.position[2],
  ]);
  return { position: [-t[0], -t[1], -t[2]], rotation: inverse };
}
