import React, {
  createContext,
  useContext,
  useRef,
  useState,
  useCallback,
  useEffect,
  useMemo,
  useSyncExternalStore,
} from "react";
import {
  readBrowserStorage,
  writeBrowserStorage,
} from "@/utils/browserStorage";

// `external` (default) — user-initiated seek (slider drag, chart click,
//                        frame step, loop boundary reset). Bumps
//                        `externalSeekVersion` so sync effects drive videos.
// `video`              — the primary video reporting its own currentTime
//                        via timeupdate. Status report, not a command.
type TimeUpdateSource = "external" | "video";

export type SeekOptions = {
  /** Bypass VIDEO_SYNC_TOLERANCE (0.2s) for single-frame stepping or exact snaps. */
  exact?: boolean;
};

export const PLAYBACK_RATES = [0.25, 0.5, 1, 1.5, 2] as const;
const RATE_STORAGE_KEY = "levi-playback-rate";
const LOOP_STORAGE_KEY = "levi-playback-loop";

// ── Zero-rerender external store for cross-view hover time ─────────────
// Hovering the transport scrubber, telemetry charts, or annotation lanes
// updates at pointer frequency (~60 Hz). Keeping it outside TimeContext
// guarantees <video>, 3D Replay, and VideoOverlayCanvas never re-render on hover.
let currentHoveredTime: number | null = null;
const hoverListeners = new Set<() => void>();

export function setHoveredTime(t: number | null): void {
  const normalized = t !== null && Number.isFinite(t) ? Math.max(0, t) : null;
  if (currentHoveredTime === normalized) return;
  currentHoveredTime = normalized;
  hoverListeners.forEach((fn) => fn());
}

export function getHoveredTime(): number | null {
  return currentHoveredTime;
}

export function subscribeHoveredTime(cb: () => void): () => void {
  hoverListeners.add(cb);
  return () => {
    hoverListeners.delete(cb);
  };
}

export function useHoveredTime(): number | null {
  return useSyncExternalStore(subscribeHoveredTime, getHoveredTime, () => null);
}

// ── Pure frame index & stepping math (uniform or non-uniform timestamps) ──
export function frameIndexAt(
  time: number,
  fps: number,
  frameTimestamps?: readonly number[],
): number {
  const safeTime = Number.isFinite(time) ? Math.max(0, time) : 0;
  if (frameTimestamps && frameTimestamps.length > 0) {
    let lo = 0;
    let hi = frameTimestamps.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (frameTimestamps[mid] < safeTime) lo = mid + 1;
      else hi = mid;
    }
    if (
      lo > 0 &&
      Math.abs(frameTimestamps[lo - 1] - safeTime) <=
        Math.abs(frameTimestamps[lo] - safeTime)
    ) {
      return lo - 1;
    }
    return lo;
  }
  const safeFps = Number.isFinite(fps) && fps > 0 ? fps : 30;
  // A uniform-rate video frame k spans [k/fps, (k+1)/fps); floor with epsilon
  // aligns the displayed frame index with the decoded video frame.
  return Math.max(0, Math.floor(safeTime * safeFps + 1e-6));
}

export function stepFrameTarget(
  currentTime: number,
  delta: -1 | 1,
  duration: number,
  fps: number,
  frameTimestamps?: readonly number[],
): number {
  const safeDur = Number.isFinite(duration) && duration > 0 ? duration : 0;
  if (frameTimestamps && frameTimestamps.length > 0) {
    const idx = frameIndexAt(currentTime, fps, frameTimestamps);
    const nextIdx = Math.max(
      0,
      Math.min(frameTimestamps.length - 1, idx + delta),
    );
    return Math.max(
      0,
      Math.min(safeDur || frameTimestamps[nextIdx], frameTimestamps[nextIdx]),
    );
  }
  const safeFps = Number.isFinite(fps) && fps > 0 ? fps : 30;
  const lastIdx =
    safeDur > 0 ? Math.max(0, Math.ceil(safeDur * safeFps - 1e-6) - 1) : 0;
  const curIdx = Math.min(lastIdx, frameIndexAt(currentTime, safeFps));
  const nextIdx = Math.max(0, Math.min(lastIdx, curIdx + delta));
  if (nextIdx === 0) return 0;
  // Aim +0.25 frame past the target PTS so 1/30 rounding never lands before the
  // frame boundary, while clamping below `safeDur` avoids spurious `ended`.
  const target = (nextIdx + 0.25) / safeFps;
  const clamped =
    safeDur > 0 ? Math.min(Math.max(0, safeDur - 1e-4), target) : target;
  if (delta > 0 && nextIdx === curIdx && safeDur > 0) {
    return Math.max(Math.min(safeDur - 1e-4, currentTime), clamped);
  }
  return clamped;
}

type TimeContextType = {
  currentTime: number;
  seek: (t: number, source?: TimeUpdateSource, opts?: SeekOptions) => void;
  externalSeekVersion: number;
  exactSeekVersion: number;
  subscribe: (cb: (t: number) => void) => () => void;
  isPlaying: boolean;
  setIsPlaying: React.Dispatch<React.SetStateAction<boolean>>;
  duration: number;
  setDuration: React.Dispatch<React.SetStateAction<number>>;
  fps: number;
  frameTimestamps?: readonly number[];
  totalFrames: number;
  stepFrame: (delta: -1 | 1) => void;
  playbackRate: number;
  setPlaybackRate: (rate: number) => void;
  loop: boolean;
  setLoop: (value: boolean) => void;
  seeking: boolean;
  setSeeking: (value: boolean) => void;
  cameraSyncDriftMs: number;
  setCameraSyncDriftMs: (ms: number) => void;
};

const TimeContext = createContext<TimeContextType | undefined>(undefined);

export const useTime = () => {
  const ctx = useContext(TimeContext);
  if (!ctx) throw new Error("useTime must be used within a TimeProvider");
  return ctx;
};

const TIME_RENDER_THROTTLE_MS = 80;

function readInitialRate(): number {
  const raw = readBrowserStorage("session", RATE_STORAGE_KEY);
  const parsed = raw ? Number(raw) : NaN;
  return (PLAYBACK_RATES as readonly number[]).includes(parsed) ? parsed : 1;
}

function readInitialLoop(): boolean {
  const raw = readBrowserStorage("session", LOOP_STORAGE_KEY);
  return raw === "0" ? false : true;
}

export const TimeProvider: React.FC<{
  children: React.ReactNode;
  duration: number;
  fps?: number;
  frameTimestamps?: readonly number[];
}> = ({ children, duration: initialDuration, fps = 30, frameTimestamps }) => {
  const [currentTime, setCurrentTimeState] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [duration, setDuration] = useState(initialDuration);
  const [externalSeekVersion, setExternalSeekVersion] = useState(0);
  const [exactSeekVersion, setExactSeekVersion] = useState(0);
  const [playbackRate, setPlaybackRateState] = useState<number>(1);
  const [loop, setLoopState] = useState<boolean>(true);
  const [seeking, setSeeking] = useState(false);
  const [cameraSyncDriftMs, setCameraSyncDriftMs] = useState(0);
  const listeners = useRef<Set<(t: number) => void>>(new Set());

  // Hydrate persisted transport prefs on client without SSR mismatch.
  useEffect(() => {
    setPlaybackRateState(readInitialRate());
    setLoopState(readInitialLoop());
  }, []);

  // Reset cross-view hover cursor on episode unmount.
  useEffect(() => {
    return () => setHoveredTime(null);
  }, []);

  const setPlaybackRate = useCallback((rate: number) => {
    const valid = (PLAYBACK_RATES as readonly number[]).includes(rate)
      ? rate
      : 1;
    setPlaybackRateState(valid);
    writeBrowserStorage("session", RATE_STORAGE_KEY, String(valid));
  }, []);

  const setLoop = useCallback((value: boolean) => {
    setLoopState(value);
    writeBrowserStorage("session", LOOP_STORAGE_KEY, value ? "1" : "0");
  }, []);

  // Keep authoritative time in a ref so subscribers and sync effects see it
  // immediately without waiting for a React render cycle.
  const timeRef = useRef(0);
  const durationRef = useRef(duration);
  durationRef.current = duration;
  const rafId = useRef<number | null>(null);
  const lastRenderTime = useRef(0);

  const updateTime = useCallback(
    (t: number, source: TimeUpdateSource = "external", opts?: SeekOptions) => {
      timeRef.current = t;
      listeners.current.forEach((fn) => fn(t));

      if (source === "external") {
        lastRenderTime.current = performance.now();
        setCurrentTimeState(t);
        setExternalSeekVersion((v) => v + 1);
        if (opts?.exact) setExactSeekVersion((v) => v + 1);
        return;
      }

      if (rafId.current === null) {
        rafId.current = requestAnimationFrame(() => {
          rafId.current = null;
          const now = performance.now();
          if (now - lastRenderTime.current >= TIME_RENDER_THROTTLE_MS) {
            lastRenderTime.current = now;
            setCurrentTimeState(timeRef.current);
          }
        });
      }
    },
    [],
  );

  const safeFps = Number.isFinite(fps) && fps > 0 ? fps : 30;
  const totalFrames = useMemo(() => {
    if (frameTimestamps && frameTimestamps.length > 0) {
      return frameTimestamps.length;
    }
    return Math.max(1, Math.round(Math.max(0, duration) * safeFps));
  }, [frameTimestamps, duration, safeFps]);

  const stepFrame = useCallback(
    (delta: -1 | 1) => {
      setIsPlaying(false);
      const target = stepFrameTarget(
        timeRef.current,
        delta,
        durationRef.current,
        safeFps,
        frameTimestamps,
      );
      updateTime(target, "external", { exact: true });
    },
    [safeFps, frameTimestamps, updateTime],
  );

  useEffect(() => {
    return () => {
      if (rafId.current !== null) cancelAnimationFrame(rafId.current);
    };
  }, []);

  useEffect(() => {
    if (!isPlaying) {
      setCurrentTimeState(timeRef.current);
    }
  }, [isPlaying]);

  const subscribe = useCallback((cb: (t: number) => void) => {
    listeners.current.add(cb);
    return () => {
      listeners.current.delete(cb);
    };
  }, []);

  const value = useMemo<TimeContextType>(
    () => ({
      currentTime,
      seek: updateTime,
      externalSeekVersion,
      exactSeekVersion,
      subscribe,
      isPlaying,
      setIsPlaying,
      duration,
      setDuration,
      fps: safeFps,
      frameTimestamps,
      totalFrames,
      stepFrame,
      playbackRate,
      setPlaybackRate,
      loop,
      setLoop,
      seeking,
      setSeeking,
      cameraSyncDriftMs,
      setCameraSyncDriftMs,
    }),
    [
      currentTime,
      updateTime,
      externalSeekVersion,
      exactSeekVersion,
      subscribe,
      isPlaying,
      duration,
      safeFps,
      frameTimestamps,
      totalFrames,
      stepFrame,
      playbackRate,
      setPlaybackRate,
      loop,
      setLoop,
      seeking,
      cameraSyncDriftMs,
    ],
  );

  return <TimeContext.Provider value={value}>{children}</TimeContext.Provider>;
};
