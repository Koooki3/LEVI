import { describe, expect, test } from "bun:test";
import type { SafetyLimits } from "../declarations";
import {
  angleInRange,
  checkPose,
  offsetFromRangeStart,
  safetyFromSiteView,
} from "../safety";

const LIMITS: SafetyLimits = {
  minZ: 0.025,
  maxXy: 0.85,
  rxRange: [1.5, 4.03],
  ryRange: [-0.74, 0.96],
  rzRange: [-2.44, 0.77],
  note: null,
};

describe("angle ranges are read modulo 2π, as the recording client reads them", () => {
  test("a roll near π is inside [1.5, 4.03] however it is wrapped", () => {
    for (const roll of [Math.PI, -Math.PI, 3.1, -3.1, 3.2 - 2 * Math.PI]) {
      expect(angleInRange(roll, [1.5, 4.03])).toBe(true);
    }
    expect(angleInRange(1.0, [1.5, 4.03])).toBe(false);
    expect(angleInRange(-1.0, [1.5, 4.03])).toBe(false); // = 5.28
  });

  test("the offset from the range's start is in [0, 2π)", () => {
    expect(offsetFromRangeStart(1.5, 1.5)).toBe(0);
    expect(offsetFromRangeStart(-Math.PI, 1.5)).toBeCloseTo(Math.PI - 1.5, 12);
    expect(offsetFromRangeStart(1.4, 1.5)).toBeCloseTo(2 * Math.PI - 0.1, 12);
  });

  test("an unwrapped angle more than a turn away is read modulo 2π too (raw.py unwraps)", () => {
    const TAU = 2 * Math.PI;
    expect(angleInRange(3.2 + TAU, [1.5, 4.03])).toBe(true);
    expect(angleInRange(3.2 + 2 * TAU, [1.5, 4.03])).toBe(true);
    expect(angleInRange(3.2 - 2 * TAU, [1.5, 4.03])).toBe(true);
    expect(angleInRange(1.0 + TAU, [1.5, 4.03])).toBe(false);
    expect(angleInRange(1.0 - 2 * TAU, [1.5, 4.03])).toBe(false);
    expect(offsetFromRangeStart(1.5 + TAU + 0.1, 1.5)).toBeCloseTo(0.1, 12);
    expect(offsetFromRangeStart(1.5 - 2 * TAU + 0.1, 1.5)).toBeCloseTo(0.1, 12);
  });

  test("the bounds themselves are inside; a value that is not a number claims nothing", () => {
    expect(angleInRange(4.03, [1.5, 4.03])).toBe(true);
    expect(angleInRange(1.5, [1.5, 4.03])).toBe(true);
    expect(angleInRange(NaN, [1.5, 4.03])).toBeNull();
  });
});

describe("checkPose", () => {
  test("every limit the block sets, for one pose", () => {
    expect(checkPose([0.4, -0.1, 0.2], [Math.PI, 0.1, -0.5], LIMITS)).toEqual([
      { name: "minZ", inside: true },
      { name: "maxXy", inside: true },
      { name: "rx", inside: true },
      { name: "ry", inside: true },
      { name: "rz", inside: true },
    ]);
    const below = checkPose([0.9, 0, 0.01], [0, 0.1, 1.5], LIMITS);
    expect(below.map((c) => c.inside)).toEqual([
      false,
      false,
      false,
      true,
      false,
    ]);
  });

  test("a limit the block does not set is not checked", () => {
    const floorOnly = {
      ...LIMITS,
      maxXy: null,
      rxRange: null,
      ryRange: null,
      rzRange: null,
    };
    expect(checkPose([0, 0, 0.1], null, floorOnly)).toEqual([
      { name: "minZ", inside: true },
    ]);
  });
});

describe("safetyFromSiteView (the robot studio's source)", () => {
  const site = {
    schema: "levi.marvel0.site_view.v1",
    safety: {
      min_z_floor: 0.025,
      min_z_default: 0.03,
      max_xy: 0.85,
      max_step_m: 0.1,
      max_step_rad: 0.35,
      rx_range: [1.5, 4.03],
      ry_range: [-0.74, 0.96],
      rz_range: [-2.44, 0.77],
      binarize_gripper: true,
    },
  };
  test("the site's limits, with its default floor or, if asked, the lowest one a run may set", () => {
    expect(safetyFromSiteView(site)).toEqual({ ...LIMITS, minZ: 0.03 });
    expect(safetyFromSiteView(site, { minZ: "floor" })!.minZ).toBe(0.025);
  });
  test("a view without the block gives nothing", () => {
    expect(
      safetyFromSiteView({ schema: "levi.marvel0.site_view.v1" }),
    ).toBeNull();
    expect(safetyFromSiteView(null)).toBeNull();
  });
});
