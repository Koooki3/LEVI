import { describe, expect, test } from "bun:test";
import { GRIPPER_CLOSED_SERIES, GRIPPER_OPEN_SERIES } from "../frames";
import { ENVELOPE_SERIES } from "../safety";
import {
  SIM_OBJECT_SERIES,
  parseSimObjectDeclarations,
  parseSimObjectsFile,
  parseSimulation,
  simObjectBoxAt,
  simObjectSeries,
  simObjectsFile,
} from "../sim-objects";

// The declarations and the side file as levi/conversion/sim_objects.py writes
// them (tests/test_conversion_sim_objects.py checks the writer's side).
const DECLARED = [
  {
    name: "purple_eggplant",
    label: "tennis ball",
    role: "task",
    extents: [0.0675, 0.0675, 0.0675],
    center: [0, 0, 0.03375],
    extents_assumed: false,
  },
  {
    name: "distractor_0",
    label: "lemon",
    role: "distractor",
    extents: [0.06, 0.08, 0.06],
    center: [0, 0, 0],
    extents_assumed: true,
  },
];
const turn = (angle: number) => [
  0,
  0,
  Math.sin(angle / 2),
  Math.cos(angle / 2),
];
const FILE = {
  schema: "levi.sim_objects.v1",
  episode_index: 4,
  rows: 3,
  quaternion: "xyzw",
  timestamp: [0, 0.1, 0.2],
  objects: {
    purple_eggplant: [
      [0.4, 0.2, 0, ...turn(0)],
      [0.5, 0.2, 0.1, ...turn(Math.PI / 2)],
      [0.6, 0.2, 0.2, ...turn(Math.PI)],
    ],
    distractor_0: [
      [0.3, -0.2, 0, 0, 0, 0, 2],
      [0.3, -0.2, 0, 0, 0, 0, 2],
      [0.3, -0.2, 0, 0, 0, 0, 2],
    ],
  },
};
const box = () => ({
  sample: new Float64Array(7),
  position: new Float64Array(3),
  quaternion: new Float64Array(4),
});

describe("parseSimObjectDeclarations", () => {
  test("names, words, roles, boxes and the placeholder flag", () => {
    const parsed = parseSimObjectDeclarations(DECLARED);
    expect(parsed).toEqual([
      {
        name: "purple_eggplant",
        label: "tennis ball",
        role: "task",
        extents: [0.0675, 0.0675, 0.0675],
        center: [0, 0, 0.03375],
        extentsAssumed: false,
      },
      {
        name: "distractor_0",
        label: "lemon",
        role: "distractor",
        extents: [0.06, 0.08, 0.06],
        center: [0, 0, 0],
        extentsAssumed: true,
      },
    ]);
  });

  test("read, not repaired: no size, a size that is not metres, an odd role, a bad name", () => {
    const parsed = parseSimObjectDeclarations([
      { name: "a", extents: null },
      { name: "b", extents: [0.1, 0.1, 50] },
      { name: "c", extents: [0.1, -0.1, 0.1] },
      { name: "d", extents: [0.1, 0.1, 0.1], role: "boss" },
      { name: "two words", extents: [0.1, 0.1, 0.1] },
      { name: "a", extents: [0.1, 0.1, 0.1] }, // a second "a"
      "not an object",
    ]);
    expect(parsed.map((o) => o.name)).toEqual(["a", "b", "c", "d"]);
    expect(parsed.slice(0, 3).every((o) => o.extents === null)).toBe(true);
    expect(parsed[3].role).toBe("object");
    expect(parsed[3].label).toBe("d");
    expect(parseSimObjectDeclarations(undefined)).toEqual([]);
  });
});

describe("parseSimulation", () => {
  test("what the conversion keeps of metadata.json sim", () => {
    expect(
      parseSimulation({
        source: "simbench",
        run: "pi05_xval",
        task: "xv_tennis_white_d0",
        outcome: "timeout",
        seed: 36142000,
        max_progress: 0.5,
        success: false,
      }),
    ).toEqual({
      source: "simbench",
      run: "pi05_xval",
      task: "xv_tennis_white_d0",
      outcome: "timeout",
      seed: 36142000,
      maxProgress: 0.5,
      success: false,
    });
  });

  test("an empty block is still a simulation; none is none", () => {
    expect(parseSimulation({})).toEqual({
      source: null,
      run: null,
      task: null,
      outcome: null,
      seed: null,
      maxProgress: null,
      success: null,
    });
    expect(parseSimulation(undefined)).toBeNull();
    expect(parseSimulation({ max_progress: 3 })!.maxProgress).toBeNull();
  });
});

describe("parseSimObjectsFile", () => {
  const declared = parseSimObjectDeclarations(DECLARED);

  test("one track per declared object, quaternions normalised", () => {
    const track = parseSimObjectsFile(FILE, declared)!;
    expect(track.objects.map((o) => o.name)).toEqual([
      "purple_eggplant",
      "distractor_0",
    ]);
    expect(Array.from(track.tracks[0].t)).toEqual([0, 0.1, 0.2]);
    expect(Array.from(track.tracks[1].values.slice(3, 7))).toEqual([
      0, 0, 0, 1,
    ]);
  });

  test("an object of the file the dataset does not declare is not drawn", () => {
    const track = parseSimObjectsFile(FILE, declared.slice(0, 1))!;
    expect(track.objects.map((o) => o.name)).toEqual(["purple_eggplant"]);
  });

  test("anything malformed: no objects at all", () => {
    const broken = [
      { ...FILE, schema: "levi.sim_objects.v2" },
      { ...FILE, quaternion: "wxyz" },
      { ...FILE, timestamp: [0, 0.2, 0.1] },
      { ...FILE, timestamp: [] },
      {
        ...FILE,
        objects: {
          ...FILE.objects,
          distractor_0: FILE.objects.distractor_0.slice(1),
        },
      },
      {
        ...FILE,
        objects: {
          ...FILE.objects,
          purple_eggplant: [
            [0, 0, 0, 0, 0, 0, 0],
            ...FILE.objects.purple_eggplant.slice(1),
          ],
        },
      },
      {
        ...FILE,
        objects: {
          ...FILE.objects,
          purple_eggplant: [
            [0, 0, null, 0, 0, 0, 1],
            ...FILE.objects.purple_eggplant.slice(1),
          ],
        },
      },
      null,
    ];
    for (const value of broken)
      expect(parseSimObjectsFile(value, declared)).toBeNull();
  });
});

describe("simObjectBoxAt", () => {
  const track = parseSimObjectsFile(
    FILE,
    parseSimObjectDeclarations(DECLARED),
  )!;

  test("the box centre is the declared offset in the object frame", () => {
    const out = box();
    simObjectBoxAt(track, 0, 0.1, out);
    expect(out.position[0]).toBeCloseTo(0.5, 9);
    expect(out.position[1]).toBeCloseTo(0.2, 9);
    expect(out.position[2]).toBeCloseTo(0.1 + 0.03375, 9);
    // turned about z: the z offset stays on z
    expect(Array.from(out.quaternion).map((v) => +v.toFixed(9))).toEqual(
      turn(Math.PI / 2).map((v) => +v.toFixed(9)),
    );
  });

  test("between rows: the position is blended, the rotation held until its row", () => {
    const out = box();
    simObjectBoxAt(track, 0, 0.05, out);
    expect(out.position[0]).toBeCloseTo(0.45, 9);
    expect(out.quaternion[2]).toBeCloseTo(0, 9);
    expect(out.quaternion[3]).toBeCloseTo(1, 9);
    simObjectBoxAt(track, 0, 5, out); // after the last row: the last row
    expect(out.position[0]).toBeCloseTo(0.6, 9);
  });
});

test("the side file of an episode", () => {
  expect(simObjectsFile(4)).toBe("meta/levi_sim_objects/episode_000004.json");
  expect(simObjectsFile(1234567)).toBe(
    "meta/levi_sim_objects/episode_1234567.json",
  );
});

test("the boxes' colours are not the state, action, gripper or envelope slots", () => {
  const taken = new Set([
    0,
    1,
    GRIPPER_OPEN_SERIES,
    GRIPPER_CLOSED_SERIES,
    ENVELOPE_SERIES,
  ]);
  for (const slot of SIM_OBJECT_SERIES) expect(taken.has(slot)).toBe(false);
  expect(simObjectSeries(0)).toBe(SIM_OBJECT_SERIES[0]);
  expect(simObjectSeries(SIM_OBJECT_SERIES.length)).toBe(SIM_OBJECT_SERIES[0]);
});
