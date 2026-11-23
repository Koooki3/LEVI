/** Orientation as roll, pitch and yaw, in the convention every other part of
 * LEVI uses: a dataset's rx, ry, rz (`levi/conversion/raw.py::euler`), the
 * site configuration, a URDF `rpy` and the FR3 chain (`fr3-kinematics.ts`).
 * Roll turns about the FIXED base X axis, then pitch about the fixed Y, then
 * yaw about the fixed Z: R = Rz(yaw)·Ry(pitch)·Rx(roll), extrinsic XYZ.
 * three.js calls this order "ZYX". Its default "XYZ" (R = Rx·Ry·Rz, about
 * moving axes) reads the same three numbers as a different rotation as soon
 * as two of them are non-zero. Quaternions are [x, y, z, w].
 */
import { Euler, Quaternion } from "three";

/** The three.js Euler order of roll, pitch, yaw about the fixed X, Y, Z axes. */
export const RPY_ORDER = "ZYX";
const DEG = Math.PI / 180;

/**
 * Roll, pitch and yaw in degrees of a unit [x, y, z, w] quaternion. Roll and
 * yaw are in (-180, 180], pitch in [-90, 90]; a dataset that keeps roll on
 * [0, 360) (raw2lerobot exports) names the same rotation with roll - 360.
 */
export function rpyDegreesFromQuaternion(
  quaternion: readonly number[],
): [number, number, number] {
  const [x, y, z, w] = quaternion;
  const euler = new Euler().setFromQuaternion(
    new Quaternion(x, y, z, w),
    RPY_ORDER,
  );
  return [euler.x / DEG, euler.y / DEG, euler.z / DEG];
}

/** The unit [x, y, z, w] quaternion of roll, pitch, yaw in degrees. */
export function quaternionFromRpyDegrees(
  roll: number,
  pitch: number,
  yaw: number,
): [number, number, number, number] {
  const q = new Quaternion().setFromEuler(
    new Euler(roll * DEG, pitch * DEG, yaw * DEG, RPY_ORDER),
  );
  return [q.x, q.y, q.z, q.w];
}
