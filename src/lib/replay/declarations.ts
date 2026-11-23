// What a dataset declares about its own poses (and, for a simulation, its
// objects: sim-objects.ts), for the 3D replay:
// `meta/levi_replay.json`, written by `levi/conversion/replay_meta.py` (a
// conversion or browsing view of a raw capture; other datasets have none).
//
// The columns alone never say which frame a pose is in or what limits the
// robot enforced while it recorded; the capture's `metadata.json` does, and the
// conversion carries that here. Parsed and checked, never inferred: anything
// malformed is left out, and a dataset without the file declares nothing.
// Pure: no fetch (the panel loads the file, `use-replay-declarations.ts`).
import { FR3_FLANGE_FRAME } from "@/lib/robot-studio/fr3-kinematics";
import { CHART_CONFIG } from "@/utils/constants";
import { quaternionFromRpy, type RigidTransform } from "./pose";
import {
  SIM_OBJECTS_SCHEMA,
  parseSimObjectDeclarations,
  parseSimulation,
  type SimObjectDeclaration,
  type SimulationInfo,
} from "./sim-objects";

export const REPLAY_META_FILE = "meta/levi_replay.json";
export const REPLAY_META_SCHEMA = "levi.replay.v1";

/** A declared end-effector frame with its transform from the FR3 flange. */
export interface EeFrame extends RigidTransform {
  /** As declared, e.g. `franka_hand_tcp`. */
  name: string;
}

/**
 * The limits the recording client enforced on the end-effector pose (metres,
 * radians), in the frame of the recorded pose. Angle ranges are read modulo
 * 2π, as the client checks them (`levi/automatic/fr3_run.py`).
 */
export interface SafetyLimits {
  minZ: number | null;
  maxXy: number | null;
  rxRange: [number, number] | null;
  ryRange: [number, number] | null;
  rzRange: [number, number] | null;
  note: string | null;
}

export interface EpisodeDeclarations {
  /** The frame of the pose columns, when declared with a transform the viewer can use. */
  eeFrame: EeFrame | null;
  /** The declared frame name (null: none declared); set even when the transform is unknown. */
  eeFrameName: string | null;
  safety: SafetyLimits | null;
  /**
   * Flat keys (`"<feature> | <name>"`) whose values are the open = 1 /
   * closed = 0 gripper command, as the dataset declares for every episode.
   */
  gripperCommandKeys: readonly string[];
  /** The episode is a simulation (`metadata.json` `sim`), with what it says; null for a real capture. */
  simulation: SimulationInfo | null;
  /**
   * The simulated objects whose poses are in the side file
   * (`sim-objects.ts`); empty when none are declared or the dataset does not
   * declare side files of the schema the viewer reads.
   */
  simObjects: readonly SimObjectDeclaration[];
  /** Why the conversion left this episode's objects out, as it says. */
  simObjectsError: string | null;
}

export const NO_DECLARATIONS: EpisodeDeclarations = Object.freeze({
  eeFrame: null,
  eeFrameName: null,
  safety: null,
  gripperCommandKeys: Object.freeze([]) as readonly string[],
  simulation: null,
  simObjects: Object.freeze([]) as readonly SimObjectDeclaration[],
  simObjectsError: null,
});

interface EpisodeEntry {
  eeFrame: string | null;
  safety: number | null;
  simulation: SimulationInfo | null;
  objects: SimObjectDeclaration[];
  objectsError: string | null;
}

export interface ReplayMeta {
  frames: ReadonlyMap<string, EeFrame>;
  /** Indexed as in the file: a block that did not parse stays as null. */
  safety: readonly (SafetyLimits | null)[];
  episodes: ReadonlyMap<number, EpisodeEntry>;
  gripperCommandKeys: readonly string[];
  /** The dataset declares object side files of the schema the viewer reads. */
  simObjectsFiles: boolean;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const finite = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);
const triple = (value: unknown): [number, number, number] | null =>
  Array.isArray(value) && value.length === 3 && value.every(finite)
    ? [value[0], value[1], value[2]]
    : null;
const range = (value: unknown): [number, number] | null =>
  Array.isArray(value) &&
  value.length === 2 &&
  value.every(finite) &&
  value[0] <= value[1]
    ? [value[0], value[1]]
    : null;

function parseFrame(name: string, value: unknown): EeFrame | null {
  if (!isRecord(value) || value.parent !== FR3_FLANGE_FRAME) return null;
  const xyz = triple(value.xyz);
  const rpy = triple(value.rpy);
  if (!xyz || !rpy) return null;
  return { name, position: xyz, rotation: quaternionFromRpy(...rpy) };
}

function parseSafety(value: unknown): SafetyLimits | null {
  if (!isRecord(value)) return null;
  const limits: SafetyLimits = {
    minZ: finite(value.min_z) ? value.min_z : null,
    maxXy: finite(value.max_xy) && value.max_xy > 0 ? value.max_xy : null,
    rxRange: range(value.rx_range),
    ryRange: range(value.ry_range),
    rzRange: range(value.rz_range),
    note:
      typeof value.note === "string" && value.note.trim()
        ? value.note.trim()
        : null,
  };
  const any =
    limits.minZ !== null ||
    limits.maxXy !== null ||
    limits.rxRange ||
    limits.ryRange ||
    limits.rzRange;
  return any ? limits : null;
}

/** The file's content, checked; null when it is not a levi.replay.v1 record. */
export function parseReplayMeta(value: unknown): ReplayMeta | null {
  if (!isRecord(value) || value.schema !== REPLAY_META_SCHEMA) return null;
  const frames = new Map<string, EeFrame>();
  if (isRecord(value.ee_frames)) {
    for (const [name, frame] of Object.entries(value.ee_frames)) {
      const parsed = parseFrame(name, frame);
      if (parsed) frames.set(name, parsed);
    }
  }
  const safety = Array.isArray(value.safety)
    ? value.safety.map(parseSafety)
    : [];
  const episodes = new Map<number, EpisodeEntry>();
  if (isRecord(value.episodes)) {
    for (const [key, entry] of Object.entries(value.episodes)) {
      const index = Number(key);
      if (!Number.isInteger(index) || index < 0 || !isRecord(entry)) continue;
      const block = entry.safety;
      episodes.set(index, {
        eeFrame:
          typeof entry.ee_frame === "string" && entry.ee_frame.trim()
            ? entry.ee_frame.trim()
            : null,
        safety:
          Number.isInteger(block) &&
          (block as number) >= 0 &&
          safety[block as number]
            ? (block as number)
            : null,
        simulation: parseSimulation(entry.simulation),
        objects: parseSimObjectDeclarations(entry.objects),
        objectsError:
          typeof entry.objects_error === "string" && entry.objects_error.trim()
            ? entry.objects_error.trim().slice(0, 300)
            : null,
      });
    }
  }
  const gripperCommandKeys: string[] = [];
  const gripper = value.gripper;
  if (
    isRecord(gripper) &&
    gripper.meaning === "command" &&
    gripper.open === 1 &&
    gripper.closed === 0 &&
    typeof gripper.name === "string" &&
    Array.isArray(gripper.features)
  ) {
    for (const feature of gripper.features)
      if (typeof feature === "string")
        gripperCommandKeys.push(
          `${feature}${CHART_CONFIG.SERIES_NAME_DELIMITER}${gripper.name}`,
        );
  }
  const simObjectsFiles =
    isRecord(value.sim_objects) &&
    value.sim_objects.schema === SIM_OBJECTS_SCHEMA &&
    value.sim_objects.quaternion === "xyzw";
  return { frames, safety, episodes, gripperCommandKeys, simObjectsFiles };
}

/** What one episode declares; an episode the file does not list declares nothing of its own. */
export function episodeDeclarations(
  meta: ReplayMeta | null,
  episode: number | null | undefined,
): EpisodeDeclarations {
  if (!meta) return NO_DECLARATIONS;
  const entry =
    episode === null || episode === undefined
      ? undefined
      : meta.episodes.get(episode);
  const name = entry?.eeFrame ?? null;
  const safety =
    entry?.safety !== null && entry?.safety !== undefined
      ? (meta.safety[entry.safety] ?? null)
      : null;
  return {
    eeFrame: name ? (meta.frames.get(name) ?? null) : null,
    eeFrameName: name,
    safety,
    gripperCommandKeys: meta.gripperCommandKeys,
    simulation: entry?.simulation ?? null,
    simObjects: meta.simObjectsFiles ? (entry?.objects ?? []) : [],
    simObjectsError: entry?.objectsError ?? null,
  };
}
