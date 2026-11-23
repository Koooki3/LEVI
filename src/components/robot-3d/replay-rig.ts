// The replay's own three.js objects, besides the arm: the end-effector trail,
// in pose mode the whole trajectory with coordinate axes at the current pose,
// in joints mode axes at the declared end-effector frame (when the dataset
// declares one), and axes at the action's pose. Plain three, no React and no
// WebGL: the scene hangs `group` in the Canvas and calls `update` with each
// new frame, which writes into buffers made once here. Colours come from the
// data palette.
import * as THREE from "three";
import { mediaColor } from "@/components/viewer/data-palette";
import {
  GRIPPER_CLOSED_SERIES,
  GRIPPER_OPEN_SERIES,
  gripperLevel,
  type ReplayData,
} from "@/lib/replay/frames";
import {
  MAX_TRAIL_POINTS,
  type ReplayFrame,
  type ReplaySampler,
} from "@/lib/replay/sampler";

export interface ReplayRigFlags {
  showAction: boolean;
  trail: boolean;
}

export interface ReplayRig {
  group: THREE.Group;
  update(frame: ReplayFrame, flags: ReplayRigFlags): void;
  /** Number of points the trail currently draws (for tests and the text readout). */
  trailPoints(): number;
  dispose(): void;
}

const STATE_COLOR = mediaColor(0);
const ACTION_COLOR = mediaColor(1);
/** Linear RGB per row for the gripper levels; a hole keeps the previous level (open before the first). */
function levelColors(levels: Float32Array): Float32Array {
  const open = new THREE.Color(mediaColor(GRIPPER_OPEN_SERIES));
  const closed = new THREE.Color(mediaColor(GRIPPER_CLOSED_SERIES));
  const color = new THREE.Color();
  const out = new Float32Array(levels.length * 3);
  let level = 1;
  for (let i = 0; i < levels.length; i++) {
    if (Number.isFinite(levels[i])) level = levels[i];
    color.lerpColors(closed, open, level);
    out[i * 3] = color.r;
    out[i * 3 + 1] = color.g;
    out[i * 3 + 2] = color.b;
  }
  return out;
}

function fade(material: THREE.Material, opacity: number) {
  material.transparent = true;
  material.opacity = opacity;
  material.depthWrite = false;
}

function axesMarker(size: number, dot: string, opacity: number) {
  const marker = new THREE.Group();
  const axes = new THREE.AxesHelper(size);
  const dotMaterial = new THREE.MeshBasicMaterial({ color: dot });
  marker.add(axes);
  marker.add(
    new THREE.Mesh(new THREE.SphereGeometry(size / 10, 12, 8), dotMaterial),
  );
  if (opacity < 1) {
    fade(axes.material as THREE.Material, opacity);
    fade(dotMaterial, opacity);
  }
  return marker;
}

/**
 * The reconstructed arm (pose-only data, reconstruct.ts) is see-through in its
 * own paint: never the solid look of a measured arm, never the action's tint.
 * For Fr3Robot's `decorate`; a stable function, so the model loads once.
 */
export function tintReconstructed(object: THREE.Object3D) {
  object.traverse((child) => {
    if (!(child instanceof THREE.Mesh)) return;
    for (const material of Array.isArray(child.material)
      ? child.material
      : [child.material]) {
      material.transparent = true;
      material.opacity = 0.55;
      material.depthWrite = false;
    }
  });
}

export function createReplayRig(
  data: ReplayData,
  sampler: ReplaySampler,
): ReplayRig {
  const group = new THREE.Group();
  const geometries: THREE.BufferGeometry[] = [];
  const materials: THREE.Material[] = [];

  const trailAttribute = new THREE.BufferAttribute(
    new Float32Array(MAX_TRAIL_POINTS * 3),
    3,
  );
  trailAttribute.setUsage(THREE.DynamicDrawUsage);
  const trailGeometry = new THREE.BufferGeometry();
  trailGeometry.setAttribute("position", trailAttribute);
  trailGeometry.setDrawRange(0, 0);
  const rowColors = data.gripperLevels ? levelColors(data.gripperLevels) : null;
  const trailColors = rowColors
    ? new THREE.BufferAttribute(new Float32Array(MAX_TRAIL_POINTS * 3), 3)
    : null;
  if (trailColors) {
    trailColors.setUsage(THREE.DynamicDrawUsage);
    trailGeometry.setAttribute("color", trailColors);
  }
  const lineMaterial = () =>
    new THREE.LineBasicMaterial(
      rowColors ? { vertexColors: true } : { color: STATE_COLOR },
    );
  const trailMaterial = lineMaterial();
  const trailLine = new THREE.Line(trailGeometry, trailMaterial);
  // Its bounds are never computed (the geometry changes every frame).
  trailLine.frustumCulled = false;
  trailLine.visible = false;
  group.add(trailLine);
  geometries.push(trailGeometry);
  materials.push(trailMaterial);

  let stateMarker: THREE.Group | null = null;
  let actionMarker: THREE.Group | null = null;
  if (data.mode === "pose") {
    // The whole trajectory, dim; the trail on top of it is the recent part.
    const pathGeometry = new THREE.BufferGeometry();
    pathGeometry.setAttribute(
      "position",
      new THREE.BufferAttribute(sampler.path(), 3),
    );
    if (rowColors) {
      pathGeometry.setAttribute(
        "color",
        new THREE.BufferAttribute(rowColors, 3),
      );
    }
    const pathMaterial = lineMaterial();
    fade(pathMaterial, 0.35);
    const pathLine = new THREE.Line(pathGeometry, pathMaterial);
    pathLine.frustumCulled = false;
    group.add(pathLine);
    geometries.push(pathGeometry);
    materials.push(pathMaterial);
    stateMarker = axesMarker(0.08, STATE_COLOR, 1);
    group.add(stateMarker);
  } else if (data.eeFrame) {
    // Joints mode with a declared frame: where the recorded pose (and a pose
    // action) would be, computed from the joints.
    stateMarker = axesMarker(0.08, STATE_COLOR, 1);
    group.add(stateMarker);
  }
  if (data.actionMode === "pose") {
    actionMarker = axesMarker(0.06, ACTION_COLOR, 0.5);
    actionMarker.visible = false;
    group.add(actionMarker);
  }

  let drawn = 0;
  const openColor = new THREE.Color(mediaColor(GRIPPER_OPEN_SERIES));
  const closedColor = new THREE.Color(mediaColor(GRIPPER_CLOSED_SERIES));
  const liveColor = new THREE.Color();
  const writeTrail = (frame: ReplayFrame) => {
    const { from, to } = sampler.trailRange(frame.index);
    const path = sampler.path();
    const out = trailAttribute.array as Float32Array;
    // Rows before the current one, then the live position: at most MAX points.
    const rows = Math.max(0, to - from - 1);
    out.set(path.subarray(from * 3, (from + rows) * 3), 0);
    out[rows * 3] = frame.position[0];
    out[rows * 3 + 1] = frame.position[1];
    out[rows * 3 + 2] = frame.position[2];
    drawn = rows + 1;
    trailGeometry.setDrawRange(0, drawn);
    trailAttribute.needsUpdate = true;
    if (rowColors && trailColors) {
      const colors = trailColors.array as Float32Array;
      colors.set(rowColors.subarray(from * 3, (from + rows) * 3), 0);
      // The live point: the gripper now, or its row's colour over a hole.
      const level = gripperLevel(frame.gripper, data.gripperKind);
      if (Number.isFinite(level)) {
        liveColor.lerpColors(closedColor, openColor, level);
        colors[rows * 3] = liveColor.r;
        colors[rows * 3 + 1] = liveColor.g;
        colors[rows * 3 + 2] = liveColor.b;
      } else {
        const at = Math.min(frame.index, data.rows - 1) * 3;
        colors.set(rowColors.subarray(at, at + 3), rows * 3);
      }
      trailColors.needsUpdate = true;
    }
  };

  return {
    group,
    update(frame, flags) {
      trailLine.visible = flags.trail;
      if (flags.trail) writeTrail(frame);
      if (stateMarker) {
        stateMarker.position.fromArray(frame.position);
        stateMarker.quaternion.fromArray(frame.quaternion);
      }
      if (actionMarker) {
        actionMarker.visible = flags.showAction;
        actionMarker.position.fromArray(frame.actionPosition);
        actionMarker.quaternion.fromArray(frame.actionQuaternion);
      }
    },
    trailPoints: () => drawn,
    dispose() {
      group.traverse((child) => {
        if (
          child instanceof THREE.Mesh ||
          child instanceof THREE.LineSegments
        ) {
          child.geometry.dispose();
          const list = Array.isArray(child.material)
            ? child.material
            : [child.material];
          for (const material of list) material.dispose();
        }
      });
      for (const geometry of geometries) geometry.dispose();
      for (const material of materials) material.dispose();
    },
  };
}
