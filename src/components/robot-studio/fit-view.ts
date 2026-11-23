// "Fit view" in the robot studio: frame what the scene shows (the arm, the
// gripper, the measured overlay, the workspace box and saved poses) from the
// chosen camera's direction. The camera presets alone (fr3-model.tsx) are
// fixed positions: a box drawn larger than the arm, or an arm far from the
// preset's target, ended partly outside the view.
import { Box3, Sphere, Vector3, type Mesh, type Object3D } from "three";
import {
  FR3_ORBIT_TARGET,
  FR3_VIEW_POSITIONS,
  type Fr3View,
} from "@/components/robot-3d/fr3-model";

/** The studio's orbit distance limits (OrbitControls minDistance/maxDistance). */
export const ORBIT_MIN_DISTANCE = 0.35;
export const ORBIT_MAX_DISTANCE = 4;
/** Room around the framed content, as a factor on its bounding sphere. */
const FIT_MARGIN = 1.1;
const DEG = Math.PI / 180;

export type CameraFit = {
  position: [number, number, number];
  target: [number, number, number];
};

/** World-space bounds of the meshes under `root` that are drawn (visible, with visible parents). */
export function visibleMeshBounds(root: Object3D): Box3 {
  root.updateWorldMatrix(true, true);
  const bounds = new Box3();
  const part = new Box3();
  root.traverseVisible((object) => {
    const mesh = object as Mesh;
    if (!mesh.isMesh) return;
    const geometry = mesh.geometry;
    if (!geometry.boundingBox) geometry.computeBoundingBox();
    if (!geometry.boundingBox) return;
    bounds.union(
      part.copy(geometry.boundingBox).applyMatrix4(mesh.matrixWorld),
    );
  });
  return bounds;
}

/**
 * Where the camera goes so that `bounds` fits the view, looking from the
 * direction of the `view` preset: the target is the centre of the bounds'
 * sphere, the distance the one at which that sphere fits the narrower of the
 * two fields of view (plus a margin), kept within the orbit limits. Empty
 * bounds (nothing drawn yet) give the preset itself.
 */
export function fitCamera(
  bounds: Box3,
  view: Fr3View,
  fovDegrees: number,
  aspect: number,
): CameraFit {
  const preset = new Vector3(...FR3_VIEW_POSITIONS[view]);
  const presetTarget = new Vector3(...FR3_ORBIT_TARGET);
  if (bounds.isEmpty())
    return {
      position: preset.toArray() as CameraFit["position"],
      target: presetTarget.toArray() as CameraFit["target"],
    };
  const sphere = bounds.getBoundingSphere(new Sphere());
  const vertical = fovDegrees * DEG;
  const horizontal = 2 * Math.atan(Math.tan(vertical / 2) * aspect);
  const half = Math.min(vertical, horizontal) / 2;
  const distance = Math.min(
    ORBIT_MAX_DISTANCE,
    Math.max(ORBIT_MIN_DISTANCE, (FIT_MARGIN * sphere.radius) / Math.sin(half)),
  );
  const direction = preset.sub(presetTarget).normalize();
  return {
    position: sphere.center
      .clone()
      .addScaledVector(direction, distance)
      .toArray() as CameraFit["position"],
    target: sphere.center.toArray() as CameraFit["target"],
  };
}
