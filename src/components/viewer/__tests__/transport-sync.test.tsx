import { act } from "react";
import { describe, expect, test } from "bun:test";
import { click, flush, render, setupDom } from "@/components/ds/__tests__/dom";
import { LocaleProvider } from "@/components/levi-locale";
import PlaybackBar from "@/components/playback-bar";
import { formatTotalTime } from "@/components/stats-panel";
import {
  frameIndexAt,
  getHoveredTime,
  setHoveredTime,
  stepFrameTarget,
  TimeProvider,
  useTime,
} from "@/context/time-context";

setupDom();

function TimeProbe() {
  const { currentTime, exactSeekVersion, loop, playbackRate, stepFrame } =
    useTime();
  return (
    <div>
      <output data-testid="time">{currentTime.toFixed(3)}</output>
      <output data-testid="exact">{exactSeekVersion}</output>
      <output data-testid="loop">{String(loop)}</output>
      <output data-testid="rate">{playbackRate}</output>
      <button
        type="button"
        data-testid="step-next"
        onClick={() => stepFrame(1)}
      >
        +1
      </button>
      <button
        type="button"
        data-testid="step-prev"
        onClick={() => stepFrame(-1)}
      >
        -1
      </button>
    </div>
  );
}

describe("TimeContext v2 & Precision Transport Deck", () => {
  test("frameIndexAt and stepFrameTarget respect non-uniform frameTimestamps", () => {
    const ts = [0, 0.08, 0.19, 0.35, 0.5];
    expect(frameIndexAt(0.18, 10, ts)).toBe(2);
    expect(stepFrameTarget(0.08, 1, 0.5, 10, ts)).toBe(0.19);
    expect(stepFrameTarget(0.08, -1, 0.5, 10, ts)).toBe(0);
    expect(stepFrameTarget(0.5, 1, 0.5, 10, ts)).toBe(0.5);
  });

  test("stepFrame bumps exactSeekVersion so video sync tolerance does not swallow +1f/-1f", async () => {
    const ts = [0, 0.1, 0.2, 0.3];
    const { host } = await render(
      <LocaleProvider>
        <TimeProvider duration={0.3} fps={10} frameTimestamps={ts}>
          <TimeProbe />
          <PlaybackBar />
        </TimeProvider>
      </LocaleProvider>,
    );
    expect(host.querySelector("[data-testid=time]")!.textContent).toBe("0.000");
    expect(host.querySelector("[data-testid=exact]")!.textContent).toBe("0");
    await click(host.querySelector<HTMLElement>("[data-testid=step-next]")!);
    expect(host.querySelector("[data-testid=time]")!.textContent).toBe("0.100");
    expect(host.querySelector("[data-testid=exact]")!.textContent).toBe("1");
    await click(host.querySelector<HTMLElement>("[data-testid=step-prev]")!);
    expect(host.querySelector("[data-testid=time]")!.textContent).toBe("0.000");
    expect(host.querySelector("[data-testid=exact]")!.textContent).toBe("2");
  });

  test("PlaybackBar displays unified precise clock + frame index and syncs hoverTimeStore", async () => {
    const { host } = await render(
      <LocaleProvider>
        <TimeProvider duration={7.9} fps={10}>
          <PlaybackBar />
        </TimeProvider>
      </LocaleProvider>,
    );
    expect(host.querySelector(".vw-time")!.textContent).toContain("0:00.00");
    expect(host.querySelector(".vw-frame-chip")!.textContent).toContain(
      "10 Hz",
    );
    await act(async () => {
      setHoveredTime(2.91);
    });
    await flush(10);
    expect(getHoveredTime()).toBe(2.91);
    expect(
      host.querySelector(".vw-scrubber-hover__tip")?.textContent,
    ).toContain("0:02.91");
    await act(async () => {
      setHoveredTime(null);
    });
  });

  test("formatTotalTime formats sub-minute datasets in seconds instead of 0m", () => {
    expect(formatTotalTime(261, 10)).toBe("26.1s");
    expect(formatTotalTime(900, 10)).toBe("1m 30s");
    expect(formatTotalTime(36000, 10)).toBe("1h 0m");
  });

  test("uniform 30fps stepping advances strictly past every frame PTS and clamps before duration", () => {
    let t = 0;
    for (let expected = 1; expected <= 10; expected++) {
      t = stepFrameTarget(t, 1, 8.0, 30);
      expect(Math.floor(t * 30 + 1e-6)).toBe(expected);
      expect(t).toBeGreaterThanOrEqual(expected / 30);
      expect(t).toBeLessThan((expected + 1) / 30);
    }
    const endT = stepFrameTarget(7.98, 1, 8.0, 30);
    expect(endT).toBeLessThan(8.0);
    expect(frameIndexAt(endT, 30)).toBe(239);
    expect(stepFrameTarget(stepFrameTarget(0, 1, 8.0, 30), -1, 8.0, 30)).toBe(
      0,
    );
  });

  test("setHoveredTime updates preview store without mutating TimeContext currentTime", async () => {
    let observedTime = 0;
    function Probe() {
      const ctx = useTime();
      observedTime = ctx.currentTime;
      return null;
    }
    await render(
      <TimeProvider duration={8} fps={10}>
        <Probe />
      </TimeProvider>,
    );
    expect(observedTime).toBe(0);
    await act(async () => {
      setHoveredTime(3.45);
    });
    await flush(10);
    expect(getHoveredTime()).toBe(3.45);
    expect(observedTime).toBe(0);
    await act(async () => {
      setHoveredTime(null);
    });
  });
});
