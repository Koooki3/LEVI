// The objects of a simulated episode, for the 3D replay: what
// `meta/levi_replay.json` declares about them (per episode, parsed by
// `declarations.ts` through `parseSimObjectDeclarations` and
// `parseSimulation`) and their poses, one side file per episode
// (`meta/levi_sim_objects/episode_NNNNNN.json`, written by
// `levi/conversion/sim_objects.py`). Pure: no fetch, no three (the scene draws
// them, `src/components/robot-3d/sim-objects.tsx`).
//
// Read, never inferred: an object without a usable size is listed but not
// drawn, and a side file that does not parse means no objects.
import { sampleAt, type ReplayTrack, type SampleKind } from "./clock";
import { composePose, type RigidTransform } from "./pose";

export const SIM_OBJECTS_SCHEMA = "levi.sim_objects.v1";
export const SIM_OBJECTS_DIR = "meta/levi_sim_objects";

/**
 * The boxes' data slots (palette indices 3..6): the state (0), the action
 * (1), the closed gripper (2) and the safety envelope (7) keep theirs. More
 * than four objects repeat the slots, so every object is also named.
 */
export const SIM_OBJECT_SERIES = [3, 4, 5, 6] as const;
export const simObjectSeries = (index: number) =>
  SIM_OBJECT_SERIES[index % SIM_OBJECT_SERIES.length];

export type SimObjectRole = "task" | "distractor" | "object";

export interface SimObjectDeclaration {
  /** Stable over the episode, as the capture names it (SimBench: the body name). */
  name: string;
  /** Words for it (the asset's name), or the name. */
  label: string;
  role: SimObjectRole;
  /** Box size along the object frame's axes (metres); null: not drawn. */
  extents: [number, number, number] | null;
  /** Box centre in the object frame (metres). */
  center: [number, number, number];
  /** The capture says it does not know the size: a placeholder box. */
  extentsAssumed: boolean;
}

/** What `metadata.json` `sim` says, as `levi/conversion/sim_objects.py` keeps it. */
export interface SimulationInfo {
  source: string | null;
  run: string | null;
  task: string | null;
  outcome: string | null;
  seed: number | null;
  /** 0..1, the episode's best partial-credit score. */
  maxProgress: number | null;
  success: boolean | null;
}

export interface SimObjectsTrack {
  /** The declared objects that have poses in the side file, in declaration order. */
  objects: SimObjectDeclaration[];
  /** One track per object, width 7: x, y, z, qx, qy, qz, qw. */
  tracks: ReplayTrack[];
  /** Per object, the box centre in the object frame as a transform. */
  offsets: RigidTransform[];
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const finite = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);
const triple = (value: unknown): [number, number, number] | null =>
  Array.isArray(value) && value.length === 3 && value.every(finite)
    ? [value[0], value[1], value[2]]
    : null;
const text = (value: unknown, max = 80): string | null =>
  typeof value === "string" && value.trim() ? value.trim().slice(0, max) : null;
const NAME = /^[A-Za-z0-9_.:-]{1,64}$/;
const ROLES: readonly SimObjectRole[] = ["task", "distractor", "object"];
/** Larger than this is not an object on a table (not metres). */
const MAX_EXTENT_M = 5;

/** The episode's `objects` list; malformed entries are left out. */
export function parseSimObjectDeclarations(
  value: unknown,
): SimObjectDeclaration[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const out: SimObjectDeclaration[] = [];
  for (const item of value) {
    if (!isRecord(item) || typeof item.name !== "string") continue;
    if (!NAME.test(item.name) || seen.has(item.name)) continue;
    seen.add(item.name);
    const extents = triple(item.extents);
    const sized =
      extents && extents.every((v) => v > 0 && v <= MAX_EXTENT_M)
        ? extents
        : null;
    out.push({
      name: item.name,
      label: text(item.label) ?? item.name,
      role: ROLES.includes(item.role as SimObjectRole)
        ? (item.role as SimObjectRole)
        : "object",
      extents: sized,
      center: triple(item.center) ?? [0, 0, 0],
      extentsAssumed: sized !== null && item.extents_assumed === true,
    });
  }
  return out;
}

/** The episode's `simulation` block, or null when it has none. */
export function parseSimulation(value: unknown): SimulationInfo | null {
  if (!isRecord(value)) return null;
  const progress = value.max_progress;
  return {
    source: text(value.source),
    run: text(value.run),
    task: text(value.task),
    outcome: text(value.outcome),
    seed: finite(value.seed) ? value.seed : null,
    maxProgress:
      finite(progress) && progress >= 0 && progress <= 1 ? progress : null,
    success: typeof value.success === "boolean" ? value.success : null,
  };
}

/** The side file of episode `episode` (relative to the dataset root). */
export function simObjectsFile(episode: number): string {
  return `${SIM_OBJECTS_DIR}/episode_${String(episode).padStart(6, "0")}.json`;
}

/**
 * The side file's poses for the declared objects, checked: null when it is
 * not a `levi.sim_objects.v1` record, its timestamps are not finite and
 * non-decreasing, or a declared, drawable object's poses are malformed.
 */
export function parseSimObjectsFile(
  value: unknown,
  declared: readonly SimObjectDeclaration[],
): SimObjectsTrack | null {
  if (!isRecord(value) || value.schema !== SIM_OBJECTS_SCHEMA) return null;
  if (value.quaternion !== "xyzw" || !isRecord(value.objects)) return null;
  const stamps = value.timestamp;
  if (!Array.isArray(stamps) || stamps.length === 0) return null;
  const t = new Float64Array(stamps.length);
  for (let i = 0; i < stamps.length; i++) {
    const v = stamps[i];
    if (!finite(v) || (i > 0 && v < t[i - 1])) return null;
    t[i] = v;
  }
  const objects: SimObjectDeclaration[] = [];
  const tracks: ReplayTrack[] = [];
  const offsets: RigidTransform[] = [];
  for (const object of declared) {
    const rows = value.objects[object.name];
    if (rows === undefined) continue;
    if (!Array.isArray(rows) || rows.length !== t.length) return null;
    const values = new Float64Array(rows.length * 7);
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      if (!Array.isArray(row) || row.length !== 7 || !row.every(finite))
        return null;
      const n = Math.hypot(row[3], row[4], row[5], row[6]);
      if (!(n > 1e-8)) return null;
      for (let c = 0; c < 7; c++)
        values[r * 7 + c] = c < 3 ? row[c] : row[c] / n;
    }
    objects.push(object);
    tracks.push({ t, values, width: 7 });
    offsets.push({ position: object.center, rotation: [0, 0, 0, 1] });
  }
  return { objects, tracks, offsets };
}

/** Position blended between rows; the rotation held until its row, as the pose columns are. */
const KINDS: readonly SampleKind[] = [
  "linear",
  "linear",
  "linear",
  "step",
  "step",
  "step",
  "step",
];

/**
 * The box of object `index` at episode time `t`: its centre (the object's
 * pose times the declared centre offset) and orientation [x, y, z, w],
 * written into `out` (allocated once by the caller).
 */
export function simObjectBoxAt(
  track: SimObjectsTrack,
  index: number,
  t: number,
  out: {
    sample: Float64Array;
    position: Float64Array;
    quaternion: Float64Array;
  },
): void {
  const s = sampleAt(t, track.tracks[index], KINDS, out.sample);
  composePose(
    s,
    [s[3], s[4], s[5], s[6]],
    track.offsets[index],
    out.position,
    out.quaternion,
  );
}
