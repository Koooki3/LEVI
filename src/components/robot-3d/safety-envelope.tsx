"use client";
// The safety envelope a recording client enforced, drawn in 3D: the floor
// (`min_z`) as a faint plane over the |x|, |y| <= `max_xy` square, the square
// as an outline with walls up to WALL_HEIGHT above the floor, both in the
// robot base frame (fr3_link0), metres. Reusable: the episode replay mounts it
// from a dataset's per-episode block (declarations.ts), the robot studio can
// mount it from the site configuration (`safetyFromSiteView`, safety.ts). The
// angle ranges have no 3D shape here; `SafetyReadout` (safety-readout.tsx)
// shows them beside the scene.
//
// The limits apply to the point whose pose was recorded (the Desk "Franka
// Hand" TCP on the rig), not to the flange and not to the fingertips, which
// sit about 55 mm lower than that TCP: a scene must draw that point for the
// envelope to mean anything (the replay does so when the frame is declared).
import { useEffect, useMemo } from "react";
import * as THREE from "three";
import { mediaColor } from "@/components/viewer/data-palette";
import type { SafetyLimits } from "@/lib/replay/declarations";
import { ENVELOPE_SERIES } from "@/lib/replay/safety";
/** How far above the floor the walls are drawn (metres); not a limit. */
export const WALL_HEIGHT = 0.6;
/** The floor's half-size when no max_xy is set: the backdrop grid's (2 m). */
const NO_SQUARE_HALF = 1;

export interface SafetyEnvelopeObject {
  group: THREE.Group;
  dispose(): void;
}

/** Plain three: no React, no WebGL. Null parts are simply not drawn. */
export function createSafetyEnvelope(
  limits: SafetyLimits,
): SafetyEnvelopeObject {
  const group = new THREE.Group();
  group.name = "safety-envelope";
  const color = mediaColor(ENVELOPE_SERIES);
  const geometries: THREE.BufferGeometry[] = [];
  const materials: THREE.Material[] = [];
  const half = limits.maxXy ?? NO_SQUARE_HALF;
  const floor = limits.minZ ?? 0;

  if (limits.minZ !== null) {
    const plane = new THREE.PlaneGeometry(2 * half, 2 * half);
    const material = new THREE.MeshBasicMaterial({
      color,
      transparent: true,
      opacity: 0.12,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const mesh = new THREE.Mesh(plane, material);
    mesh.name = "min-z";
    mesh.position.set(0, 0, limits.minZ);
    group.add(mesh);
    geometries.push(plane);
    materials.push(material);
  }
  if (limits.maxXy !== null) {
    // The square at the floor and at the wall top, and the four corners.
    const corners = [
      [-half, -half],
      [half, -half],
      [half, half],
      [-half, half],
    ];
    const points: number[] = [];
    for (const z of [floor, floor + WALL_HEIGHT]) {
      corners.forEach(([x, y], i) => {
        const [nx, ny] = corners[(i + 1) % 4];
        points.push(x, y, z, nx, ny, z);
      });
    }
    for (const [x, y] of corners)
      points.push(x, y, floor, x, y, floor + WALL_HEIGHT);
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
      "position",
      new THREE.BufferAttribute(new Float32Array(points), 3),
    );
    const material = new THREE.LineBasicMaterial({
      color,
      transparent: true,
      opacity: 0.6,
    });
    const lines = new THREE.LineSegments(geometry, material);
    lines.name = "max-xy";
    group.add(lines);
    geometries.push(geometry);
    materials.push(material);
  }
  let disposed = false;
  return {
    group,
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const geometry of geometries) geometry.dispose();
      for (const material of materials) material.dispose();
    },
  };
}

/**
 * For inside a React Three Fiber `<Canvas>`: the envelope of `limits`, made
 * once per limits object and disposed with it. The scene draws on demand, so
 * a parent that changes `visible` asks for a redraw itself.
 */
export function SafetyEnvelope({
  limits,
  visible = true,
}: {
  limits: SafetyLimits;
  visible?: boolean;
}) {
  const envelope = useMemo(() => createSafetyEnvelope(limits), [limits]);
  useEffect(() => () => envelope.dispose(), [envelope]);
  return <primitive object={envelope.group} visible={visible} />;
}
