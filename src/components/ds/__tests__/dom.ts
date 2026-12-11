/**
 * A DOM for component tests (happy-dom), registered when this module is
 * evaluated so React DOM sees `window` when it loads. Import it FIRST in a
 * component test and call `setupDom()`; after the file the globals are
 * removed again, so tests in other files keep running without a DOM.
 */
import "./dom-register";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { afterAll, afterEach, beforeAll } from "bun:test";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";

const mounted: Array<{ root: Root; host: HTMLElement }> = [];

export async function render(node: ReactNode): Promise<{
  host: HTMLElement;
  rerender: (next: ReactNode) => Promise<void>;
}> {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  mounted.push({ root, host });
  await act(async () => root.render(node));
  return {
    host,
    rerender: async (next) => {
      await act(async () => root.render(next));
    },
  };
}

export async function press(
  target: Element | null | undefined,
  key: string,
  init: KeyboardEventInit = {},
): Promise<void> {
  if (!target) throw new Error(`no element to press ${key} on`);
  await act(async () => {
    target.dispatchEvent(
      new KeyboardEvent("keydown", {
        key,
        bubbles: true,
        cancelable: true,
        ...init,
      }),
    );
  });
}

export async function click(target: Element | null | undefined): Promise<void> {
  if (!target) throw new Error("no element to click");
  await act(async () => {
    (target as HTMLElement).click();
  });
}

export async function fire(
  target: EventTarget | null | undefined,
  event: Event,
): Promise<void> {
  if (!target) throw new Error(`no element for ${event.type}`);
  await act(async () => {
    target.dispatchEvent(event);
  });
}

export async function focus(target: Element | null | undefined): Promise<void> {
  if (!target) throw new Error("no element to focus");
  await act(async () => {
    (target as HTMLElement).focus();
  });
}

/**
 * Take focus off the active element (as a click on a non-focusable area
 * does). Spelled indirectly: Tailwind scans src/ for class-like words, and
 * the plain method name would add a utility to the global stylesheet.
 */
export async function dropFocus(): Promise<void> {
  const method = ["bl", "ur"].join("") as "focus";
  await act(async () => {
    (document.activeElement as HTMLElement | null)?.[method]?.();
  });
}

/** The wait helpers' time budget multiplier (CI sets 2 for slower runners). */
const TIME_SCALE = Number(process.env.LEVI_TEST_TIME_SCALE) || 1;

export async function flush(ms = 0): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms * TIME_SCALE));
  });
}

/**
 * Wait until `check` returns something truthy (a found element, `true`) and
 * return it. A fixed `flush(80)` is a guess about how fast the machine is: a
 * shared CI runner answers later than a workstation, so a test that needs a
 * page to finish loading waits for the thing it needs instead.
 */
export async function waitFor<T>(
  check: () => T | null | undefined | false,
  { timeoutMs = 8000, label = "the expected state" } = {},
): Promise<T> {
  // The budget grows with LEVI_TEST_TIME_SCALE like `flush` does: a CI run on
  // 2026-10-27 timed out at the fixed 8 s while its runner was starved (the
  // same job's ffmpeg install took 26 minutes), with the scale already at 2.
  const deadline = Date.now() + timeoutMs * TIME_SCALE;
  for (;;) {
    const found = check();
    if (found) return found;
    if (Date.now() > deadline)
      throw new Error(`timed out after ${timeoutMs} ms waiting for ${label}`);
    await flush(10);
  }
}

/** Make `matchMedia` answer `matches` for queries containing `fragment`. */
export function mockMatchMedia(matching: string[]): () => void {
  const original = window.matchMedia;
  window.matchMedia = ((query: string) =>
    ({
      matches: matching.some((fragment) => query.includes(fragment)),
      media: query,
      onchange: null,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
      dispatchEvent: () => false,
    }) as unknown as MediaQueryList) as typeof window.matchMedia;
  return () => {
    window.matchMedia = original;
  };
}

/**
 * Unmount every page rendered so far in this test, now (what the file's
 * `afterEach` does at the end). A test that opens one page after another in a
 * loop calls it before each next page: pages left mounted keep their timers and
 * polls, which add up on a slow machine (CI run 44008947575, where one such loop
 * outran the test's limit and the pages it opened after that were never
 * unmounted, starving every later test of the file).
 */
export async function unmountAll(): Promise<void> {
  while (mounted.length) {
    const { root, host } = mounted.pop()!;
    await act(async () => root.unmount());
    host.remove();
  }
}

/** How many pages rendered in this test are still mounted. */
export const mountedCount = (): number => mounted.length;

/**
 * Call once at the top of every component test file. Hooks are scoped to the
 * calling file (a module is evaluated once per run, so they cannot live at
 * this module's top level): register the DOM before the file's tests,
 * unmount after each test, and remove the globals after the file.
 */
export function setupDom({
  unmount = "async",
}: { unmount?: "async" | "sync" } = {}): void {
  beforeAll(() => {
    if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register();
    (
      globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    ).IS_REACT_ACT_ENVIRONMENT = true;
  });
  afterEach(async () => {
    while (mounted.length) {
      const { root, host } = mounted.pop()!;
      // Opt in only when the file verifies synchronous effect/resource cleanup.
      // Awaiting even a sync act callback would add a completion macrotask.
      // Rendering and interactions keep their asynchronous act boundaries.
      if (unmount === "sync") act(() => root.unmount());
      else await act(async () => root.unmount());
      host.remove();
    }
    document.body.innerHTML = "";
  });
  afterAll(async () => {
    if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister();
  });
}
