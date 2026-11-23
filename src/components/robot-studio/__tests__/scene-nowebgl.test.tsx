// The studio scene with the real <Canvas> (React Three Fiber) in a DOM without
// WebGL: happy-dom's canvas.getContext() returns null, which is what a browser
// with WebGL turned off answers. Without the guard the renderer's "Error
// creating WebGL context." was an unhandled promise rejection, onLoad was
// never called and the page said "Loading" forever, with no Reload button.
import { render, setupDom } from "@/components/ds/__tests__/dom";
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  test,
} from "bun:test";
import { act, type ComponentProps } from "react";
import {
  FR3_INITIAL_JOINTS,
  forwardPose,
} from "@/lib/robot-studio/fr3-kinematics";
import RobotStudioScene from "../scene";
import { DEFAULT_TOOL_DRAFT } from "../tool-draft";

setupDom();

// react-use-measure gives the Canvas a size only when the container has one.
// (The DOM is removed after the file, so nothing needs restoring.)
beforeAll(() => {
  HTMLElement.prototype.getBoundingClientRect = function () {
    return new DOMRect(0, 0, 400, 300);
  };
});

const rejections: unknown[] = [];
const onRejection = (reason: unknown) => rejections.push(reason);
process.on("unhandledRejection", onRejection);
afterAll(() => process.off("unhandledRejection", onRejection));
const consoleWarn = console.warn;
const consoleError = console.error;
afterEach(() => {
  console.warn = consoleWarn;
  console.error = consoleError;
});

type SceneProps = ComponentProps<typeof RobotStudioScene>;
const props = (calls: boolean[]): SceneProps => ({
  joints: [...FR3_INITIAL_JOINTS],
  poseVisible: true,
  toolVisible: true,
  openingRatio: 1,
  toolDraft: DEFAULT_TOOL_DRAFT,
  measuredJoints: null,
  measuredOpeningRatio: null,
  workspaceBox: null,
  target: forwardPose(FR3_INITIAL_JOINTS),
  mode: "view",
  space: "world",
  view: "perspective",
  viewRevision: 0,
  cancelRevision: 0,
  waypoints: [],
  onTarget: () => {},
  onDragStart: () => {},
  onDragEnd: () => {},
  onLoad: (ok) => calls.push(ok),
});

const logged = { warn: [] as unknown[][], error: [] as unknown[][] };
async function mount(calls: boolean[]) {
  logged.warn = [];
  logged.error = [];
  console.warn = (...args: unknown[]) => void logged.warn.push(args);
  console.error = (...args: unknown[]) => void logged.error.push(args);
  const rendered = await render(<RobotStudioScene {...props(calls)} />);
  // The Canvas measures its container on a resize, then runs its async
  // configure after every render; the resizes and re-renders below (the
  // page re-renders on every telemetry sample) give it the chances to retry.
  for (let i = 0; i < 5; i++) {
    await act(async () => {
      window.dispatchEvent(new Event("resize"));
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
    await rendered.rerender(<RobotStudioScene {...props(calls)} />);
  }
}

describe("RobotStudioScene with no WebGL (the real Canvas)", () => {
  test("reports failure once, with no unhandled rejection and no log flood", async () => {
    const calls: boolean[] = [];
    await mount(calls);
    expect(calls).toEqual([false]);
    expect(rejections).toEqual([]);
    // Our one line, and the renderer's own for the one attempt.
    expect(logged.warn).toHaveLength(1);
    expect(logged.error).toHaveLength(1);
  });
});
