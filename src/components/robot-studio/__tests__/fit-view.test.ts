import { describe, expect, test } from "bun:test";
import {
  Box3,
  BoxGeometry,
  Group,
  Mesh,
  PerspectiveCamera,
  Vector3,
} from "three";
import {
  FR3_ORBIT_TARGET,
  FR3_VIEW_POSITIONS,
  type Fr3View,
} from "@/components/robot-3d/fr3-model";
import {
  ORBIT_MAX_DISTANCE,
  ORBIT_MIN_DISTANCE,
  fitCamera,
  visibleMeshBounds,
  type CameraFit,
} from "../fit-view";

const FOV = 40;
const VIEWS: Fr3View[] = ["perspective", "front", "top"];
const cameraAt = (fit: CameraFit, aspect: number) => {
  const camera = new PerspectiveCamera(FOV, aspect, 0.01, 20);
  camera.up.set(0, 0, 1);
  camera.position.set(...fit.position);
  camera.lookAt(...fit.target);
  camera.updateMatrixWorld();
  return camera;
};
const corners = (box: Box3) =>
  [0, 1, 2, 3, 4, 5, 6, 7].map(
    (i) =>
      new Vector3(
        i & 1 ? box.max.x : box.min.x,
        i & 2 ? box.max.y : box.min.y,
        i & 4 ? box.max.z : box.min.z,
      ),
  );
const inView = (camera: PerspectiveCamera, point: Vector3) => {
  const p = point.clone().project(camera);
  return Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1 && p.z > -1 && p.z < 1;
};
const direction = (from: readonly number[], to: readonly number[]) =>
  new Vector3(...from).sub(new Vector3(...to)).normalize();
const distance = (fit: CameraFit) =>
  new Vector3(...fit.position).distanceTo(new Vector3(...fit.target));

describe("fitCamera", () => {
  test("with nothing drawn it is the preset itself", () => {
    for (const view of VIEWS)
      expect(fitCamera(new Box3(), view, FOV, 4 / 3)).toEqual({
        position: [...FR3_VIEW_POSITIONS[view]],
        target: [...FR3_ORBIT_TARGET],
      });
  });

  test("a box is framed whole and centred, from the preset's direction", () => {
    const box = new Box3(
      new Vector3(-0.6, -0.4, 0),
      new Vector3(0.8, 0.5, 0.9),
    );
    for (const view of VIEWS) {
      const fit = fitCamera(box, view, FOV, 4 / 3);
      const centre = box.getCenter(new Vector3());
      expect(new Vector3(...fit.target).distanceTo(centre)).toBeLessThan(1e-12);
      const camera = cameraAt(fit, 4 / 3);
      expect(corners(box).every((corner) => inView(camera, corner))).toBe(true);
      expect(
        direction(fit.position, fit.target).distanceTo(
          direction(FR3_VIEW_POSITIONS[view], FR3_ORBIT_TARGET),
        ),
      ).toBeLessThan(1e-9);
    }
  });

  test("a tall, narrow viewport fits by its width", () => {
    const box = new Box3(
      new Vector3(-0.5, -0.5, 0),
      new Vector3(0.5, 0.5, 0.6),
    );
    const fit = fitCamera(box, "front", FOV, 0.5);
    const camera = cameraAt(fit, 0.5);
    expect(corners(box).every((corner) => inView(camera, corner))).toBe(true);
  });

  test("the distance stays within the orbit limits", () => {
    const tiny = new Box3(
      new Vector3(0.3, 0, 0.3),
      new Vector3(0.31, 0.01, 0.31),
    );
    expect(distance(fitCamera(tiny, "perspective", FOV, 1))).toBeCloseTo(
      ORBIT_MIN_DISTANCE,
      12,
    );
    const huge = new Box3(new Vector3(-2, -2, -2), new Vector3(2, 2, 2));
    expect(distance(fitCamera(huge, "perspective", FOV, 1))).toBeCloseTo(
      ORBIT_MAX_DISTANCE,
      12,
    );
  });
});

describe("visibleMeshBounds", () => {
  // Geometry positions are float32, hence 6 digits.
  test("only drawn meshes count, in world coordinates", () => {
    const root = new Group();
    const near = new Mesh(new BoxGeometry(0.2, 0.2, 0.2));
    near.position.set(1, 0, 0);
    root.add(near);
    const raised = new Group();
    raised.position.set(0, 0, 2);
    raised.add(new Mesh(new BoxGeometry(0.2, 0.2, 0.2)));
    root.add(raised);
    const hidden = new Group();
    hidden.visible = false;
    hidden.add(new Mesh(new BoxGeometry(5, 5, 5)));
    root.add(hidden);
    const bounds = visibleMeshBounds(root);
    [-0.1, -0.1, -0.1].forEach((v, i) =>
      expect(bounds.min.getComponent(i)).toBeCloseTo(v, 6),
    );
    [1.1, 0.1, 2.1].forEach((v, i) =>
      expect(bounds.max.getComponent(i)).toBeCloseTo(v, 6),
    );
  });

  test("nothing drawn gives empty bounds", () => {
    const root = new Group();
    const hidden = new Mesh(new BoxGeometry(1, 1, 1));
    hidden.visible = false;
    root.add(hidden);
    expect(visibleMeshBounds(root).isEmpty()).toBe(true);
    expect(visibleMeshBounds(new Group()).isEmpty()).toBe(true);
  });
});
