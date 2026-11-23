// A WebGL context that cannot be created must reach the panel as a failure.
//
// React Three Fiber's <Canvas> makes the renderer inside an async function
// that nothing awaits (`run()` in its layout effect, which has no dependency
// list and so runs after every render). When `new THREE.WebGLRenderer` throws
// ("Error creating WebGL context.": WebGL is disabled, `getContext` returns
// null, the GPU process is gone) the rejection is unhandled, the Canvas's
// ErrorBoundary never sees it (it only wraps the children, which are never
// rendered), and every re-render tries again: an endless loading label, a
// blank canvas and a stream of uncaught errors. Passing `gl` as a function
// moves the construction into our hands: one attempt per mount, the failure
// reported once.
//
// A context that is lost later (a GPU reset, a driver hiccup, the browser
// evicting the oldest of too many contexts) fires `webglcontextlost` on the
// canvas and nothing else: the viewport freezes or goes black with no message.
// `useContextLossWatch` turns that event into the same failure report.
import { useEffect, useRef, type RefObject } from "react";
import * as THREE from "three";

type RendererParameters = THREE.WebGLRendererParameters;

/**
 * A `gl` function for <Canvas>. It builds the renderer from the Canvas's
 * defaults plus `extra`. If that throws, `onFailure` is called once with the
 * error and the returned promise never settles, so the Canvas goes no further
 * (it is unmounted by the panel's error state) and does not retry on its next
 * render. Make one per mount: Retry mounts a new scene, hence a new attempt.
 */
export function createGuardedRenderer(
  extra: Partial<RendererParameters>,
  onFailure: (error: unknown) => void,
  create: (parameters: RendererParameters) => THREE.WebGLRenderer = (
    parameters,
  ) => new THREE.WebGLRenderer(parameters),
) {
  let failed = false;
  return (defaults: RendererParameters): Promise<THREE.WebGLRenderer> => {
    if (!failed) {
      try {
        return Promise.resolve(create({ ...defaults, ...extra }));
      } catch (error) {
        failed = true;
        onFailure(error);
      }
    }
    return new Promise<THREE.WebGLRenderer>(() => {});
  };
}

/**
 * Call `onLost` once when the canvas's WebGL context is lost. The event is
 * cancelled (`preventDefault`), which tells the browser the page handles the
 * loss; the page shows its failure state and Retry mounts a new scene with a
 * new context, rather than restoring this one in place. Returns the function
 * that stops watching.
 */
export function watchContextLoss(
  canvas: EventTarget,
  onLost: () => void,
): () => void {
  let reported = false;
  const lost = (event: Event) => {
    event.preventDefault();
    if (reported) return;
    reported = true;
    onLost();
  };
  canvas.addEventListener("webglcontextlost", lost);
  return () => canvas.removeEventListener("webglcontextlost", lost);
}

/**
 * A ref for `<Canvas ref={…}>` (React Three Fiber hands it the `<canvas>`
 * element) that reports a lost context through `onLost` while the scene is
 * mounted. `onLost` may change between renders. Unmounting stops the watch
 * before R3F force-loses the context of an unmounted Canvas (500 ms later, in
 * `unmountComponentAtNode`), so taking a scene down, or Retry replacing it,
 * is never reported as a failure.
 */
export function useContextLossWatch(
  onLost: () => void,
): RefObject<HTMLCanvasElement | null> {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const report = useRef(onLost);
  report.current = onLost;
  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    return watchContextLoss(element, () => report.current());
  }, []);
  return canvas;
}
