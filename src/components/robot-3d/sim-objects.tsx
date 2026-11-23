"use client";
// The objects of a simulated episode in the 3D replay: one oriented box per
// object (`sim-objects.ts`), a translucent fill with solid edges in the
// object's data colour (dashed edges: a size the capture says it does not
// know), and its name beside it. Drawn in the robot base frame, metres, like
// the trail and the safety envelope. The scene poses the boxes on every
// update (`update(t)`); nothing on that path goes through React.
import { forwardRef, useEffect, useImperativeHandle, useMemo } from "react";
import * as THREE from "three";
import { Html } from "@react-three/drei";
import { mediaColor } from "@/components/viewer/data-palette";
import {
  simObjectBoxAt,
  simObjectSeries,
  type SimObjectsTrack,
} from "@/lib/replay/sim-objects";

export interface SimObjectsObject {
  group: THREE.Group;
  /** Per drawn object, its own group (posed by `update`) and declaration index. */
  boxes: { group: THREE.Group; index: number; height: number }[];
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
    boxes.push({ group: box, index, height: object.extents[2] });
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
      for (const { group: box, index } of boxes) {
        simObjectBoxAt(track, index, t, scratch);
        const [x, y, z] = scratch.position;
        const [qx, qy, qz, qw] = scratch.quaternion;
        if (![x, y, z, qx, qy, qz, qw].every(Number.isFinite)) continue;
        box.position.set(x, y, z);
        box.quaternion.set(qx, qy, qz, qw);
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
      {objects.boxes.map(({ group, index, height }) => (
        <primitive key={track.objects[index].name} object={group}>
          {visible && (
            // Html passes unknown props to a three group, so the label's
            // own element carries aria-hidden: the legend and the readout
            // name every object in text, this label repeats it beside the box.
            <Html
              position={[0, 0, height / 2 + 0.015]}
              center
              pointerEvents="none"
              className="vw-r3d-object-label"
            >
              <span aria-hidden="true">{track.objects[index].label}</span>
            </Html>
          )}
        </primitive>
      ))}
    </group>
  );
});
