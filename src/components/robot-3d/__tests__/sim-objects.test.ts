import { describe, expect, test } from "bun:test";
import * as THREE from "three";
import { mediaColor } from "@/components/viewer/data-palette";
import {
  parseSimObjectDeclarations,
  parseSimObjectsFile,
  simObjectSeries,
} from "@/lib/replay/sim-objects";
import { LABEL_GAP_M, createSimObjects } from "../sim-objects";

const declared = parseSimObjectDeclarations([
  {
    name: "purple_eggplant",
    label: "tennis ball",
    role: "task",
    extents: [0.06, 0.06, 0.06],
    center: [0, 0, 0.03],
  },
  { name: "mystery", label: "mystery", extents: null }, // no size: not drawn
  {
    name: "distractor_0",
    label: "lemon",
    role: "distractor",
    extents: [0.05, 0.08, 0.05],
    center: [0, 0, 0],
    extents_assumed: true,
  },
]);
const half = Math.SQRT1_2;
const track = parseSimObjectsFile(
  {
    schema: "levi.sim_objects.v1",
    quaternion: "xyzw",
    timestamp: [0, 0.1],
    objects: {
      purple_eggplant: [
        [0.4, 0.1, 0, 0, 0, 0, 1],
        [0.5, 0.1, 0.1, half, 0, 0, half], // turned 90 degrees about x
      ],
      mystery: [
        [0, 0, 0, 0, 0, 0, 1],
        [0, 0, 0, 0, 0, 0, 1],
      ],
      distractor_0: [
        [0.3, -0.2, 0, 0, 0, 0, 1],
        [0.3, -0.2, 0, half, 0, 0, half], // tipped over: its 8 cm side stands up
      ],
    },
  },
  declared,
)!;
const parts = (box: THREE.Object3D) => ({
  mesh: box.children.find((c) => c instanceof THREE.Mesh) as THREE.Mesh,
  edges: box.children.find(
    (c) => c instanceof THREE.LineSegments,
  ) as THREE.LineSegments,
});

describe("createSimObjects", () => {
  test("one box per object with a size, in the object's data colour", () => {
    const objects = createSimObjects(track);
    expect(objects.group.children.map((c) => c.name)).toEqual([
      "sim-object:purple_eggplant",
      "sim-object:distractor_0",
    ]);
    const { mesh, edges } = parts(objects.group.children[0]);
    const size = new THREE.Box3()
      .setFromBufferAttribute(
        mesh.geometry.getAttribute("position") as THREE.BufferAttribute,
      )
      .getSize(new THREE.Vector3());
    for (const v of size.toArray()) expect(v).toBeCloseTo(0.06, 6); // float32
    const fill = mesh.material as THREE.MeshBasicMaterial;
    expect(fill.transparent).toBe(true);
    expect("#" + fill.color.getHexString()).toBe(
      mediaColor(simObjectSeries(0)),
    );
    expect(edges.material).toBeInstanceOf(THREE.LineBasicMaterial);
    // the third declared object keeps its slot (index 2), the one with no size is skipped
    const second = parts(objects.group.children[1]);
    expect(
      "#" +
        (second.mesh.material as THREE.MeshBasicMaterial).color.getHexString(),
    ).toBe(mediaColor(simObjectSeries(2)));
    objects.dispose();
  });

  test("a size the capture does not know: dashed edges", () => {
    const objects = createSimObjects(track);
    const { edges } = parts(objects.group.children[1]);
    expect(edges.material).toBeInstanceOf(THREE.LineDashedMaterial);
    expect(edges.geometry.getAttribute("lineDistance")).toBeDefined();
  });

  test("update(t) puts each box at its pose times the declared centre", () => {
    const objects = createSimObjects(track);
    objects.update(0);
    const ball = objects.group.children[0];
    expect(ball.position.toArray().map((v) => +v.toFixed(9))).toEqual([
      0.4, 0.1, 0.03,
    ]);
    objects.update(0.1);
    // turned 90 degrees about x: the centre offset (0, 0, 0.03) points along -y
    expect(ball.position.x).toBeCloseTo(0.5, 9);
    expect(ball.position.y).toBeCloseTo(0.1 - 0.03, 9);
    expect(ball.position.z).toBeCloseTo(0.1, 9);
    expect(ball.quaternion.x).toBeCloseTo(half, 9);
    expect(objects.group.children[1].position.toArray()).toEqual([
      0.3, -0.2, 0,
    ]);
  });

  test("a label hangs above its box in the base frame, however the object is turned", () => {
    const objects = createSimObjects(track);
    const [ball, lemon] = objects.boxes;
    expect(objects.group.children).not.toContain(ball.anchor); // not turned with the box
    objects.update(0);
    expect(lemon.anchor.position.toArray().map((v) => +v.toFixed(9))).toEqual([
      0.3,
      -0.2,
      +(0.025 + LABEL_GAP_M).toFixed(9),
    ]);
    objects.update(0.1);
    // the ball's box turned 90 degrees about x: the anchor stays straight above its centre
    expect(ball.anchor.position.x).toBeCloseTo(ball.group.position.x, 9);
    expect(ball.anchor.position.y).toBeCloseTo(ball.group.position.y, 9);
    expect(ball.anchor.position.z).toBeCloseTo(
      ball.group.position.z + 0.03 + LABEL_GAP_M,
      9,
    );
    // the tipped lemon: half its 8 cm side above the centre, not half of 5 cm
    expect(lemon.anchor.position.z).toBeCloseTo(0.04 + LABEL_GAP_M, 9);
  });

  test("neighbouring labels are lifted by different steps", () => {
    expect(createSimObjects(track).boxes.map((b) => b.level)).toEqual([0, 1]);
  });

  test("dispose frees the geometries and materials once", () => {
    const objects = createSimObjects(track);
    const { mesh } = parts(objects.group.children[0]);
    let disposed = 0;
    mesh.geometry.addEventListener("dispose", () => disposed++);
    objects.dispose();
    objects.dispose();
    expect(disposed).toBe(1);
  });
});
