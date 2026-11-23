import { describe, expect, test } from "bun:test";
import { FR3_JOINT_LIMITS } from "@/lib/robot-studio/fr3-kinematics";
import { ROBOTIQ_STROKE_M } from "@/lib/robot-studio/robotiq-2f85";
import { detectFr3Replay } from "../fr3-columns";
import { NO_DECLARATIONS } from "../declarations";
import { SAMPLED_ROW_COUNT, buildReplayData, gripperLevel } from "../frames";

// What the replay says the data means: the readout's recorded values, the
// action checked against the next state, and how open the gripper is.
const keys = (feature: string, names: readonly string[]) =>
  names.map((name) => `${feature} | ${name}`);
const poseNames = ["x", "y", "z", "rx", "ry", "rz"];
const jointNames = Array.from({ length: 7 }, (_, i) => `joint_${i + 1}`);
const mid = (c: number) =>
  (FR3_JOINT_LIMITS[c].lower + FR3_JOINT_LIMITS[c].upper) / 2;

/** LEVI's conversion: state x..rz + gripper; the action is the next state (last row repeated). */
function conversionRows(n: number, actionOf?: (i: number) => number[]) {
  const state = (i: number) => [
    0.3 + i * 0.01,
    0,
    0.4,
    3,
    0.1,
    -0.2 + i * 0.001,
  ];
  return Array.from({ length: n }, (_, i) => {
    const row: Record<string, number> = { timestamp: i * 0.1 };
    poseNames.forEach((name, c) => {
      row[`observation.state | ${name}`] = state(i)[c];
    });
    const action = actionOf ? actionOf(i) : state(Math.min(i + 1, n - 1));
    poseNames.forEach((name, c) => {
      row[`action | ${name}`] = action[c];
    });
    row["observation.state | gripper"] = i < n / 2 ? 1 : 0;
    return row;
  });
}
const conversionDetection = detectFr3Replay({ robot_type: "generic_arm" }, [
  "timestamp",
  ...keys("observation.state", [...poseNames, "gripper"]),
  ...keys("action", poseNames),
]);

describe("action against the next state", () => {
  test("the detection pairs each action column with the observation.state column of its name", () => {
    expect(conversionDetection.actionPairCols).toEqual(
      keys("observation.state", poseNames),
    );
  });

  test("action[t] == state[t + 1] in every row: next-state, with the rows compared", () => {
    const data = buildReplayData(conversionDetection, conversionRows(10))!;
    expect(data.actionCheck).toEqual({ kind: "next-state", rows: 9 });
  });

  test("an action that is not the next state is counted, not hidden", () => {
    const data = buildReplayData(
      conversionDetection,
      conversionRows(10, (i) => [0.5, 0, 0.4, 3, 0.1, -0.2 + i * 0.002]),
    )!;
    expect(data.actionCheck).toEqual({
      kind: "differs",
      rows: 9,
      differing: 9,
    });
  });

  test("one row off is enough to say so", () => {
    const rows = conversionRows(10);
    rows[4]["action | z"] += 1e-6;
    expect(buildReplayData(conversionDetection, rows)!.actionCheck).toEqual({
      kind: "differs",
      rows: 9,
      differing: 1,
    });
  });

  test("a possibly thinned episode is not checked (neighbouring rows are not neighbouring frames)", () => {
    const data = buildReplayData(
      conversionDetection,
      conversionRows(SAMPLED_ROW_COUNT),
    )!;
    expect(data.actionCheck).toEqual({ kind: "unchecked", reason: "thinned" });
  });

  test("without state columns of the action's names there is nothing to compare", () => {
    const detection = detectFr3Replay({ robot_type: "fr3" }, [
      "timestamp",
      ...keys("observation.joint_positions", jointNames),
      ...keys("action", poseNames),
    ]);
    expect(detection.actionPairCols).toEqual([]);
    const rows = Array.from({ length: 4 }, (_, i) => ({
      timestamp: i,
      ...Object.fromEntries(
        jointNames.map((n, c) => [
          `observation.joint_positions | ${n}`,
          mid(c),
        ]),
      ),
      ...Object.fromEntries(poseNames.map((n) => [`action | ${n}`, 0.1])),
    }));
    expect(buildReplayData(detection, rows)!.actionCheck).toEqual({
      kind: "unchecked",
      reason: "no-columns",
    });
  });
});

describe("the readout's values are the recorded ones", () => {
  test("a joint beyond its limit is clamped for the arm, not in stateRaw", () => {
    const rows = Array.from({ length: 3 }, (_, i) => ({
      timestamp: i,
      ...Object.fromEntries(
        jointNames.map((n, c) => [
          `observation.state | ${n}`,
          c === 0 ? FR3_JOINT_LIMITS[0].upper + 0.05 : mid(c),
        ]),
      ),
    }));
    const data = buildReplayData(
      detectFr3Replay({ robot_type: "fr3" }, [
        "timestamp",
        ...keys("observation.state", jointNames),
      ]),
      rows,
    )!;
    expect(data.state.values[0]).toBe(FR3_JOINT_LIMITS[0].upper);
    expect(data.stateRaw[0]).toBeCloseTo(FR3_JOINT_LIMITS[0].upper + 0.05, 12);
  });
});

describe("a joint action needs a drawn arm (D10)", () => {
  test("pose state with a joint action: the action is not offered, since nothing would draw it", () => {
    const detection = detectFr3Replay({ robot_type: "fr3" }, [
      "timestamp",
      ...keys("observation.state", poseNames),
      ...keys("action", jointNames),
    ]);
    expect(detection.mode).toBe("pose");
    expect(detection.actionMode).toBe("joints");
    const rows = Array.from({ length: 4 }, (_, i) => ({
      timestamp: i,
      ...Object.fromEntries(
        poseNames.map((n) => [`observation.state | ${n}`, 0.1]),
      ),
      ...Object.fromEntries(
        jointNames.map((n, c) => [`action | ${n}`, mid(c)]),
      ),
    }));
    const data = buildReplayData(detection, rows)!;
    expect(data.actionMode).toBe("none");
    expect(data.action).toBeNull();
  });
});

describe("how open the gripper is", () => {
  test("LEVI's command as given, a measured width against the stroke, nothing for an unknown column", () => {
    expect(gripperLevel(1, "command")).toBe(1);
    expect(gripperLevel(0, "command")).toBe(0);
    expect(gripperLevel(ROBOTIQ_STROKE_M / 2, "width")).toBeCloseTo(0.5, 12);
    expect(gripperLevel(0.2, "width")).toBe(1);
    expect(gripperLevel(1, "unknown")).toBeNaN();
    expect(gripperLevel(NaN, "command")).toBeNaN();
    expect(gripperLevel(null, "command")).toBeNaN();
  });

  test("one level per state row; none when the column's meaning is unknown", () => {
    const data = buildReplayData(conversionDetection, conversionRows(6))!;
    expect(Array.from(data.gripperLevels!)).toEqual([1, 1, 1, 0, 0, 0]);
    const droid = detectFr3Replay({ robot_type: "franka_panda" }, [
      "timestamp",
      ...keys("observation.state", [...jointNames, "gripper"]),
    ]);
    const rows = Array.from({ length: 3 }, (_, i) => ({
      timestamp: i,
      ...Object.fromEntries(
        jointNames.map((n, c) => [`observation.state | ${n}`, mid(c)]),
      ),
      "observation.state | gripper": i,
    }));
    expect(buildReplayData(droid, rows)!.gripperLevels).toBeNull();
  });
});

describe("a gripper column the dataset declares to be LEVI's command", () => {
  // A browsing view with measured FR3 joints says franka_fr3, so robot_type
  // no longer tells that `gripper` is LEVI's open = 1 command;
  // meta/levi_replay.json does (declarations.ts, gripperCommandKeys).
  const detection = detectFr3Replay({ robot_type: "franka_fr3" }, [
    "timestamp",
    ...keys("observation.joint_positions", jointNames),
    ...keys("observation.state", [...poseNames, "gripper"]),
  ]);
  const rows = Array.from({ length: 4 }, (_, i) => ({
    timestamp: i,
    ...Object.fromEntries(
      jointNames.map((n, c) => [`observation.joint_positions | ${n}`, mid(c)]),
    ),
    ...Object.fromEntries(
      poseNames.map((n) => [`observation.state | ${n}`, 0.1]),
    ),
    "observation.state | gripper": i < 2 ? 1 : 0,
  }));

  test("declared: read as the command, with levels for the path's colours", () => {
    expect(detection.gripperKind).toBe("unknown");
    const data = buildReplayData(detection, rows, {
      ...NO_DECLARATIONS,
      gripperCommandKeys: ["observation.state | gripper", "action | gripper"],
    })!;
    expect(data.gripperKind).toBe("command");
    expect(Array.from(data.gripperLevels!)).toEqual([1, 1, 0, 0]);
  });

  test("not declared, or another column declared: still unknown, and nothing coloured", () => {
    for (const keysDeclared of [[], ["observation.other | gripper"]]) {
      const data = buildReplayData(detection, rows, {
        ...NO_DECLARATIONS,
        gripperCommandKeys: keysDeclared,
      })!;
      expect(data.gripperKind).toBe("unknown");
      expect(data.gripperLevels).toBeNull();
    }
  });

  test("a measured width is never relabelled a command", () => {
    const withWidth = detectFr3Replay({ robot_type: "franka_fr3" }, [
      "timestamp",
      ...keys("observation.joint_positions", jointNames),
      ...keys("observation.state", [...poseNames, "gripper"]),
      "observation.gripper_width | gripper_width",
    ]);
    const data = buildReplayData(
      withWidth,
      rows.map((row) => ({
        ...row,
        "observation.gripper_width | gripper_width": 0.04,
      })),
      {
        ...NO_DECLARATIONS,
        gripperCommandKeys: ["observation.state | gripper"],
      },
    )!;
    expect(data.gripperKind).toBe("width");
  });
});
