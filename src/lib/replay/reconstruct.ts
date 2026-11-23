// A reconstructed FR3 arm for a dataset that records only the end-effector
// pose, when the dataset declares the frame of that pose (declarations.ts).
//
// Each row's pose is moved back to the flange (the declared frame's inverse)
// and solved with the robot studio's seeded damped least squares
// (`solvePose`), warm-started from the previous row so the arm moves
// continuously; the first row starts from RIG_SEED_JOINTS. The hand is
// exact (the solver converges to 0.5 mm and 0.002 rad); the other joints are
// one plausible solution of a seven-joint arm, not a measurement: the elbow
// can sit elsewhere on the real robot. Measured on 12 rollouts that log both
// (4917 rows): the worst joint is off by 5.0 deg at the median, 20.2 deg at
// the 90th percentile; docs/REPLAY_3D.md has the details.
//
// Pure: no three objects are kept, nothing is drawn here.
import {
  jointsWithinLimits,
  solvePose,
  type Position3,
  type Quaternion4,
} from "@/lib/robot-studio/fr3-kinematics";
import type { ReplayTrack } from "./clock";
import type { EeFrame } from "./declarations";
import type { Fr3Rotation } from "./fr3-columns";
import {
  composePose,
  invertTransform,
  normalizedQuaternion,
  quaternionFromRpy,
} from "./pose";

/**
 * The first row's seed: a typical pose of the rig's arm (radians, joints
 * 1..7). It decides which of the arm's joint solutions the reconstruction
 * follows; a seed near the rig's working poses keeps the elbow where the real
 * one usually is (the robot studio's preview pose does not: 16.6 deg median
 * worst-joint error on the same rows).
 */
export const RIG_SEED_JOINTS: readonly number[] = Object.freeze([
  0.0223, 0.1824, -0.0453, -2.3947, -0.0034, 2.5097, 1.6433,
]);

export interface Reconstruction {
  /** Seven joints per state row (NaN where the row could not be solved: the arm holds). */
  track: ReplayTrack;
  /** Rows solved, and rows not solved (a hole in the pose, or no convergence). */
  solved: number;
  failed: number;
}

/**
 * Joints for every row of a pose track (x, y, z + rx, ry, rz or a quaternion)
 * whose pose is `frame` on the FR3 flange.
 */
export function reconstructJoints(
  state: ReplayTrack,
  rotation: Fr3Rotation | null,
  frame: EeFrame,
  seed: readonly number[] = RIG_SEED_JOINTS,
): Reconstruction {
  const n = state.t.length;
  const width = state.width;
  const values = new Float64Array(n * 7).fill(NaN);
  const toFlange = invertTransform(frame);
  const position: Position3 = [0, 0, 0];
  const quaternion: Quaternion4 = [0, 0, 0, 1];
  const target = { position, quaternion };
  let current = jointsWithinLimits([...seed]) ? [...seed] : null;
  let solved = 0;
  let failed = 0;
  for (let i = 0; i < n; i++) {
    const at = i * width;
    let whole = true;
    for (let c = 0; c < width && whole; c++) {
      whole = Number.isFinite(state.values[at + c]);
    }
    if (!whole || !current) {
      failed++;
      continue;
    }
    const v = state.values;
    const pose =
      rotation === "quaternion"
        ? normalizedQuaternion(v[at + 3], v[at + 4], v[at + 5], v[at + 6])
        : quaternionFromRpy(v[at + 3], v[at + 4], v[at + 5]);
    composePose(
      [v[at], v[at + 1], v[at + 2]],
      pose,
      toFlange,
      position,
      quaternion,
    );
    const result = solvePose(target, current);
    if (!result.converged) {
      failed++;
      continue;
    }
    current = result.joints;
    values.set(result.joints, i * 7);
    solved++;
  }
  return { track: { t: state.t, values, width: 7 }, solved, failed };
}
