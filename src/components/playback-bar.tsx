// Modified for LEVI (2026); see NOTICE and docs/UPSTREAM.md.
"use client";
import { useLocale } from "./levi-locale";
import React, { useCallback, useRef } from "react";
import {
  ChevronFirst,
  ChevronLast,
  Pause,
  Play,
  Repeat,
  Rewind,
  FastForward,
  RotateCcw,
  StepBack,
  StepForward,
} from "lucide-react";
import { IconButton, Kbd, Menu } from "@/components/ds";
import {
  frameIndexAt,
  PLAYBACK_RATES,
  setHoveredTime,
  useHoveredTime,
  useTime,
} from "../context/time-context";
import { nextMark, useObjectMarks } from "./object-marks";
import "@/components/viewer/viewer.css";

export { formatClock } from "@/components/viewer/time-format";
import { formatClockPrecise } from "@/components/viewer/time-format";

const DRIFT_WARN_MS = 150;

/**
 * Isolated leaf subscribing to hoverTimeStore so pointer motion over the
 * scrubber or telemetry charts moves only this hairline + readout without
 * re-rendering the parent transport controls or video elements.
 */
function ScrubberHoverOverlay({
  duration,
  fps,
  frameTimestamps,
}: {
  duration: number;
  fps: number;
  frameTimestamps?: readonly number[];
}) {
  const hoveredTime = useHoveredTime();
  if (hoveredTime === null || duration <= 0) return null;
  const pct = Math.max(0, Math.min(100, (hoveredTime / duration) * 100));
  const frame = frameIndexAt(hoveredTime, fps, frameTimestamps);
  return (
    <span
      aria-hidden="true"
      className="vw-scrubber-hover"
      style={{ left: `${pct}%` }}
    >
      <span className="vw-scrubber-hover__tip ds-mono ds-num">
        {formatClockPrecise(hoveredTime)} · F{frame}
      </span>
    </span>
  );
}

const PlaybackBar: React.FC = () => {
  const {
    duration,
    isPlaying,
    setIsPlaying,
    currentTime,
    seek,
    fps,
    frameTimestamps,
    totalFrames,
    stepFrame,
    playbackRate,
    setPlaybackRate,
    loop,
    setLoop,
    seeking,
    cameraSyncDriftMs,
  } = useTime();
  const objectMarks = useObjectMarks();
  const trackRef = useRef<HTMLSpanElement | null>(null);

  const sliderActiveRef = React.useRef(false);
  const wasPlayingRef = React.useRef(false);
  const sliderValueRef = React.useRef(currentTime);
  const [sliderValue, setSliderValue] = React.useState(currentTime);

  React.useEffect(() => {
    if (!sliderActiveRef.current) {
      sliderValueRef.current = currentTime;
      setSliderValue(currentTime);
    }
  }, [currentTime]);

  const handleSliderChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const t = Number(e.target.value);
    sliderValueRef.current = t;
    setSliderValue(t);
    seek(t, "external", { exact: true });
  };

  const handleSliderMouseDown = () => {
    sliderActiveRef.current = true;
    wasPlayingRef.current = isPlaying;
    setIsPlaying(false);
  };

  const handleSliderMouseUp = () => {
    sliderActiveRef.current = false;
    seek(sliderValueRef.current, "external", { exact: true });
    if (wasPlayingRef.current) {
      setIsPlaying(true);
    }
  };

  const handleTrackPointerMove = useCallback(
    (e: React.PointerEvent<HTMLSpanElement>) => {
      const rect = trackRef.current?.getBoundingClientRect();
      if (!rect || rect.width <= 0 || duration <= 0) return;
      const frac = Math.max(
        0,
        Math.min(1, (e.clientX - rect.left) / rect.width),
      );
      setHoveredTime(frac * duration);
    },
    [duration],
  );

  const handleTrackPointerLeave = useCallback(() => {
    setHoveredTime(null);
  }, []);

  // Blur transport buttons after pointer click so Space continues to toggle
  // play/pause instead of re-triggering the last clicked step button.
  const blurAfterPointer = (e: React.MouseEvent<HTMLButtonElement>) => {
    if (e.detail > 0) e.currentTarget.blur();
  };

  const { t } = useLocale();
  const safeDuration = Math.max(0, duration);
  const playedPct =
    safeDuration > 0
      ? Math.max(0, Math.min(100, (sliderValue / safeDuration) * 100))
      : 0;
  const frameIdx = frameIndexAt(sliderValue, fps, frameTimestamps);
  const maxFrameIdx = Math.max(0, totalFrames - 1);
  const showDrift = !seeking && cameraSyncDriftMs >= DRIFT_WARN_MS;

  return (
    <div className="vw-playback" role="group" aria-label={t("Playback")}>
      <div className="vw-playback-buttons">
        <IconButton
          icon={RotateCcw}
          label={t("Rewind from start")}
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            seek(0, "external", { exact: true });
          }}
        />
        <IconButton
          icon={StepBack}
          label={t("Previous frame")}
          shortcut=","
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            stepFrame(-1);
          }}
        />
        <IconButton
          icon={Rewind}
          label={t("Jump backward 5 seconds")}
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            seek(Math.max(0, currentTime - 5), "external", { exact: true });
          }}
        />
        <IconButton
          icon={isPlaying ? Pause : Play}
          label={t(isPlaying ? "Pause" : "Play")}
          shortcut="Space"
          variant="secondary"
          className="vw-play-btn"
          onClick={(e) => {
            blurAfterPointer(e);
            setIsPlaying(!isPlaying);
          }}
        />
        <IconButton
          icon={FastForward}
          label={t("Jump forward 5 seconds")}
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            seek(Math.min(safeDuration, currentTime + 5), "external", {
              exact: true,
            });
          }}
        />
        <IconButton
          icon={StepForward}
          label={t("Next frame")}
          shortcut="."
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            stepFrame(1);
          }}
        />
        {objectMarks.length > 0 && (
          <IconButton
            icon={ChevronFirst}
            label={t("Previous annotated frame")}
            size="sm"
            onClick={(e) => {
              blurAfterPointer(e);
              const target = nextMark(currentTime, -1);
              if (target != null) seek(target, "external", { exact: true });
            }}
          />
        )}
      </div>

      <span
        ref={trackRef}
        className="vw-scrubber"
        onPointerMove={handleTrackPointerMove}
        onPointerLeave={handleTrackPointerLeave}
      >
        <span aria-hidden="true" className="vw-scrubber-rail">
          <span
            className="vw-scrubber-fill"
            style={{ width: `${playedPct}%` }}
          />
        </span>
        <input
          type="range"
          min={0}
          max={safeDuration}
          step={0.01}
          value={sliderValue}
          onChange={handleSliderChange}
          onMouseDown={handleSliderMouseDown}
          onMouseUp={handleSliderMouseUp}
          onTouchStart={handleSliderMouseDown}
          onTouchEnd={handleSliderMouseUp}
          className="ds-focus"
          aria-label={t("Seek video")}
          aria-valuetext={`${formatClockPrecise(sliderValue)} / ${formatClockPrecise(safeDuration)} · F${frameIdx}/${maxFrameIdx}`}
        />
        {/* Ticks and hover cursor sit over the track and ignore pointer events. */}
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        >
          {safeDuration > 0 &&
            objectMarks.map((mark) => (
              <span
                key={mark}
                className="vw-scrubber-mark"
                style={{ left: `${(mark / safeDuration) * 100}%` }}
              />
            ))}
          <ScrubberHoverOverlay
            duration={safeDuration}
            fps={fps}
            frameTimestamps={frameTimestamps}
          />
        </span>
      </span>

      {objectMarks.length > 0 && (
        <IconButton
          icon={ChevronLast}
          label={t("Next annotated frame")}
          size="sm"
          onClick={(e) => {
            blurAfterPointer(e);
            const target = nextMark(currentTime, 1);
            if (target != null) seek(target, "external", { exact: true });
          }}
        />
      )}

      <div className="vw-transport-meta">
        <span className="vw-time ds-mono ds-num">
          {formatClockPrecise(sliderValue)} / {formatClockPrecise(safeDuration)}
        </span>
        <span className="vw-frame-chip ds-mono ds-num">
          F {String(frameIdx).padStart(String(maxFrameIdx).length, "0")}/
          {maxFrameIdx} · {Math.round(fps)} Hz
        </span>
        {seeking && (
          <span className="vw-sync-pill vw-sync-pill--seeking" role="status">
            {t("Seeking")}
          </span>
        )}
        {showDrift && (
          <span className="vw-sync-pill vw-sync-pill--drift" role="status">
            Δ {cameraSyncDriftMs} ms
          </span>
        )}
      </div>

      <div className="vw-transport-extras">
        <Menu
          label={`${playbackRate}×`}
          variant="ghost"
          align="end"
          tooltip={t("Playback speed")}
          triggerClassName="vw-speed-trigger ds-mono ds-num"
          items={PLAYBACK_RATES.map((rate) => ({
            id: String(rate),
            label: `${rate}×`,
            checked: playbackRate === rate,
            onSelect: () => setPlaybackRate(rate),
          }))}
        />
        <IconButton
          icon={Repeat}
          label={t(loop ? "Loop enabled" : "Loop disabled")}
          shortcut="L"
          size="sm"
          pressed={loop}
          onClick={(e) => {
            blurAfterPointer(e);
            setLoop(!loop);
          }}
        />
      </div>

      <div className="vw-shortcut-hints" aria-hidden="true">
        <span>
          <Kbd>{t("Space")}</Kbd>
          <Kbd>,</Kbd>
          <Kbd>.</Kbd>
        </span>
      </div>
    </div>
  );
};

export default PlaybackBar;
