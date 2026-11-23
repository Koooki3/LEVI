import { describe, expect, test } from "bun:test";
import { Euler, Quaternion, Vector3 } from "three";
import { quaternionFromRpy } from "@/lib/replay/pose";
import {
  quaternionFromRpyDegrees,
  rpyDegreesFromQuaternion,
  RPY_ORDER,
} from "../rpy";

const DEG = Math.PI / 180;
const S = Math.SQRT1_2;
/** Angle in degrees between two rotations (q and -q are the same one).
 * acos near 1 resolves only about 2e-6 degrees, hence the 1e-4 bounds. */
const apart = (a: readonly number[], b: readonly number[]) => {
  const dot = Math.abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]);
  return (2 * Math.acos(Math.min(1, dot))) / DEG;
};
const turn = (q: readonly number[], v: [number, number, number]) =>
  new Vector3(...v)
    .applyQuaternion(new Quaternion(q[0], q[1], q[2], q[3]))
    .toArray()
    .map((x) => Math.round(x * 1e9) / 1e9 + 0);

// demo_0073, first row, of the plates capture (stack_the_plates_of_same_color_
// together), from the 2026-11-23 audit: the logged Desk EE quaternion (xyzw)
// and the rx, ry, rz the converted dataset stores for it
// (levi/conversion/raw.py::euler). The studio's old three.js "XYZ" fields
// showed the same rotation as (179.50, -3.86, 50.27).
const DEMO_0073_TCP = [0.904744114, -0.424599389, -0.028633739, 0.0182637];
const DEMO_0073_RPY = [176.71, 2.08, -50.34];

describe("roll, pitch, yaw about the fixed X, Y, Z axes", () => {
  test("one axis at a time: roll is about X, pitch about Y, yaw about Z", () => {
    expect(
      apart(quaternionFromRpyDegrees(90, 0, 0), [S, 0, 0, S]),
    ).toBeLessThan(1e-9);
    expect(
      apart(quaternionFromRpyDegrees(0, 90, 0), [0, S, 0, S]),
    ).toBeLessThan(1e-9);
    expect(
      apart(quaternionFromRpyDegrees(0, 0, 90), [0, 0, S, S]),
    ).toBeLessThan(1e-9);
  });

  test("two angles turn about the fixed axes, roll first: R = Rz·Ry·Rx, not three.js' default XYZ", () => {
    // Roll 90 then yaw 90 about the fixed axes: X ends on Y, Z ends on X.
    const q = quaternionFromRpyDegrees(90, 0, 90);
    expect(turn(q, [1, 0, 0])).toEqual([0, 1, 0]);
    expect(turn(q, [0, 0, 1])).toEqual([1, 0, 0]);
    // three.js "XYZ" (about moving axes) reads the same numbers differently.
    const xyz = new Quaternion().setFromEuler(
      new Euler(90 * DEG, 0, 90 * DEG, "XYZ"),
    );
    expect(turn([xyz.x, xyz.y, xyz.z, xyz.w], [1, 0, 0])).toEqual([0, 0, 1]);
    expect(RPY_ORDER).toBe("ZYX");
  });

  test("the same rotation as the 3D replay's dataset angles (quaternionFromRpy)", () => {
    for (const roll of [-170, -60, 0, 35, 179])
      for (const pitch of [-80, -20, 0, 45, 89])
        for (const yaw of [-150, -45, 0, 90, 175]) {
          const replay = quaternionFromRpy(roll * DEG, pitch * DEG, yaw * DEG);
          expect(
            apart(quaternionFromRpyDegrees(roll, pitch, yaw), replay),
          ).toBeLessThan(1e-4);
        }
  });

  test("angles back from a quaternion name the same rotation (pitch inside ±90)", () => {
    for (const roll of [-179, -90, -1, 0, 30, 120, 180])
      for (const pitch of [-89, -45, 0, 10, 89])
        for (const yaw of [-179, -100, 0, 1, 90, 180]) {
          const q = quaternionFromRpyDegrees(roll, pitch, yaw);
          const back = rpyDegreesFromQuaternion(q);
          expect(back[1]).toBeCloseTo(pitch, 9);
          expect(apart(quaternionFromRpyDegrees(...back), q)).toBeLessThan(
            1e-4,
          );
        }
  });

  test("a roll on [0, 360) (raw2lerobot exports) is the same rotation", () => {
    expect(
      apart(
        quaternionFromRpyDegrees(200, 10, -30),
        quaternionFromRpyDegrees(-160, 10, -30),
      ),
    ).toBeLessThan(1e-9);
  });

  test("demo_0073: the dataset's rx, ry, rz and the logged quaternion are one rotation", () => {
    const rpy = rpyDegreesFromQuaternion(DEMO_0073_TCP);
    rpy.forEach((angle, i) =>
      expect(Math.abs(angle - DEMO_0073_RPY[i])).toBeLessThan(0.006),
    );
    // The fixture's angles are rounded to 0.01 degrees.
    const [roll, pitch, yaw] = DEMO_0073_RPY;
    expect(
      apart(quaternionFromRpyDegrees(roll, pitch, yaw), DEMO_0073_TCP),
    ).toBeLessThan(0.02);
  });
});
