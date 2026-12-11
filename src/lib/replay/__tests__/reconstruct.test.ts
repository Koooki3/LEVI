import { describe, expect, test } from "bun:test";
import { Euler, Matrix4, Quaternion, Vector3 } from "three";
import {
  FR3_POSITION_TOLERANCE,
  forwardPose,
} from "@/lib/robot-studio/fr3-kinematics";
import { episodeDeclarations, parseReplayMeta } from "../declarations";
import { detectFr3Replay } from "../fr3-columns";
import { buildReplayData } from "../frames";
import { RIG_SEED_JOINTS, reconstructJoints } from "../reconstruct";
import { createReplaySampler } from "../sampler";

const poseNames = ["x", "y", "z", "rx", "ry", "rz"];
const RECORD = {
  schema: "levi.replay.v1",
  ee_frames: {
    franka_hand_tcp: {
      parent: "fr3_link8",
      xyz: [0, 0, 0.1034],
      rpy: [0, 0, -Math.PI / 4],
    },
  },
  episodes: { "0": { ee_frame: "franka_hand_tcp" } },
};
const declared = episodeDeclarations(parseReplayMeta(RECORD), 0);

/** franka_hand_tcp of a joints row through three's matrices (independent of pose.ts). */
function handTcp(q: number[]) {
  const flange = forwardPose(q);
  const m = new Matrix4()
    .compose(
      new Vector3(...flange.position),
      new Quaternion(...flange.quaternion),
      new Vector3(1, 1, 1),
    )
    .multiply(new Matrix4().makeRotationZ(-Math.PI / 4))
    .multiply(new Matrix4().makeTranslation(0, 0, 0.1034));
  const position = new Vector3();
  const quaternion = new Quaternion();
  m.decompose(position, quaternion, new Vector3());
  const rpy = new Euler().setFromQuaternion(quaternion, "ZYX");
  return [...position.toArray(), rpy.x, rpy.y, rpy.z];
}
/** A smooth motion around the rig's pose, as a pose-only dataset records it. */
function trajectory(n: number) {
  return Array.from({ length: n }, (_, i) => {
    const s = i / n;
    const q = RIG_SEED_JOINTS.map(
      (v, c) => v + 0.25 * Math.sin(2 * Math.PI * s * (1 + c / 7) + c),
    );
    return { q, pose: handTcp(q) };
  });
}
function poseRows(
  motion: ReturnType<typeof trajectory>,
): Record<string, number>[] {
  return motion.map(({ pose }, i) => ({
    timestamp: i * 0.1,
    ...Object.fromEntries(
      poseNames.map((name, c) => [`observation.state | ${name}`, pose[c]]),
    ),
  }));
}
const detection = detectFr3Replay({ robot_type: "generic_arm" }, [
  "timestamp",
  ...poseNames.map((n) => `observation.state | ${n}`),
]);

describe("reconstructJoints", () => {
  test("every row is solved, and the hand of the solution is the recorded pose", () => {
    const motion = trajectory(200);
    const data = buildReplayData(detection, poseRows(motion))!;
    const result = reconstructJoints(data.state, "euler", declared.eeFrame!);
    expect(result.failed).toBe(0);
    expect(result.solved).toBe(200);
    for (const i of [0, 57, 199]) {
      const q = Array.from(result.track.values).slice(i * 7, i * 7 + 7);
      const hand = handTcp(q);
      const gap = Math.hypot(
        hand[0] - motion[i].pose[0],
        hand[1] - motion[i].pose[1],
        hand[2] - motion[i].pose[2],
      );
      expect(gap).toBeLessThan(FR3_POSITION_TOLERANCE);
    }
  });

  test("4000 rows (the viewer's cap) in under 100 ms", () => {
    const rows = poseRows(trajectory(4000));
    const data = buildReplayData(detection, rows)!;
    reconstructJoints(data.state, "euler", declared.eeFrame!); // warm up the JIT
    let best = Infinity;
    for (let run = 0; run < 3; run++) {
      const started = performance.now();
      const result = reconstructJoints(data.state, "euler", declared.eeFrame!);
      best = Math.min(best, performance.now() - started);
      expect(result.failed).toBe(0);
    }
    console.log(
      `reconstructJoints: 4000 rows in ${best.toFixed(1)} ms (best of 3)`,
    );
    expect(best).toBeLessThan(100);
  });

  test("a hole in the pose is not solved; the rows around it are", () => {
    const rows = poseRows(trajectory(20));
    rows[5]["observation.state | rx"] = NaN;
    const data = buildReplayData(detection, rows)!;
    const result = reconstructJoints(data.state, "euler", declared.eeFrame!);
    expect(result.failed).toBe(1);
    expect(Number.isNaN(result.track.values[5 * 7])).toBe(true);
    expect(Number.isFinite(result.track.values[6 * 7])).toBe(true);
  });
});

describe("the reconstructed arm in the replay", () => {
  test("pose mode with a declared frame: an arm, labelled reconstructed, posed by the sampler", () => {
    const motion = trajectory(30);
    const data = buildReplayData(detection, poseRows(motion), declared)!;
    expect(data.mode).toBe("pose");
    expect(data.reconstructed).not.toBeNull();
    const frame = createReplaySampler(data).at(1.0); // row 10
    const hand = handTcp(Array.from(frame.joints));
    expect(
      Math.hypot(hand[0] - motion[10].pose[0], hand[1] - motion[10].pose[1]),
    ).toBeLessThan(FR3_POSITION_TOLERANCE);
  });

  test("no declared frame, or a robot that is not an FR3: no arm", () => {
    const rows = poseRows(trajectory(10));
    expect(buildReplayData(detection, rows)!.reconstructed).toBeNull();
    const other = detectFr3Replay({ robot_type: "Industrial_Arm" }, [
      "timestamp",
      ...poseNames.map((n) => `observation.state | ${n}`),
    ]);
    expect(buildReplayData(other, rows, declared)!.reconstructed).toBeNull();
  });
});
