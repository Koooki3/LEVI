// The studio page with the real scene and the real <Canvas>: no WebGL, and a
// WebGL context lost while the scene is shown, both bring up the page's error
// state with "Reload model" by themselves, and the button mounts a new scene.
// Stand-ins: the renderer (happy-dom has no WebGL; it is what the guard
// builds, so the guard's failure path is the real one), the URDF loader (no
// network), and the panels that poll the server.
import { click, render, setupDom } from "@/components/ds/__tests__/dom";
import { act } from "react";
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
import * as realGuardModule from "@/components/robot-3d/webgl-guard";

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
// releases them.
let holdLoads = false;
let held: Array<() => void> = [];
class FakeURDFLoader {
  loadMeshCb: unknown = null;
  constructor(private manager: THREE.LoadingManager) {}
  load(_url: string, onLoad: (model: THREE.Group) => void) {
    const model = Object.assign(new THREE.Group(), {
      setJointValue() {},
    });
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
mock.module("../telemetry-panel", () => ({ default: () => null }));
mock.module("../manual-controls", () => ({ default: () => null }));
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
  console.warn = () => {};
  console.error = () => {};
});
afterEach(() => {
  console.warn = consoleWarn;
  console.error = consoleError;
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
