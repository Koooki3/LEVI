// A WebGL context lost while a scene is shown (GPU reset, driver hiccup, the
// browser evicting a context) fires `webglcontextlost` on the canvas and
// nothing else. These pin the shared watch both 3D scenes use.
import { render, setupDom, unmountAll } from "@/components/ds/__tests__/dom";
import { describe, expect, mock, test } from "bun:test";
import { act } from "react";
import { useContextLossWatch, watchContextLoss } from "../webgl-guard";

setupDom();

const lose = (target: EventTarget) => {
  const event = new Event("webglcontextlost", { cancelable: true });
  target.dispatchEvent(event);
  return event;
};

describe("watchContextLoss", () => {
  test("a lost context is reported once and the event is cancelled", () => {
    const canvas = new EventTarget();
    const onLost = mock(() => {});
    watchContextLoss(canvas, onLost);
    expect(lose(canvas).defaultPrevented).toBe(true);
    expect(onLost).toHaveBeenCalledTimes(1);
    // A second loss (after a restore the page did not ask for) says nothing new.
    expect(lose(canvas).defaultPrevented).toBe(true);
    expect(onLost).toHaveBeenCalledTimes(1);
  });

  test("other context events are not a loss", () => {
    const canvas = new EventTarget();
    const onLost = mock(() => {});
    watchContextLoss(canvas, onLost);
    canvas.dispatchEvent(new Event("webglcontextrestored"));
    canvas.dispatchEvent(new Event("webglcontextcreationerror"));
    expect(onLost).not.toHaveBeenCalled();
  });

  test("after stop, a loss is not reported and not cancelled", () => {
    const canvas = new EventTarget();
    const onLost = mock(() => {});
    const stop = watchContextLoss(canvas, onLost);
    stop();
    expect(lose(canvas).defaultPrevented).toBe(false);
    expect(onLost).not.toHaveBeenCalled();
  });
});

function Probe({ onLost }: { onLost: () => void }) {
  const canvas = useContextLossWatch(onLost);
  return <canvas ref={canvas} />;
}

describe("useContextLossWatch (the ref a <Canvas> takes)", () => {
  test("a loss on the mounted canvas reaches the latest callback", async () => {
    const first = mock(() => {});
    const latest = mock(() => {});
    const { host, rerender } = await render(<Probe onLost={first} />);
    await rerender(<Probe onLost={latest} />);
    const canvas = host.querySelector("canvas")!;
    await act(async () => void lose(canvas));
    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledTimes(1);
  });

  test("unmounting stops the watch: R3F force-loses an unmounted Canvas's context, which is no failure", async () => {
    const onLost = mock(() => {});
    const { host } = await render(<Probe onLost={onLost} />);
    const canvas = host.querySelector("canvas")!;
    await unmountAll();
    expect(lose(canvas).defaultPrevented).toBe(false);
    expect(onLost).not.toHaveBeenCalled();
  });
});
