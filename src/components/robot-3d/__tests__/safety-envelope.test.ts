import { describe, expect, test } from "bun:test";
import * as THREE from "three";
import type { SafetyLimits } from "@/lib/replay/declarations";
import { WALL_HEIGHT, createSafetyEnvelope } from "../safety-envelope";

const LIMITS: SafetyLimits = {
  minZ: 0.025,
  maxXy: 0.85,
  rxRange: [1.5, 4.03],
  ryRange: [-0.74, 0.96],
  rzRange: [-2.44, 0.77],
  note: null,
};
const named = (group: THREE.Group, name: string) =>
  group.children.find((child) => child.name === name);
const points = (object: THREE.Object3D | undefined) => {
  const attribute = (object as THREE.LineSegments).geometry.getAttribute(
    "position",
  );
  return Array.from({ length: attribute.count }, (_, i) => [
    attribute.getX(i),
    attribute.getY(i),
    attribute.getZ(i),
  ]);
};

describe("createSafetyEnvelope", () => {
  test("the min_z floor: a plane at min_z over the |x|, |y| <= max_xy square", () => {
    const envelope = createSafetyEnvelope(LIMITS);
    const floor = named(envelope.group, "min-z") as THREE.Mesh;
    expect(floor.position.z).toBeCloseTo(0.025, 9);
    const box = new THREE.Box3().setFromObject(floor);
    expect(box.min.x).toBeCloseTo(-0.85, 6);
    expect(box.max.x).toBeCloseTo(0.85, 6);
    expect(box.min.y).toBeCloseTo(-0.85, 6);
    expect(box.max.y).toBeCloseTo(0.85, 6);
    envelope.dispose();
  });

  test("the square: its outline at the floor and at the wall top, and the four corners", () => {
    const square = points(named(createSafetyEnvelope(LIMITS).group, "max-xy"));
    expect(square).toHaveLength(24); // 12 segments
    for (const [x, y, z] of square) {
      expect(Math.max(Math.abs(x), Math.abs(y))).toBeCloseTo(0.85, 6);
      expect(
        [0.025, 0.025 + WALL_HEIGHT].some((h) => Math.abs(z - h) < 1e-6),
      ).toBe(true);
    }
  });

  test("only what the block sets is drawn", () => {
    const floorOnly = createSafetyEnvelope({ ...LIMITS, maxXy: null });
    expect(named(floorOnly.group, "max-xy")).toBeUndefined();
    const plane = named(floorOnly.group, "min-z") as THREE.Mesh;
    // the backdrop grid's size when no square is set
    expect(new THREE.Box3().setFromObject(plane).max.x).toBeCloseTo(1, 6);
    const squareOnly = createSafetyEnvelope({ ...LIMITS, minZ: null });
    expect(named(squareOnly.group, "min-z")).toBeUndefined();
    expect(
      Math.min(...points(named(squareOnly.group, "max-xy")).map((p) => p[2])),
    ).toBe(0);
  });

  test("dispose can be called twice", () => {
    const envelope = createSafetyEnvelope(LIMITS);
    expect(() => {
      envelope.dispose();
      envelope.dispose();
    }).not.toThrow();
  });
});
