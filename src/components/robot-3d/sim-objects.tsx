"use client";
// The objects of a simulated episode in the 3D replay: one oriented box per
// object (`sim-objects.ts`), a translucent fill with solid edges in the
// object's data colour (dashed edges: a size the capture says it does not
// know), and its name above it. Drawn in the robot base frame, metres, like
// the trail and the safety envelope. The scene poses the boxes on every
// update (`update(t)`); nothing on that path goes through React.
//
// A label hangs from an anchor straight above its box in the base frame
// (world up, not the object's own z: a tipped or rolled object would carry
// it sideways or under the box), and labels of neighbouring objects are
// lifted by different amounts with a thin line down to their anchor, so
// boxes that sit close together keep readable names.
import { forwardRef, useEffect, useImperativeHandle, useMemo } from "react";
import * as THREE from "three";
import { Html } from "@react-three/drei";
import { mediaColor } from "@/components/viewer/data-palette";
import {
  simObjectBoxAt,
  simObjectSeries,
  type SimObjectsTrack,
} from "@/lib/replay/sim-objects";

/** Labels are lifted by 0..LABEL_LEVELS-1 steps (by drawn object), then repeat. */
export const LABEL_LEVELS = 4;
/** Gap between a box's top and its label anchor (metres). */
export const LABEL_GAP_M = 0.01;

export interface SimObjectsObject {
  group: THREE.Group;
  /**
   * Per drawn object: its box (posed by `update`), its label anchor (above
   * the box in the base frame, not part of `group`), its declaration index
   * and how many steps its label is lifted.
   */
  boxes: {
    group: THREE.Group;
    anchor: THREE.Object3D;
    index: number;
    level: number;
  }[];
  update(t: number): void;
  dispose(): void;
}

/** Plain three: no React, no WebGL. Objects without a size are not drawn. */
export function createSimObjects(track: SimObjectsTrack): SimObjectsObject {
  const group = new THREE.Group();
  group.name = "sim-objects";
  const geometries: THREE.BufferGeometry[] = [];
  const materials: THREE.Material[] = [];
  const boxes: SimObjectsObject["boxes"] = [];
  track.objects.forEach((object, index) => {
    if (!object.extents) return;
    const color = mediaColor(simObjectSeries(index));
    const box = new THREE.Group();
    box.name = `sim-object:${object.name}`;
    const geometry = new THREE.BoxGeometry(...object.extents);
    const fill = new THREE.MeshBasicMaterial({
      color,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
    });
    box.add(new THREE.Mesh(geometry, fill));
    const edgesGeometry = new THREE.EdgesGeometry(geometry);
    const edgeMaterial = object.extentsAssumed
      ? new THREE.LineDashedMaterial({ color, dashSize: 0.008, gapSize: 0.006 })
      : new THREE.LineBasicMaterial({ color });
    const edges = new THREE.LineSegments(edgesGeometry, edgeMaterial);
    if (object.extentsAssumed) edges.computeLineDistances();
    box.add(edges);
    geometries.push(geometry, edgesGeometry);
    materials.push(fill, edgeMaterial);
    group.add(box);
    const anchor = new THREE.Object3D();
    anchor.name = `sim-object-label:${object.name}`;
    boxes.push({
      group: box,
      anchor,
      index,
      level: boxes.length % LABEL_LEVELS,
    });
  });
  const scratch = {
    sample: new Float64Array(7),
    position: new Float64Array(3),
    quaternion: new Float64Array(4),
  };
  let disposed = false;
  return {
    group,
    boxes,
    update(t: number) {
      for (const { group: box, anchor, index } of boxes) {
        simObjectBoxAt(track, index, t, scratch);
        const [x, y, z] = scratch.position;
        const [qx, qy, qz, qw] = scratch.quaternion;
        if (![x, y, z, qx, qy, qz, qw].every(Number.isFinite)) continue;
        box.position.set(x, y, z);
        box.quaternion.set(qx, qy, qz, qw);
        // Half the box's height in the base frame: the z row of its rotation
        // against its extents.
        const [ex, ey, ez] = track.objects[index].extents!;
        const half =
          0.5 *
          (Math.abs(2 * (qx * qz - qw * qy)) * ex +
            Math.abs(2 * (qy * qz + qw * qx)) * ey +
            Math.abs(1 - 2 * (qx * qx + qy * qy)) * ez);
        anchor.position.set(x, y, z + half + LABEL_GAP_M);
      }
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const geometry of geometries) geometry.dispose();
      for (const material of materials) material.dispose();
    },
  };
}

export interface SimObjectsHandle {
  update(t: number): void;
}

/**
 * For inside the replay's `<Canvas>`: the boxes of `track`, made once per
 * track and disposed with it, each named by a label that follows it (the
 * boxes are mounted one by one so that each carries its label). The scene
 * draws on demand, so the parent asks for a redraw after `update`.
 */
export const SimObjects = forwardRef<
  SimObjectsHandle,
  { track: SimObjectsTrack; visible?: boolean }
>(function SimObjects({ track, visible = true }, ref) {
  const objects = useMemo(() => createSimObjects(track), [track]);
  useEffect(() => () => objects.dispose(), [objects]);
  useImperativeHandle(ref, () => ({ update: objects.update }), [objects]);
  return (
    <group name="sim-objects" visible={visible}>
      <primitive object={objects.group} />
      {objects.boxes.map(({ anchor, index, level }) => (
        <primitive key={track.objects[index].name} object={anchor}>
          {visible && (
            // Html passes unknown props to a three group, so the label's
            // own element carries aria-hidden: the legend and the readout
            // name every object in text, this label repeats it by the box.
            <Html pointerEvents="none">
              <span
                className="vw-r3d-object-label"
                data-level={level}
                aria-hidden="true"
              >
                {track.objects[index].label}
              </span>
            </Html>
          )}
        </primitive>
      ))}
    </group>
  );
});
