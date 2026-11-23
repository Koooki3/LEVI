// The panel with the real scene and the real <Canvas> where WebGL cannot be
// created: the error state with Retry comes up by itself (no fake scene that
// throws), and Retry mounts a new scene that works once WebGL is back.
// Only the renderer is a stand-in (happy-dom has no WebGL): it is what the
// guard builds, so the guard's failure path is the real one.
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
import type * as THREE from "three";
import { detectFr3Replay } from "@/lib/replay/fr3-columns";
import { TimeProvider } from "@/context/time-context";
import { LocaleProvider } from "@/components/levi-locale";
import * as realGuardModule from "../webgl-guard";

// Kept before the mock below replaces the module (bun updates live bindings).
const real = { ...realGuardModule };
const guard = real.createGuardedRenderer;

let webgl = false;
// A renderer that accepts anything R3F does to it.
const anything = (): unknown =>
  new Proxy(function () {}, {
    get: (_target, key) => (key === "then" ? undefined : anything()),
    set: () => true,
    apply: () => anything(),
  });
// Not a thenable: the guard hands it over through Promise.resolve, which would
// otherwise wait on its `then` forever and the scene would never render.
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
let attempts = 0;
mock.module("../webgl-guard", () => ({
  ...real,
  createGuardedRenderer: (
    extra: Parameters<typeof guard>[0],
    onFailure: Parameters<typeof guard>[1],
  ) =>
    guard(extra, onFailure, () => {
      attempts++;
      if (!webgl) throw new Error("Error creating WebGL context.");
      return stub;
    }),
}));
// next/dynamic would load the scene lazily; here it is the real scene at once.
const { default: RealScene } = await import("../replay-scene");
mock.module("next/dynamic", () => ({ default: () => RealScene }));
const { default: ReplayPanel } = await import("../replay-panel");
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
  window.sessionStorage.clear();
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

const poseNames = ["x", "y", "z", "rx", "ry", "rz"];
const detection = detectFr3Replay({ robot_type: "generic_arm" }, [
  "timestamp",
  ...poseNames.map((n) => `observation.state | ${n}`),
]);
const rows = Array.from({ length: 6 }, (_, i) => ({
  timestamp: i * 0.5,
  "observation.state | x": 0.3 + i * 0.01,
  "observation.state | y": 0,
  "observation.state | z": 0.4,
  "observation.state | rx": 3,
  "observation.state | ry": 0.1,
  "observation.state | rz": 0,
}));

const settle = async () => {
  for (let i = 0; i < 5; i++) {
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
};
const ui = (
  <LocaleProvider>
    <TimeProvider duration={3}>
      <ReplayPanel detection={detection} rows={rows} video={null} />
    </TimeProvider>
  </LocaleProvider>
);

describe("ReplayPanel where WebGL cannot be created (real scene, real Canvas)", () => {
  test("pose mode: the alert with Retry comes up by itself, nothing is thrown, one attempt", async () => {
    const { host } = await render(ui);
    await settle();
    const alert = host.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert!.textContent).toContain("The 3D view could not start");
    expect(
      Array.from(alert!.querySelectorAll("button")).some(
        (b) => b.textContent === "Retry",
      ),
    ).toBe(true);
    expect(attempts).toBe(1);
    expect(rejections).toEqual([]);
  });

  test("Retry with WebGL back mounts the scene and clears the alert", async () => {
    const { host } = await render(ui);
    await settle();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    webgl = true;
    const retry = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent === "Retry",
    );
    await click(retry!);
    await settle();
    expect(host.querySelector('[role="alert"]')).toBeNull();
    expect(host.querySelector("canvas")).not.toBeNull();
    expect(attempts).toBe(2);
    expect(rejections).toEqual([]);
  });

  test("Retry with WebGL still missing shows the alert again, one new attempt", async () => {
    const { host } = await render(ui);
    await settle();
    const retry = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent === "Retry",
    );
    await click(retry!);
    await settle();
    expect(host.querySelector('[role="alert"]')).not.toBeNull();
    expect(attempts).toBe(2);
  });

  test("WebGL available from the start: no alert (the regression guard)", async () => {
    webgl = true;
    const { host } = await render(ui);
    await settle();
    expect(host.querySelector('[role="alert"]')).toBeNull();
    expect(host.querySelector("canvas")).not.toBeNull();
    expect(attempts).toBe(1);
  });
});

describe("ReplayPanel when the WebGL context is lost (real scene, real Canvas)", () => {
  const lose = (canvas: Element) => {
    const event = new Event("webglcontextlost", { cancelable: true });
    canvas.dispatchEvent(event);
    return event;
  };
  const retryButton = (host: HTMLElement) =>
    Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent === "Retry",
    );

  test("a loss after the scene started shows the alert with Retry; Retry mounts a new scene", async () => {
    webgl = true;
    const { host } = await render(ui);
    await settle();
    const first = host.querySelector("canvas")!;
    expect(host.querySelector('[role="alert"]')).toBeNull();
    let event: Event | null = null;
    await act(async () => {
      event = lose(first);
    });
    expect(event!.defaultPrevented).toBe(true);
    const alert = host.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain("The 3D view could not start");
    expect(retryButton(host)).toBeDefined();
    await click(retryButton(host)!);
    await settle();
    expect(host.querySelector('[role="alert"]')).toBeNull();
    const second = host.querySelector("canvas")!;
    expect(second).not.toBe(first);
    expect(attempts).toBe(2);
    expect(rejections).toEqual([]);
  });

  test("Hide then Show: the hidden scene's canvas losing its context afterwards does not fail the new one", async () => {
    // R3F force-loses the context of an unmounted Canvas 500 ms after the
    // unmount, so a quick Hide and Show sees the old canvas lose its context
    // while the new scene runs. Reported, it would replace the new scene with
    // the alert.
    webgl = true;
    const { host } = await render(ui);
    await settle();
    const first = host.querySelector("canvas")!;
    const toggle = (label: string) =>
      Array.from(host.querySelectorAll("button")).find(
        (b) => b.textContent === label,
      )!;
    await click(toggle("Hide 3D replay"));
    expect(host.querySelector("canvas") === null).toBe(true);
    await click(toggle("Show 3D replay"));
    await settle();
    const second = host.querySelector("canvas");
    expect(second !== null && second !== first).toBe(true);
    await act(async () => void lose(first));
    expect(
      host.querySelector('[role="alert"]')?.textContent ?? null,
    ).toBeNull();
    expect(host.querySelector("canvas") === second).toBe(true);
  });

  test("the old canvas losing its context after it was taken down is not reported", async () => {
    // R3F force-loses the context of an unmounted Canvas 500 ms after the
    // unmount: that is the scene going away, not a failure of the new one.
    webgl = true;
    const { host } = await render(ui);
    await settle();
    const first = host.querySelector("canvas")!;
    await act(async () => void lose(first));
    await click(retryButton(host)!);
    await settle();
    expect(host.querySelector('[role="alert"]')).toBeNull();
    await act(async () => void lose(first));
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });
});
