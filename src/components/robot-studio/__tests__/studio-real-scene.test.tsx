// The studio page with the real scene and the real <Canvas> (React Three
// Fiber builds the real three.js scene graph, which the tests read through
// R3F's root store): WebGL failures and context loss, the measured overlay,
// and the orbit camera.
// Stand-ins: the renderer (happy-dom has no WebGL; it is what the guard
// builds, so the guard's failure path is the real one), the URDF loader (no
// network), and the panels that poll the server.
import {
  click,
  fire,
  mockMatchMedia,
  render,
  setupDom,
} from "@/components/ds/__tests__/dom";
import { act, type ComponentProps } from "react";
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  mock,
  test,
} from "bun:test";
import * as THREE from "three";
import { _roots } from "@react-three/fiber";
import * as realGuardModule from "@/components/robot-3d/webgl-guard";
import {
  FR3_ORBIT_TARGET,
  FR3_VIEW_POSITIONS,
} from "@/components/robot-3d/fr3-model";
import {
  FR3_INITIAL_JOINTS,
  forwardPose,
} from "@/lib/robot-studio/fr3-kinematics";
import {
  ROBOTIQ_MODEL_URL,
  ROBOTIQ_STROKE_M,
} from "@/lib/robot-studio/robotiq-2f85";
import type { RobotStudioMeasurement } from "@/types/robotStudio";

// Kept before the mock below replaces the module (bun updates live bindings).
const real = { ...realGuardModule };
let webgl = false;
let attempts = 0;
// A renderer that accepts anything R3F does to it. Not a thenable: the guard
// hands it over through Promise.resolve, which would otherwise wait on its
// `then` forever and the Canvas would never render the scene.
const anything = (): unknown =>
  new Proxy(function () {}, {
    get: (_target, key) => (key === "then" ? undefined : anything()),
    set: () => true,
    apply: () => anything(),
  });
const stub = new Proxy(
  { render() {} },
  {
    get: (target, key) =>
      key === "then"
        ? undefined
        : key in target
          ? (target as never)[key]
          : anything(),
    set: () => true,
  },
) as unknown as THREE.WebGLRenderer;
mock.module("@/components/robot-3d/webgl-guard", () => ({
  ...real,
  createGuardedRenderer: (
    extra: Parameters<typeof real.createGuardedRenderer>[0],
    onFailure: Parameters<typeof real.createGuardedRenderer>[1],
  ) =>
    real.createGuardedRenderer(extra, onFailure, () => {
      attempts++;
      if (!webgl) throw new Error("Error creating WebGL context.");
      return stub;
    }),
}));
// The arm and the gripper load through the LoadingManager like the real
// loader, from no network; `holdLoads` keeps them loading until the test
// releases them. Each model is named after its URL, and `loads` lists them.
let holdLoads = false;
let held: Array<() => void> = [];
let loads: string[] = [];
class FakeURDFLoader {
  loadMeshCb: unknown = null;
  constructor(private manager: THREE.LoadingManager) {}
  load(url: string, onLoad: (model: THREE.Group) => void) {
    loads.push(url);
    const model = Object.assign(new THREE.Group(), {
      poses: 0,
      setJointValue() {
        model.poses++;
      },
    });
    model.name = url;
    model.add(new THREE.Mesh(new THREE.BoxGeometry(0.1, 0.1, 0.1)));
    const finish = () => {
      onLoad(model);
      queueMicrotask(() => this.manager.onLoad?.());
    };
    if (holdLoads) held.push(finish);
    else finish();
  }
}
mock.module("urdf-loader", () => ({ default: FakeURDFLoader }));
type TelemetryProps = ComponentProps<
  typeof import("../telemetry-panel").default
>;
let telemetry: TelemetryProps;
mock.module("../telemetry-panel", () => ({
  default: (props: TelemetryProps) => {
    telemetry = props;
    return null;
  },
}));
mock.module("../manual-controls", () => ({ default: () => null }));
type WorkspaceProps = ComponentProps<
  typeof import("../workspace-panel").default
>;
let workspace: WorkspaceProps;
mock.module("../workspace-panel", () => ({
  default: (props: WorkspaceProps) => {
    workspace = props;
    return null;
  },
}));
mock.module("../gripper-controls", () => ({ default: () => null }));
// next/dynamic would load the scene lazily; here it is the real scene at once.
const { default: RealScene } = await import("../scene");
mock.module("next/dynamic", () => ({ default: () => RealScene }));
const { default: RobotStudio } = await import("../studio");
setupDom();

beforeAll(() => {
  HTMLElement.prototype.getBoundingClientRect = function () {
    return new DOMRect(0, 0, 400, 300);
  };
});
const consoleWarn = console.warn;
const consoleError = console.error;
beforeEach(() => {
  webgl = false;
  attempts = 0;
  holdLoads = false;
  held = [];
  loads = [];
  console.warn = () => {};
  console.error = () => {};
});
afterEach(() => {
  console.warn = consoleWarn;
  console.error = consoleError;
  document.documentElement.removeAttribute("data-motion");
});
const rejections: unknown[] = [];
const onRejection = (reason: unknown) => rejections.push(reason);
process.on("unhandledRejection", onRejection);
afterAll(() => process.off("unhandledRejection", onRejection));

const settle = async () => {
  for (let i = 0; i < 5; i++) {
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
};
const viewport = (host: HTMLElement) => host.querySelector(".rs-canvas")!;
// Text, not elements: a failed expectation on a DOM element makes bun print
// the whole element graph, which takes minutes.
const alertIn = (host: HTMLElement) =>
  viewport(host).querySelector('[role="alert"]')?.textContent ?? null;
const loadingIn = (host: HTMLElement) =>
  viewport(host).querySelector('[role="status"]')?.textContent ?? null;
const hasCanvas = (host: HTMLElement) =>
  viewport(host).querySelector("canvas") !== null;
const reload = (host: HTMLElement) =>
  Array.from(viewport(host).querySelectorAll("button")).find(
    (b) => b.textContent === "Reload model",
  );
const lose = (canvas: Element) => {
  const event = new Event("webglcontextlost", { cancelable: true });
  canvas.dispatchEvent(event);
  return event;
};

describe("Robot studio where WebGL cannot be created (real scene, real Canvas)", () => {
  test("the alert with Reload model comes up by itself, nothing is thrown, one attempt", async () => {
    const { host } = await render(<RobotStudio />);
    await settle();
    expect(alertIn(host)).toContain("The 3D view is unavailable");
    expect(reload(host) !== undefined).toBe(true);
    expect(attempts).toBe(1);
    expect(rejections.map(String)).toEqual([]);
  });

  test("Reload model with WebGL back mounts a new scene that loads", async () => {
    const { host } = await render(<RobotStudio />);
    await settle();
    webgl = true;
    await click(reload(host)!);
    await settle();
    expect(alertIn(host)).toBeNull();
    expect(loadingIn(host)).toBeNull();
    expect(hasCanvas(host)).toBe(true);
    expect(attempts).toBe(2);
    expect(rejections.map(String)).toEqual([]);
  });

  test("WebGL available from the start: the model loads and no alert shows (the regression guard)", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    expect(alertIn(host)).toBeNull();
    expect(loadingIn(host)).toBeNull();
    expect(attempts).toBe(1);
  });
});

describe("Robot studio when the WebGL context is lost (real scene, real Canvas)", () => {
  test("a loss after the model loaded shows the alert; Reload model mounts a new scene", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    const first = viewport(host).querySelector("canvas")!;
    let event: Event | null = null;
    await act(async () => {
      event = lose(first);
    });
    expect(event!.defaultPrevented).toBe(true);
    expect(alertIn(host)).toContain("The 3D view is unavailable");
    await click(reload(host)!);
    await settle();
    expect(alertIn(host)).toBeNull();
    const second = viewport(host).querySelector("canvas")!;
    expect(second === first).toBe(false);
    expect(attempts).toBe(2);
    expect(rejections.map(String)).toEqual([]);
  });

  test("a loss while the model is still loading stays reported when the model finishes", async () => {
    // The scene is dead once its context is lost: a load that completes
    // afterwards must not clear the alert and offer a black viewport as ready.
    webgl = true;
    holdLoads = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    expect(loadingIn(host)).toContain("Loading");
    expect(held.length).toBe(2); // the arm and the gripper
    await act(async () => void lose(viewport(host).querySelector("canvas")!));
    await act(async () => {
      for (const finish of held.splice(0)) finish();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    await settle();
    expect(alertIn(host)).toContain("The 3D view is unavailable");
  });

  test("the old canvas losing its context after Reload replaced it is not reported", async () => {
    // R3F force-loses the context of an unmounted Canvas 500 ms after the
    // unmount: that is the old scene going away, not a failure of the new one.
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    const first = viewport(host).querySelector("canvas")!;
    await act(async () => void lose(first));
    await click(reload(host)!);
    await settle();
    expect(alertIn(host)).toBeNull();
    await act(async () => void lose(first));
    expect(alertIn(host)).toBeNull();
  });
});

const FR3_URL = "/robots/fr3/fr3.urdf";
/** R3F's state of the page's canvas: the real scene, camera and controls. */
const stateOf = (host: HTMLElement) =>
  _roots.get(viewport(host).querySelector("canvas")!)!.store.getState();
/** Drawn: the object and all its parents are visible. */
const drawn = (object: THREE.Object3D) => {
  for (let o: THREE.Object3D | null = object; o; o = o.parent)
    if (!o.visible) return false;
  return true;
};
/** The measured overlay's models from `url` (tinted translucent). */
const overlayModels = (host: HTMLElement, url: string) => {
  const found: Array<THREE.Object3D & { poses: number }> = [];
  stateOf(host).scene.traverse((object) => {
    if (object.name !== url) return;
    const mesh = object.children[0] as THREE.Mesh;
    if ((mesh.material as THREE.Material).opacity === 0.28)
      found.push(object as THREE.Object3D & { poses: number });
  });
  return found;
};
/** Whether each of those models is drawn. */
const overlay = (host: HTMLElement, url: string) =>
  overlayModels(host, url).map(drawn);
function measured(
  q0: number,
  ratio: number | null = 0.4,
): RobotStudioMeasurement {
  const joints = [
    ...FR3_INITIAL_JOINTS,
  ] as RobotStudioMeasurement["joints_rad"];
  joints[0] = q0;
  return {
    joints_rad: joints,
    gripper:
      ratio === null ? null : { opening_width_m: ROBOTIQ_STROKE_M * ratio },
    reported_ee: null,
  };
}

describe("Robot studio measured overlay (real scene, real Canvas)", () => {
  test("the measured arm and gripper load at the first edit, once; follow/edit switches and gripper flicker only show or hide them", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    const shown = () => ({
      arm: overlay(host, FR3_URL),
      gripper: overlay(host, ROBOTIQ_MODEL_URL),
    });
    await act(async () => telemetry.onMeasurement(measured(0.25)));
    // Following, before any edit: no overlay is loaded.
    expect(shown()).toEqual({ arm: [], gripper: [] });
    await act(async () => telemetry.onUseMeasurement(measured(0.25)));
    expect(shown()).toEqual({ arm: [true], gripper: [true] });
    // Gripper feedback lost and back while editing.
    await act(async () => telemetry.onMeasurement(measured(0.3, null)));
    expect(shown()).toEqual({ arm: [true], gripper: [false] });
    await act(async () => telemetry.onMeasurement(measured(0.3, 0.6)));
    expect(shown()).toEqual({ arm: [true], gripper: [true] });
    // Follow, then edit again.
    await act(async () => telemetry.onFollowMeasurement(measured(0.3, 0.6)));
    expect(shown()).toEqual({ arm: [false], gripper: [false] });
    await act(async () => telemetry.onUseMeasurement(measured(0.3, 0.6)));
    await settle();
    expect(shown()).toEqual({ arm: [true], gripper: [true] });
    // One preview and one measured model each, loaded once (the arm is 9
    // requests and the gripper 10 on the real page).
    const count = (url: string) => loads.filter((u) => u === url).length;
    expect([count(FR3_URL), count(ROBOTIQ_MODEL_URL)]).toEqual([2, 2]);
  });

  test("a page render that brings no new sample does not re-pose the measured arm", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    await act(async () => telemetry.onMeasurement(measured(0.25)));
    await act(async () => telemetry.onUseMeasurement(measured(0.25)));
    await settle();
    const [arm] = overlayModels(host, FR3_URL);
    const poses = arm.poses;
    // Choosing another camera re-renders the whole page; the sample is the same.
    const camera = host.querySelector<HTMLSelectElement>(
      'select[aria-label="Camera"]',
    )!;
    camera.value = "front";
    await fire(camera, new Event("change", { bubbles: true }));
    await settle();
    expect(arm.poses).toBe(poses);
    // A new sample does pose it: seven joints.
    await act(async () => telemetry.onMeasurement(measured(0.3)));
    expect(arm.poses).toBe(poses + 7);
  });
});

describe("Robot studio orbit camera and reduced motion (real scene, real Canvas)", () => {
  // drei's OrbitControls damps by default: the camera keeps turning for a
  // moment after a drag, motion that prefers-reduced-motion asks to drop.
  const damping = async () => {
    const { host } = await render(<RobotStudio />);
    await settle();
    return (stateOf(host).controls as unknown as { enableDamping: boolean })
      .enableDamping;
  };

  test("damping is on by default and off when the in-app motion setting is reduce", async () => {
    webgl = true;
    expect(await damping()).toBe(true);
    document.documentElement.setAttribute("data-motion", "reduce");
    expect(await damping()).toBe(false);
  });

  test("a system preference for less motion turns damping off, and the in-app 'full' setting turns it on again", async () => {
    webgl = true;
    const restore = mockMatchMedia(["prefers-reduced-motion"]);
    try {
      expect(await damping()).toBe(false);
      document.documentElement.setAttribute("data-motion", "full");
      expect(await damping()).toBe(true);
    } finally {
      restore();
    }
  });
});

describe("Robot studio Fit view (real scene, real Canvas)", () => {
  const fitButton = (host: HTMLElement) =>
    Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent === "Fit view",
    )!;
  /** Inside the camera's view: projects within the frustum. */
  const inView = (host: HTMLElement, point: readonly number[]) => {
    const { camera } = stateOf(host);
    camera.updateMatrixWorld();
    const p = new THREE.Vector3(...point).project(camera);
    return Math.abs(p.x) <= 1 && Math.abs(p.y) <= 1 && p.z > -1 && p.z < 1;
  };
  const orbitTarget = (host: HTMLElement) =>
    (
      stateOf(host).controls as unknown as { target: THREE.Vector3 }
    ).target.toArray();
  const unit = (from: readonly number[], to: readonly number[]) =>
    new THREE.Vector3(...from).sub(new THREE.Vector3(...to)).normalize();

  test("frames the whole workspace box from the chosen camera's direction", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    const box = {
      min: [-0.9, -0.9, 0] as [number, number, number],
      max: [0.9, 0.9, 1.4] as [number, number, number],
    };
    await act(async () => workspace.onChange(box));
    await settle();
    const corners = [0, 1, 2, 3, 4, 5, 6, 7].map((i) => [
      i & 1 ? box.max[0] : box.min[0],
      i & 2 ? box.max[1] : box.min[1],
      i & 4 ? box.max[2] : box.min[2],
    ]);
    // The preset alone leaves part of this box out of view.
    expect(corners.every((c) => inView(host, c))).toBe(false);
    await click(fitButton(host));
    await settle();
    expect(corners.every((c) => inView(host, c))).toBe(true);
    // Nothing else is drawn before the first measured pose: the box's centre.
    orbitTarget(host).forEach((v, i) =>
      expect(v).toBeCloseTo((box.min[i] + box.max[i]) / 2, 9),
    );
    const { camera } = stateOf(host);
    expect(
      unit(camera.position.toArray(), orbitTarget(host)).distanceTo(
        unit(FR3_VIEW_POSITIONS.perspective, FR3_ORBIT_TARGET),
      ),
    ).toBeLessThan(1e-9);
  });

  test("with the arm shown it frames the arm and the gripper", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    const sample = measured(2.5);
    await act(async () => telemetry.onMeasurement(sample));
    await settle();
    const flange = forwardPose(sample.joints_rad).position;
    await click(fitButton(host));
    await settle();
    // The arm's model sits at the base, the gripper at the flange.
    expect(inView(host, [0, 0, 0])).toBe(true);
    expect(inView(host, flange)).toBe(true);
    expect(
      new THREE.Vector3(...orbitTarget(host)).distanceTo(
        new THREE.Vector3(...FR3_ORBIT_TARGET),
      ),
    ).toBeGreaterThan(0.01);
  });

  test("choosing a camera still applies its preset", async () => {
    webgl = true;
    const { host } = await render(<RobotStudio />);
    await settle();
    await act(async () =>
      workspace.onChange({ min: [-0.9, -0.9, 0], max: [0.9, 0.9, 1.4] }),
    );
    await click(fitButton(host));
    await settle();
    const select = host.querySelector<HTMLSelectElement>(
      'select[aria-label="Camera"]',
    )!;
    select.value = "top";
    await fire(select, new Event("change", { bubbles: true }));
    await settle();
    const { camera } = stateOf(host);
    camera.position
      .toArray()
      .forEach((v, i) => expect(v).toBeCloseTo(FR3_VIEW_POSITIONS.top[i], 9));
    orbitTarget(host).forEach((v, i) =>
      expect(v).toBeCloseTo(FR3_ORBIT_TARGET[i], 9),
    );
  });
});
