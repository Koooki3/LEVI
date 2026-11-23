// `flatChartData` rows -> the typed arrays the 3D replay reads, once at load
// (design: lab/levi-hub/programs/levi2/REPLAY-3D-DESIGN-20261021.md §3.1, §3.4).
//
// The detection (`detectFr3Replay`) says which keys are which; this packs the
// values and checks them. Pure: no DOM, no three.
import { FR3_JOINT_LIMITS } from "@/lib/robot-studio/fr3-kinematics";
import { ROBOTIQ_STROKE_M } from "@/lib/robot-studio/robotiq-2f85";
import { packTrack, type ReplayTrack } from "./clock";
import {
  NO_DECLARATIONS,
  type EeFrame,
  type EpisodeDeclarations,
  type SafetyLimits,
} from "./declarations";
import { reconstructJoints, type Reconstruction } from "./reconstruct";
import type {
  Fr3GripperKind,
  Fr3ReplayDetection,
  Fr3ReplayMode,
  Fr3Rotation,
} from "./fr3-columns";

/** A joint this far outside its limit (rad) is not an FR3 joint angle; closer is clamped silently. */
export const JOINT_LIMIT_TOLERANCE = 0.1;
/**
 * The viewer keeps at most this many rows per episode (`MAX_EPISODE_POINTS`
 * in `fetch-data.ts`, 4000 by default), evenly sampled. A track this long may
 * have been thinned, so the panel says so.
 */
export const SAMPLED_ROW_COUNT = 4000;

export type ReplayWarning =
  /** `rows` rows had a joint beyond its limit and were clamped; `farRows` of them by more than the tolerance. */
  | {
      kind: "joints-clamped";
      track: "state" | "action";
      rows: number;
      farRows: number;
    }
  /** Rows whose state values are not numbers (held at the previous row's pose on screen). */
  | { kind: "missing-values"; rows: number };

/**
 * Whether this episode's action column is just the next state (LEVI's
 * conversion writes action[t] = observation.state[t+1]), checked on its rows,
 * exactly: `next-state` when every compared row matches, `differs` with the
 * count otherwise. Not checked on a possibly thinned episode (neighbouring
 * rows are not neighbouring frames), without `observation.state` columns of
 * the action's names, or without two whole rows.
 */
export type ActionCheck =
  | { kind: "next-state"; rows: number }
  | { kind: "differs"; rows: number; differing: number }
  | { kind: "unchecked"; reason: "thinned" | "no-columns" | "no-rows" };

export interface ReplayData {
  mode: Exclude<Fr3ReplayMode, "none">;
  /** Joints 1..7 (width 7), or x, y, z + rx, ry, rz (6) / qx, qy, qz, qw (7). */
  state: ReplayTrack;
  /**
   * The state values as recorded, laid out as `state.values`: joints are
   * clamped to the FR3 limits for the arm, not for the readout.
   */
  stateRaw: ArrayLike<number>;
  actionCheck: ActionCheck;
  /**
   * Per state row, how open the gripper is (1 open .. 0 closed; NaN for a
   * hole): a command as given, a measured width against the Robotiq stroke.
   * Null when there is no gripper column or its meaning is unknown.
   */
  gripperLevels: Float32Array | null;
  rotation: Fr3Rotation | null;
  action: ReplayTrack | null;
  actionMode: Fr3ReplayMode;
  actionRotation: Fr3Rotation | null;
  /** The observation gripper column, one value per row, or null. */
  gripper: ReplayTrack | null;
  /** `width`: measured metres (blended between rows); `command`: open = 1 / closed = 0 (held). */
  gripperKind: Fr3GripperKind | null;
  /**
   * The frame the pose columns are in, declared by the dataset
   * (`meta/levi_replay.json`) with its transform from the flange; null when
   * nothing is declared or the viewer does not know the named frame. In
   * joints mode the state's end effector is then this frame (FK of the
   * joints, then this transform), the point the pose action is compared with.
   */
  eeFrame: EeFrame | null;
  /** The declared frame name, known to the viewer or not; null when none is declared. */
  eeFrameName: string | null;
  /**
   * Pose mode with a declared, known frame on a robot that may be an FR3
   * (FR3 family or a generic arm): joints solved from the pose at load
   * (reconstruct.ts), drawn as an arm labelled "reconstructed". The hand is
   * the recorded pose; the elbow is not measured. Null otherwise.
   */
  reconstructed: Reconstruction | null;
  /**
   * The safety limits the recording client enforced (per episode, declared),
   * or null. They apply to the recorded end-effector point, so they are drawn
   * only where that point is: pose mode, or joints mode with a declared frame
   * (`safetyDrawn`).
   */
  safety: SafetyLimits | null;
  safetyDrawn: boolean;
  /** Episode-relative seconds of the first and last row. */
  startS: number;
  endS: number;
  rows: number;
  /** True when the row count suggests the viewer thinned the episode. */
  maybeSampled: boolean;
  warnings: ReplayWarning[];
}

/**
 * The path and the trail are coloured by the gripper when its meaning is
 * known: the state's colour (data series 0) while open, series 2 while
 * closed, blended by a measured opening. The panel's legend uses the same
 * slots; the scene reads them as plain colours (`mediaColor`).
 */
export const GRIPPER_OPEN_SERIES = 0;
export const GRIPPER_CLOSED_SERIES = 2;

/** How open the gripper is (1 open .. 0 closed), or NaN when the value says nothing. */
export function gripperLevel(
  value: number | null,
  kind: Fr3GripperKind | null,
): number {
  if (value === null || !Number.isFinite(value)) return NaN;
  if (kind === "command") return Math.min(1, Math.max(0, value));
  if (kind === "width") {
    return Math.min(1, Math.max(0, value / ROBOTIQ_STROKE_M));
  }
  return NaN;
}

/** action[i] against pair[i + 1], exactly, over the rows where both are whole. */
function checkAction(action: ReplayTrack, pair: ReplayTrack): ActionCheck {
  const n = action.t.length;
  const width = action.width;
  let rows = 0;
  let differing = 0;
  for (let i = 0; i + 1 < n; i++) {
    let whole = true;
    let same = true;
    for (let c = 0; c < width && whole; c++) {
      const a = action.values[i * width + c];
      const b = pair.values[(i + 1) * width + c];
      whole = Number.isFinite(a) && Number.isFinite(b);
      same &&= a === b;
    }
    if (!whole) continue;
    rows++;
    if (!same) differing++;
  }
  if (rows === 0) return { kind: "unchecked", reason: "no-rows" };
  return differing === 0
    ? { kind: "next-state", rows }
    : { kind: "differs", rows, differing };
}

const hasNaN = (values: ArrayLike<number>, from: number, width: number) => {
  for (let c = 0; c < width; c++)
    if (!Number.isFinite(values[from + c])) return true;
  return false;
};

/**
 * Clamp 7-wide joint rows to the FR3 limits in place. A NaN stays NaN (the
 * scene holds the previous pose over it). Returns how many rows were clamped
 * and how many of those by more than the tolerance.
 */
export function clampJointRows(
  values: { length: number; [index: number]: number },
  tolerance = JOINT_LIMIT_TOLERANCE,
): { rows: number; farRows: number } {
  let rows = 0;
  let farRows = 0;
  for (let at = 0; at + 7 <= values.length; at += 7) {
    let clamped = false;
    let far = false;
    for (let c = 0; c < 7; c++) {
      const v = values[at + c];
      const { lower, upper } = FR3_JOINT_LIMITS[c];
      if (v < lower) {
        clamped = true;
        far ||= v < lower - tolerance;
        values[at + c] = lower;
      } else if (v > upper) {
        clamped = true;
        far ||= v > upper + tolerance;
        values[at + c] = upper;
      }
    }
    if (clamped) rows++;
    if (far) farRows++;
  }
  return { rows, farRows };
}

/**
 * Packs the detected columns of one episode. Null when the detection is
 * `none` or there are fewer than two usable rows (nothing to replay).
 * The joint columns of `state` and `action` are clamped to the FR3 limits;
 * the pose columns are used as they are.
 */
export function buildReplayData(
  detection: Fr3ReplayDetection,
  rows: readonly Record<string, number>[],
  declarations: EpisodeDeclarations = NO_DECLARATIONS,
): ReplayData | null {
  if (detection.mode === "none") return null;
  const state = packTrack(rows, detection.stateCols);
  const n = state.t.length;
  if (n < 2) return null;
  const warnings: ReplayWarning[] = [];
  const maybeSampled = n >= SAMPLED_ROW_COUNT;
  // The readout shows what was recorded; only the arm gets clamped values.
  const stateRaw =
    detection.mode === "joints"
      ? Float64Array.from(state.values)
      : state.values;

  if (detection.mode === "joints") {
    const found = clampJointRows(state.values);
    if (found.rows > 0) {
      warnings.push({ kind: "joints-clamped", track: "state", ...found });
    }
  }
  let missing = 0;
  for (let i = 0; i < n; i++)
    if (hasNaN(state.values, i * state.width, state.width)) missing++;
  if (missing > 0) warnings.push({ kind: "missing-values", rows: missing });

  let action: ReplayTrack | null = null;
  let actionCheck: ActionCheck = { kind: "unchecked", reason: "no-columns" };
  // A joint action is drawn as a second arm, which exists in joints mode
  // only: with a pose state nothing would draw it, so it is not offered.
  const drawable =
    detection.actionMode === "pose" ||
    (detection.actionMode === "joints" && detection.mode === "joints");
  if (drawable && detection.actionCols.length > 0) {
    action = packTrack(rows, detection.actionCols);
    // Compared before the joints are clamped: the recorded values.
    if (maybeSampled) actionCheck = { kind: "unchecked", reason: "thinned" };
    else if (detection.actionPairCols.length === detection.actionCols.length) {
      actionCheck = checkAction(
        action,
        packTrack(rows, detection.actionPairCols),
      );
    }
    if (detection.actionMode === "joints") {
      const found = clampJointRows(action.values);
      if (found.rows > 0) {
        warnings.push({ kind: "joints-clamped", track: "action", ...found });
      }
    }
  }
  const gripper = detection.gripperCol
    ? packTrack(rows, [detection.gripperCol])
    : null;
  // A column the dataset declares to be LEVI's command is one, whatever the
  // robot_type (a view with measured joints says franka_fr3, not generic_arm).
  const gripperKind =
    detection.gripperKind === "unknown" &&
    detection.gripperCol !== null &&
    declarations.gripperCommandKeys.includes(detection.gripperCol)
      ? "command"
      : detection.gripperKind;
  // The gripper track has the state's rows (both are packed from the same
  // rows, by timestamp), so its levels colour the path row for row.
  const gripperLevels =
    gripper && (gripperKind === "command" || gripperKind === "width")
      ? Float32Array.from({ length: gripper.t.length }, (_, i) =>
          gripperLevel(gripper.values[i], gripperKind),
        )
      : null;

  const reconstructed =
    detection.mode === "pose" &&
    declarations.eeFrame &&
    detection.family !== "other"
      ? reconstructJoints(state, detection.rotation, declarations.eeFrame)
      : null;

  const safety = declarations.safety;
  return {
    mode: detection.mode,
    state,
    stateRaw,
    reconstructed,
    safety,
    safetyDrawn:
      safety !== null &&
      (detection.mode === "pose" || declarations.eeFrame !== null),
    actionCheck,
    gripperLevels,
    rotation: detection.rotation,
    action,
    actionMode: action ? detection.actionMode : "none",
    actionRotation: action ? detection.actionRotation : null,
    gripper,
    gripperKind: gripper ? gripperKind : null,
    eeFrame: declarations.eeFrame,
    eeFrameName: declarations.eeFrameName,
    startS: state.t[0],
    endS: state.t[n - 1],
    rows: n,
    maybeSampled,
    warnings,
  };
}
