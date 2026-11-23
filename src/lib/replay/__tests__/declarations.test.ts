import { describe, expect, test } from "bun:test";
import { Euler, Matrix4, Quaternion, Vector3 } from "three";
import {
  FR3_JOINT_LIMITS,
  forwardPose,
} from "@/lib/robot-studio/fr3-kinematics";
import {
  NO_DECLARATIONS,
  episodeDeclarations,
  parseReplayMeta,
} from "../declarations";
import { detectFr3Replay } from "../fr3-columns";
import { buildReplayData } from "../frames";
import { quaternionFromRpy, type Quat } from "../pose";
import { createReplaySampler } from "../sampler";

// The record levi/conversion/replay_meta.py writes (tests/test_conversion_replay_meta.py
// pins the Python side of the same layout).
const SAFETY = {
  min_z: 0.025,
  max_xy: 0.85,
  max_step_m: 0.1,
  max_step_rad: 0.35,
  rx_range: [1.5, 4.03],
  ry_range: [-0.74, 0.96],
  rz_range: [-2.44, 0.77],
  binarize_gripper: true,
  note: "Poses are commanded and recorded in the Desk 'Franka Hand' TCP frame.",
};
const RECORD = {
  schema: "levi.replay.v1",
  pose_features: ["observation.state", "action"],
  gripper: {
    features: ["observation.state", "action"],
    name: "gripper",
    meaning: "command",
    open: 1.0,
    closed: 0.0,
  },
  ee_frames: {
    franka_hand_tcp: {
      parent: "fr3_link8",
      xyz: [0, 0, 0.1034],
      rpy: [0, 0, -Math.PI / 4],
    },
  },
  safety: [SAFETY, { ...SAFETY, min_z: 0.05 }],
  episodes: {
    "0": { ee_frame: "franka_hand_tcp", safety: 0 },
    "1": { ee_frame: "franka_hand_tcp", safety: 1 },
    "2": { ee_frame: "robotiq_fingertip_guess" },
  },
};

const close = (a: ArrayLike<number>, b: ArrayLike<number>, digits = 6) => {
  expect(a.length).toBe(b.length);
  for (let i = 0; i < a.length; i++) expect(a[i]).toBeCloseTo(b[i], digits);
};
const sameRotation = (a: ArrayLike<number>, b: ArrayLike<number>) => {
  const dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];
  expect(Math.abs(dot)).toBeCloseTo(1, 12);
};

describe("parseReplayMeta / episodeDeclarations", () => {
  const meta = parseReplayMeta(RECORD)!;

  test("a declared, known frame comes with its transform from the flange", () => {
    const first = episodeDeclarations(meta, 0);
    expect(first.eeFrameName).toBe("franka_hand_tcp");
    expect(first.eeFrame!.name).toBe("franka_hand_tcp");
    close(first.eeFrame!.position, [0, 0, 0.1034], 12);
    sameRotation(
      first.eeFrame!.rotation,
      quaternionFromRpy(0, 0, -Math.PI / 4),
    );
  });

  test("each episode has its own safety block", () => {
    expect(episodeDeclarations(meta, 0).safety).toEqual({
      minZ: 0.025,
      maxXy: 0.85,
      rxRange: [1.5, 4.03],
      ryRange: [-0.74, 0.96],
      rzRange: [-2.44, 0.77],
      note: SAFETY.note,
    });
    expect(episodeDeclarations(meta, 1).safety!.minZ).toBe(0.05);
  });

  test("an unknown frame is a name without a transform; an unlisted episode declares nothing of its own", () => {
    const unknown = episodeDeclarations(meta, 2);
    expect(unknown.eeFrameName).toBe("robotiq_fingertip_guess");
    expect(unknown.eeFrame).toBeNull();
    expect(unknown.safety).toBeNull();
    const unlisted = episodeDeclarations(meta, 7);
    expect(unlisted.eeFrame).toBeNull();
    expect(unlisted.eeFrameName).toBeNull();
    // the dataset-wide gripper declaration still holds
    expect(unlisted.gripperCommandKeys).toEqual([
      "observation.state | gripper",
      "action | gripper",
    ]);
  });

  test("anything else declares nothing", () => {
    expect(parseReplayMeta(null)).toBeNull();
    expect(parseReplayMeta({ ...RECORD, schema: "levi.replay.v2" })).toBeNull();
    expect(episodeDeclarations(null, 0)).toBe(NO_DECLARATIONS);
    // a frame on another parent, a bad transform, a reversed range
    const odd = parseReplayMeta({
      ...RECORD,
      ee_frames: {
        franka_hand_tcp: {
          parent: "panda_link8",
          xyz: [0, 0, 0.1],
          rpy: [0, 0, 0],
        },
        other: { parent: "fr3_link8", xyz: [0, 0], rpy: [0, 0, 0] },
      },
      safety: [{ ...SAFETY, rx_range: [4, 1.5], min_z: "0.02" }, "nonsense"],
      episodes: { "0": { ee_frame: "franka_hand_tcp", safety: 1 }, x: {} },
    })!;
    const first = episodeDeclarations(odd, 0);
    expect(first.eeFrame).toBeNull();
    expect(first.eeFrameName).toBe("franka_hand_tcp");
    expect(first.safety).toBeNull(); // block 1 did not parse
    expect(odd.safety[0]!.rxRange).toBeNull();
    expect(odd.safety[0]!.minZ).toBeNull();
    expect(odd.safety[0]!.maxXy).toBe(0.85);
  });
});

// D4: in joints mode the arm's flange and a pose action in franka_hand_tcp
// are 103.4 mm apart; with the frame declared the replay compares the action
// with the same point computed from the joints.
const jointNames = Array.from({ length: 7 }, (_, i) => `joint_${i + 1}`);
const poseNames = ["x", "y", "z", "rx", "ry", "rz"];
const mid = (c: number) =>
  (FR3_JOINT_LIMITS[c].lower + FR3_JOINT_LIMITS[c].upper) / 2;
const joint = (i: number, c: number) => mid(c) + i * 0.03;
/** franka_hand_tcp of a joints row, independently of the replay code: three's matrices. */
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
  // raw.py roll/pitch/yaw = three's "ZYX" order (pose.ts)
  const rpy = new Euler().setFromQuaternion(quaternion, "ZYX");
  return {
    position: position.toArray(),
    quaternion: quaternion.toArray() as Quat,
    rpy: [rpy.x, rpy.y, rpy.z],
  };
}
function fr3Episode() {
  const rows = Array.from({ length: 6 }, (_, i) => {
    const q = jointNames.map((_, c) => joint(i, c));
    const tcp = handTcp(q);
    const row: Record<string, number> = { timestamp: i * 0.1 };
    jointNames.forEach((name, c) => {
      row[`observation.joint_positions | ${name}`] = q[c];
    });
    poseNames.forEach((name, k) => {
      const value = k < 3 ? tcp.position[k] : tcp.rpy[k - 3];
      row[`observation.state | ${name}`] = value;
      row[`action | ${name}`] = value; // the action is this row's own pose
    });
    return { row, tcp };
  });
  const flat = [
    "timestamp",
    ...jointNames.map((n) => `observation.joint_positions | ${n}`),
    ...poseNames.map((n) => `observation.state | ${n}`),
    ...poseNames.map((n) => `action | ${n}`),
  ];
  const detection = detectFr3Replay({ robot_type: "franka_fr3" }, flat);
  expect(detection.mode).toBe("joints");
  expect(detection.actionMode).toBe("pose");
  return {
    detection,
    rows: rows.map((r) => r.row),
    tcp: rows.map((r) => r.tcp),
  };
}

describe("joints mode with a declared frame (D4)", () => {
  test("the state's end effector is the declared frame, and it coincides with an FK-consistent pose action", () => {
    const { detection, rows, tcp } = fr3Episode();
    const declared = episodeDeclarations(parseReplayMeta(RECORD), 0);
    const data = buildReplayData(detection, rows, declared)!;
    const sampler = createReplaySampler(data);
    for (const [i, expected] of tcp.entries()) {
      const frame = sampler.at(i * 0.1);
      close(frame.position, expected.position, 6);
      close(frame.position, frame.actionPosition, 6);
      sameRotation(frame.quaternion, expected.quaternion);
      sameRotation(frame.quaternion, frame.actionQuaternion);
    }
    // the trail and the path are that point too
    const path = sampler.path();
    close(path.subarray(3, 6), tcp[1].position, 5);
  });

  test("without a declaration the end effector stays the flange, 103.4 mm away from the action", () => {
    const { detection, rows } = fr3Episode();
    const sampler = createReplaySampler(buildReplayData(detection, rows)!);
    const frame = sampler.at(0.2);
    const gap = Math.hypot(
      frame.position[0] - frame.actionPosition[0],
      frame.position[1] - frame.actionPosition[1],
      frame.position[2] - frame.actionPosition[2],
    );
    expect(gap).toBeCloseTo(0.1034, 6);
  });
});

describe("parseReplayMeta: a simulated episode", () => {
  // replay_meta.record with sim_objects.py's keys (tests/test_conversion_sim_objects.py).
  const SIM_RECORD = {
    ...RECORD,
    sim_objects: {
      file: "meta/levi_sim_objects/episode_{episode_index:06d}.json",
      schema: "levi.sim_objects.v1",
      quaternion: "xyzw",
    },
    episodes: {
      ...RECORD.episodes,
      "3": {
        ee_frame: "franka_hand_tcp",
        simulation: { source: "simbench", task: "xv", outcome: "timeout" },
        objects: [
          {
            name: "red_white_block",
            label: "block",
            role: "task",
            extents: [0.047, 0.0314, 0.031],
            center: [0, 0, 0],
            extents_assumed: false,
          },
        ],
      },
      "4": {
        simulation: {},
        objects_error: "sim_object_poses.csv: missing columns ['qw']",
      },
    },
  };

  test("the simulation, its objects and why objects were left out", () => {
    const meta = parseReplayMeta(SIM_RECORD);
    const three = episodeDeclarations(meta, 3);
    expect(three.simulation!.outcome).toBe("timeout");
    expect(three.simObjects.map((o) => o.name)).toEqual(["red_white_block"]);
    expect(three.eeFrame!.name).toBe("franka_hand_tcp");
    const four = episodeDeclarations(meta, 4);
    expect(four.simulation).not.toBeNull();
    expect(four.simObjects).toEqual([]);
    expect(four.simObjectsError).toContain("missing columns");
  });

  test("objects are drawn only from side files of the schema the viewer reads", () => {
    const meta = parseReplayMeta({
      ...SIM_RECORD,
      sim_objects: { ...SIM_RECORD.sim_objects, schema: "levi.sim_objects.v9" },
    });
    expect(episodeDeclarations(meta, 3).simObjects).toEqual([]);
    expect(episodeDeclarations(meta, 3).simulation).not.toBeNull();
  });

  test("a real capture's record declares no simulation", () => {
    const meta = parseReplayMeta(RECORD);
    for (const episode of [0, 2, 7]) {
      const found = episodeDeclarations(meta, episode);
      expect(found.simulation).toBeNull();
      expect(found.simObjects).toEqual([]);
      expect(found.simObjectsError).toBeNull();
    }
    expect(NO_DECLARATIONS.simulation).toBeNull();
  });
});
