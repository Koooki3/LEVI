// The safety limits a recording client enforced on the end-effector pose,
// checked against a pose: the arithmetic of the 3D safety envelope
// (`src/components/robot-3d/safety-envelope.tsx`). Pure.
//
// The limits are in the frame of the recorded pose (the Desk "Franka Hand"
// TCP on the rig; real Robotiq fingertips sit about 55 mm lower, which no
// limit covers). Angle ranges are read as the client reads them
// (`levi/automatic/fr3_run.py`): an angle is inside [lo, hi] when
// (angle - lo) mod 2π <= hi - lo, so a roll recorded as -3.1 or +3.2 is
// judged the same. The recorded poses of 396 rollouts (84,492 rows) sit
// inside their own demo's ranges this way in all but 8 rows.
import type { SafetyLimits } from "./declarations";

const TAU = 2 * Math.PI;
/**
 * The envelope's data slot (the last of the palette's eight; red on media),
 * for the 3D envelope and the legend alike. Kept here, not in the three
 * module, so the panel can name it without loading three.
 */
export const ENVELOPE_SERIES = 7;
/** The client's own slack on the angle check. */
export const ANGLE_SLACK = 1e-6;

/** (angle - lo) mod 2π: where an angle sits from the range's start, in [0, 2π). */
export function offsetFromRangeStart(angle: number, lo: number): number {
  const offset = (angle - lo) % TAU;
  return offset < 0 ? offset + TAU : offset;
}

/** Whether an angle is inside [lo, hi], modulo 2π; null for a value that is not a number. */
export function angleInRange(
  angle: number,
  range: readonly [number, number],
): boolean | null {
  if (!Number.isFinite(angle)) return null;
  return (
    offsetFromRangeStart(angle, range[0]) <= range[1] - range[0] + ANGLE_SLACK
  );
}

export type LimitName = "minZ" | "maxXy" | "rx" | "ry" | "rz";

export interface LimitCheck {
  name: LimitName;
  /** null: the value is not a number (a hole), so nothing is claimed. */
  inside: boolean | null;
}

/**
 * Each limit the block sets, for one pose: position (metres) and roll, pitch,
 * yaw (radians, any wrap). A limit the block does not set is left out.
 */
export function checkPose(
  position: ArrayLike<number>,
  rpy: ArrayLike<number> | null,
  limits: SafetyLimits,
): LimitCheck[] {
  const out: LimitCheck[] = [];
  const [x, y, z] = [position[0], position[1], position[2]];
  if (limits.minZ !== null) {
    out.push({
      name: "minZ",
      inside: Number.isFinite(z) ? z >= limits.minZ : null,
    });
  }
  if (limits.maxXy !== null) {
    const known = Number.isFinite(x) && Number.isFinite(y);
    out.push({
      name: "maxXy",
      inside: known
        ? Math.abs(x) <= limits.maxXy && Math.abs(y) <= limits.maxXy
        : null,
    });
  }
  const ranges = [
    ["rx", limits.rxRange],
    ["ry", limits.ryRange],
    ["rz", limits.rzRange],
  ] as const;
  ranges.forEach(([name, range], k) => {
    if (!range) return;
    out.push({ name, inside: rpy ? angleInRange(rpy[k], range) : null });
  });
  return out;
}

/**
 * The limits of the marvel0 site configuration, from the read-only site view
 * (`GET /api/levi/marvel0/site`, `levi/marvel0/site.py` `public_view`): for
 * the robot studio. `min_z` is the site's default for a run (`minZ:
 * "floor"` takes the lowest value a run may set instead). Null when the view
 * has no safety block.
 */
export function safetyFromSiteView(
  view: unknown,
  { minZ = "default" }: { minZ?: "default" | "floor" } = {},
): SafetyLimits | null {
  if (typeof view !== "object" || view === null) return null;
  const safety = (view as { safety?: unknown }).safety;
  if (typeof safety !== "object" || safety === null) return null;
  const s = safety as Record<string, unknown>;
  const finite = (v: unknown): v is number =>
    typeof v === "number" && Number.isFinite(v);
  const range = (v: unknown): [number, number] | null =>
    Array.isArray(v) && v.length === 2 && v.every(finite) && v[0] <= v[1]
      ? [v[0], v[1]]
      : null;
  const z = minZ === "floor" ? s.min_z_floor : s.min_z_default;
  return {
    minZ: finite(z) ? z : null,
    maxXy: finite(s.max_xy) && s.max_xy > 0 ? s.max_xy : null,
    rxRange: range(s.rx_range),
    ryRange: range(s.ry_range),
    rzRange: range(s.rz_range),
    note: null,
  };
}
