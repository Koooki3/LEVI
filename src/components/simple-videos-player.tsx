// Modified for LEVI (2026); see NOTICE and docs/UPSTREAM.md.
"use client";
import { setObjectMarks } from "./object-marks";
import { T, useLocale } from "@/components/levi-locale";
import { Eye, Maximize2, Minimize2, X } from "lucide-react";
import { IconButton, Menu } from "@/components/ds";
import "@/components/viewer/viewer.css";
import { useEscape } from "@/components/viewer/use-escape";

import React, { useEffect, useRef } from "react";
import { useTime } from "../context/time-context";
import type { VideoInfo } from "@/types";
import type { ObjectAnnotation } from "@/types/object-annotation.types";
import { fetchObjectAnnotations } from "@/utils/annotationsClient";
import { proxyHfUrl } from "@/utils/auth";
import { VideoOverlayCanvas } from "./video-overlay-canvas";
import { LiveSegmentationCanvas } from "./live-segmentation-canvas";
import { liveSession, subscribeLive } from "@/utils/liveSegmentation";
import { ColormappedVideo } from "./colormapped-video";

const THRESHOLDS = {
  VIDEO_SYNC_TOLERANCE: 0.2,
  VIDEO_SEGMENT_BOUNDARY: 0.05,
};

const VIDEO_READY_TIMEOUT_MS = 10_000;

type VideoPlayerProps = {
  videosInfo: VideoInfo[];
  onVideosReady?: () => void;
  /** Optional current episode identity used to render object sidecar overlays. */
  annotationEpisodeId?: number;
  annotationRepoId?: string | null;
  /**
   * The first visible camera's <video> (the one whose timeupdate drives the
   * page clock) and where its segment starts in the file, or null when none
   * is shown. The 3D replay follows it frame by frame. Called again when the
   * primary camera changes (the first camera is hidden), and with null on
   * unmount.
   */
  onPrimaryVideo?: (
    primary: { el: HTMLVideoElement; segmentStart: number } | null,
  ) => void;
};

const videoEventCleanup = new WeakMap<HTMLVideoElement, () => void>();
const NO_OBJECTS: ObjectAnnotation[] = [];

export const SimpleVideosPlayer = ({
  videosInfo,
  onVideosReady,
  annotationEpisodeId,
  annotationRepoId,
  onPrimaryVideo,
}: VideoPlayerProps) => {
  const {
    currentTime,
    seek,
    externalSeekVersion,
    exactSeekVersion,
    isPlaying,
    setIsPlaying,
    playbackRate,
    loop,
    setSeeking,
    setCameraSyncDriftMs,
  } = useTime();
  const loopRef = useRef(loop);
  loopRef.current = loop;
  const playbackRateRef = useRef(playbackRate);
  playbackRateRef.current = playbackRate;
  const lastExactSeekRef = useRef(exactSeekVersion);
  const videoRefs = useRef<(HTMLVideoElement | null)[]>([]);
  // Mirror videoRefs into state so the absolutely-positioned VQA overlay can
  // re-render with the actual <video> element once it mounts. Using a ref
  // alone means the overlay's first render still sees `null`.
  const [videoEls, setVideoEls] = React.useState<(HTMLVideoElement | null)[]>(
    () => [],
  );
  // Stable ref callbacks per index. If we used inline `(el) => { ... }` here
  // React would re-invoke the callback on every render (the function identity
  // changes), which combined with `setVideoEls` would toggle state on each
  // tick and produce a "Maximum update depth exceeded" loop.
  const videoRefCallbacksRef = useRef<
    ((el: HTMLVideoElement | null) => void)[]
  >([]);
  while (videoRefCallbacksRef.current.length < videosInfo.length) {
    const idx = videoRefCallbacksRef.current.length;
    videoRefCallbacksRef.current.push((el: HTMLVideoElement | null) => {
      videoRefs.current[idx] = el;
      setVideoEls((prev) => {
        if (prev[idx] === el) return prev;
        const next = prev.slice();
        next[idx] = el;
        return next;
      });
    });
  }
  const [hiddenVideos, setHiddenVideos] = React.useState<string[]>([]);
  const [enlargedVideo, setEnlargedVideo] = React.useState<string | null>(null);
  useEscape(enlargedVideo !== null, () => setEnlargedVideo(null));
  const [videosReady, setVideosReady] = React.useState(false);
  const [objectAnnotations, setObjectAnnotations] = React.useState<
    ObjectAnnotation[]
  >([]);

  const loadObjectAnnotations = React.useCallback(async () => {
    if (annotationEpisodeId == null || !annotationRepoId) {
      setObjectAnnotations([]);
      return;
    }
    try {
      const result = await fetchObjectAnnotations(annotationEpisodeId, {
        repoId: annotationRepoId,
      });
      setObjectAnnotations(result.objects);
    } catch {
      // The API is optional; video playback and native VQA stay available when
      // no annotation backend is running.
      setObjectAnnotations([]);
    }
  }, [annotationEpisodeId, annotationRepoId]);

  useEffect(() => {
    void loadObjectAnnotations();
    const onAnnotationsUpdated = () => void loadObjectAnnotations();
    window.addEventListener("levi:sam3-updated", onAnnotationsUpdated);
    return () =>
      window.removeEventListener("levi:sam3-updated", onAnnotationsUpdated);
  }, [loadObjectAnnotations]);

  // Publish the annotated instants so the playback bar can mark and jump to
  // them: between those frames there is no object annotation to show.
  useEffect(() => {
    setObjectMarks(objectAnnotations.map((row) => row.timestamp));
  }, [objectAnnotations]);

  // While the live overlay runs on this episode it replaces the stored
  // objects on screen (two layers of masks and labels would be unreadable).
  const liveActive = React.useSyncExternalStore(
    subscribeLive,
    () => {
      const session = liveSession();
      return (
        !!session.sessionId && session.episodeIndex === annotationEpisodeId
      );
    },
    () => false,
  );

  const hiddenSet = React.useMemo(() => new Set(hiddenVideos), [hiddenVideos]);

  const firstVisibleIdx = videosInfo.findIndex(
    (video) => !hiddenSet.has(video.filename),
  );

  // Last externalSeekVersion we observed in the sync effect. When the
  // context's version moves past this, an external seek happened and we
  // need to drive every video to the new position.
  const lastSeekVersionRef = useRef(externalSeekVersion);

  // Mirror firstVisibleIdx into a ref so the videos-ready effect doesn't have
  // to depend on it. If it did, hiding the first camera would tear the whole
  // effect down and back up, re-attaching `canplaythrough` listeners that
  // never re-fire (the videos are already loaded), leaving readyCount stuck
  // at 0 until the 10s timeout — at which point markReady forces play even
  // if the user paused.
  const firstVisibleIdxRef = useRef(firstVisibleIdx);
  useEffect(() => {
    firstVisibleIdxRef.current = firstVisibleIdx;
  }, [firstVisibleIdx]);

  // Mirror onVideosReady into a ref for the same reason. Parents typically
  // pass an inline arrow (`onVideosReady={() => setVideosReady(true)}`) which
  // gets a new identity every render. Including it in the videos-ready
  // effect's deps caused that effect to tear down + setup on every parent
  // render. The setup branch then ran `queueMicrotask(handleLoadedData)` for
  // every already-loaded video (true after the first load), seeking each
  // back to segmentStart — videos got pinned on their first frame and never
  // advanced.
  const onVideosReadyRef = useRef(onVideosReady);
  useEffect(() => {
    onVideosReadyRef.current = onVideosReady;
  }, [onVideosReady]);

  // Tell the 3D replay which <video> is primary. The callback is read through
  // a ref so an inline function does not re-announce on every render.
  const onPrimaryVideoRef = useRef(onPrimaryVideo);
  useEffect(() => {
    onPrimaryVideoRef.current = onPrimaryVideo;
  }, [onPrimaryVideo]);
  const primaryInfo = firstVisibleIdx >= 0 ? videosInfo[firstVisibleIdx] : null;
  const primaryEl =
    firstVisibleIdx >= 0 ? (videoEls[firstVisibleIdx] ?? null) : null;
  // Same subtraction as the timeupdate handler below: only a segmented video.
  const primarySegmentStart = primaryInfo?.isSegmented
    ? (primaryInfo.segmentStart ?? 0)
    : 0;
  useEffect(() => {
    onPrimaryVideoRef.current?.(
      primaryEl ? { el: primaryEl, segmentStart: primarySegmentStart } : null,
    );
    return () => onPrimaryVideoRef.current?.(null);
  }, [primaryEl, primarySegmentStart]);

  // Initialize video refs array
  useEffect(() => {
    videoRefs.current = videoRefs.current.slice(0, videosInfo.length);
  }, [videosInfo.length]);

  // Handle videos ready — with a timeout fallback so the UI never hangs
  // if a video fails to reach canplaythrough (e.g. network stall).
  useEffect(() => {
    let readyCount = 0;
    let resolved = false;

    const markReady = () => {
      if (resolved) return;
      resolved = true;
      setVideosReady(true);
      onVideosReadyRef.current?.();
      setIsPlaying(true);
    };

    const checkReady = () => {
      readyCount++;
      if (readyCount >= videosInfo.length) markReady();
    };

    const timeout = setTimeout(markReady, VIDEO_READY_TIMEOUT_MS);

    // Coordinated loop reset — when the primary video hits its segment end
    // (or natural end), seek every camera to its own segmentStart in a
    // single synchronous burst. The previous design seeked the primary,
    // then bumped externalSeekVersion which scheduled the other seeks via
    // a React render — leaving an 80ms (throttled) gap where the primary
    // played fresh frames while the others still showed the segment-end
    // frame. Now the gap is microseconds.
    const loopAllVideos = () => {
      videoRefs.current.forEach((other, otherIdx) => {
        if (!other) return;
        const otherInfo = videosInfo[otherIdx];
        if (!otherInfo) return;
        other.currentTime = otherInfo.segmentStart ?? 0;
      });
      // Update the slider as a status report — don't bump externalSeekVersion
      // since we already drove every video to its target.
      seek(0, "video");
    };

    videoRefs.current.forEach((video, index) => {
      if (!video) return;
      const info = videosInfo[index];

      // One timeupdate handler per video covers both jobs:
      // (a) loop-reset on segmented videos at segment-end
      // (b) reporting the primary video's currentTime back to the context
      const handleTimeUpdate = () => {
        if (info.isSegmented) {
          const segmentEnd = info.segmentEnd ?? video.duration;
          const segmentStart = info.segmentStart ?? 0;
          if (
            video.currentTime >=
            segmentEnd - THRESHOLDS.VIDEO_SEGMENT_BOUNDARY
          ) {
            // Primary drives the coordinated loop. Non-primary cameras
            // that race ahead just snap to segmentStart and wait — the
            // primary's next loop will re-align everyone.
            if (!loopRef.current) {
              if (index === firstVisibleIdxRef.current) {
                videoRefs.current.forEach((other) => other?.pause());
                setIsPlaying(false);
              } else {
                video.pause();
              }
            } else if (index === firstVisibleIdxRef.current) {
              loopAllVideos();
            } else {
              video.currentTime = segmentStart;
            }
            return;
          }
        }
        if (index === firstVisibleIdxRef.current) {
          let globalTime = video.currentTime;
          if (info.isSegmented) {
            globalTime = video.currentTime - (info.segmentStart ?? 0);
          }
          seek(globalTime, "video");
          // Measure real inter-camera drift across visible streams.
          let maxDrift = 0;
          videoRefs.current.forEach((other, otherIdx) => {
            if (!other || otherIdx === index) return;
            const otherInfo = videosInfo[otherIdx];
            if (!otherInfo || other.readyState < 2) return;
            const otherGlobal = otherInfo.isSegmented
              ? other.currentTime - (otherInfo.segmentStart ?? 0)
              : other.currentTime;
            maxDrift = Math.max(maxDrift, Math.abs(otherGlobal - globalTime));
          });
          setCameraSyncDriftMs(Math.round(maxDrift * 1000));
        }
      };

      const handleLoadedMetadata = () => {
        video.playbackRate = playbackRateRef.current;
      };
      const handleSeeking = () => {
        if (index === firstVisibleIdxRef.current) setSeeking(true);
      };
      const handleSeeked = () => {
        if (index === firstVisibleIdxRef.current) setSeeking(false);
      };

      // For segmented videos, snap into the segment when play() is called
      // — covers the case where the user paused outside the segment range.
      const handlePlay = info.isSegmented
        ? () => {
            const segmentStart = info.segmentStart ?? 0;
            const segmentEnd = info.segmentEnd ?? video.duration;
            if (
              video.currentTime < segmentStart ||
              video.currentTime >= segmentEnd
            ) {
              video.currentTime = segmentStart;
            }
          }
        : null;

      const handleLoadedData = info.isSegmented
        ? () => {
            video.currentTime = info.segmentStart ?? 0;
            checkReady();
          }
        : null;

      const handleEnded = info.isSegmented
        ? null
        : () => {
            // Same coordinated loop strategy for non-segmented videos at
            // their natural end — primary drives, others wait for primary
            // to align them.
            if (!loopRef.current) {
              if (index === firstVisibleIdxRef.current) {
                videoRefs.current.forEach((other) => other?.pause());
                setIsPlaying(false);
              } else {
                video.pause();
              }
            } else if (index === firstVisibleIdxRef.current) {
              loopAllVideos();
            } else {
              video.currentTime = 0;
            }
          };

      video.playbackRate = playbackRateRef.current;
      video.addEventListener("timeupdate", handleTimeUpdate);
      video.addEventListener("loadedmetadata", handleLoadedMetadata);
      video.addEventListener("seeking", handleSeeking);
      video.addEventListener("seeked", handleSeeked);
      if (handlePlay) video.addEventListener("play", handlePlay);
      if (handleEnded) video.addEventListener("ended", handleEnded);

      // Already-loaded videos (cached or fast network) will never re-fire
      // canplaythrough / loadeddata after we attach the listener — so check
      // readyState synchronously and mark ready in a microtask. Without this,
      // checkReady wouldn't be called and only the 10s fallback timeout would
      // eventually unfreeze the UI.
      if (info.isSegmented && handleLoadedData) {
        if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
          queueMicrotask(handleLoadedData);
        } else {
          video.addEventListener("loadeddata", handleLoadedData);
        }
      } else if (!info.isSegmented) {
        if (video.readyState >= HTMLMediaElement.HAVE_ENOUGH_DATA) {
          queueMicrotask(checkReady);
        } else {
          video.addEventListener("canplaythrough", checkReady, { once: true });
        }
      }

      videoEventCleanup.set(video, () => {
        video.removeEventListener("timeupdate", handleTimeUpdate);
        video.removeEventListener("loadedmetadata", handleLoadedMetadata);
        video.removeEventListener("seeking", handleSeeking);
        video.removeEventListener("seeked", handleSeeked);
        if (handlePlay) video.removeEventListener("play", handlePlay);
        if (handleLoadedData)
          video.removeEventListener("loadeddata", handleLoadedData);
        if (handleEnded) video.removeEventListener("ended", handleEnded);
        video.removeEventListener("canplaythrough", checkReady);
      });
    });

    return () => {
      clearTimeout(timeout);
      videoRefs.current.forEach((video) => {
        if (!video) return;
        const cleanup = videoEventCleanup.get(video);
        if (cleanup) {
          cleanup();
          videoEventCleanup.delete(video);
        }
      });
    };
    // firstVisibleIdx intentionally omitted — we read it via ref so hiding
    // the first camera doesn't reset readiness (see the comment near
    // firstVisibleIdxRef above).
    // onVideosReady intentionally omitted — read via onVideosReadyRef so
    // an inline parent prop doesn't tear this effect down on every render.
  }, [videosInfo, setIsPlaying, seek, setCameraSyncDriftMs, setSeeking]);

  // Handle play/pause — skip hidden videos
  useEffect(() => {
    if (!videosReady) return;

    videoRefs.current.forEach((video, idx) => {
      if (!video || hiddenSet.has(videosInfo[idx].filename)) return;
      if (isPlaying) {
        video.play().catch((e) => {
          if (e.name !== "AbortError") {
            console.error("Error playing video");
          }
        });
      } else {
        video.pause();
      }
    });
  }, [isPlaying, videosReady, hiddenSet, videosInfo]);

  // Drive every video to currentTime on external seeks (slider drag, chart
  // click, loop reset). The version-based check replaces a 0.3s heuristic
  // that misfired when a network stall produced a >0.3s timeupdate jump
  // and incorrectly classified it as a user seek — causing every camera to
  // re-seek, which itself stalled them in a feedback spiral.
  useEffect(() => {
    videoRefs.current.forEach((video) => {
      if (video) video.playbackRate = playbackRate;
    });
  }, [playbackRate, videosReady, videosInfo]);

  useEffect(() => {
    if (!videosReady) return;
    const isExact = exactSeekVersion !== lastExactSeekRef.current;
    if (externalSeekVersion === lastSeekVersionRef.current && !isExact) return;
    lastSeekVersionRef.current = externalSeekVersion;
    lastExactSeekRef.current = exactSeekVersion;
    const tolerance = isExact ? 0.001 : THRESHOLDS.VIDEO_SYNC_TOLERANCE;

    videoRefs.current.forEach((video, index) => {
      if (!video) return;
      if (hiddenSet.has(videosInfo[index].filename)) return;

      const info = videosInfo[index];
      let targetTime = currentTime;
      if (info.isSegmented) {
        targetTime = (info.segmentStart ?? 0) + currentTime;
      }

      if (Math.abs(video.currentTime - targetTime) > tolerance) {
        video.currentTime = targetTime;
      }
    });
  }, [
    externalSeekVersion,
    exactSeekVersion,
    currentTime,
    videosInfo,
    videosReady,
    hiddenSet,
  ]);

  const { t } = useLocale();
  const visibleCount = videosInfo.filter(
    (v) => !hiddenVideos.includes(v.filename),
  ).length;

  return (
    <>
      {/* Hidden videos menu */}
      {hiddenVideos.length > 0 && (
        <div>
          <Menu
            label={`${t("Show hidden")} · ${hiddenVideos.length}`}
            icon={Eye}
            items={hiddenVideos.map((filename) => ({
              id: filename,
              label: filename,
              onSelect: () =>
                setHiddenVideos((prev) => prev.filter((v) => v !== filename)),
            }))}
          />
        </div>
      )}

      {/* Videos: black in both themes; the camera bar is drawn dark. */}
      <div className="vw-videos">
        {videosInfo.map((info, idx) => {
          if (hiddenVideos.includes(info.filename)) return null;

          const isEnlarged = enlargedVideo === info.filename;

          return (
            <div
              key={info.filename}
              className={`vw-video${isEnlarged ? " vw-video-enlarged" : ""}`}
              data-theme="dark"
            >
              <div className="vw-video-bar">
                <span>{info.filename}</span>
                <span className="vw-video-tools">
                  <IconButton
                    icon={isEnlarged ? Minimize2 : Maximize2}
                    label={t(isEnlarged ? "Minimize" : "Enlarge")}
                    shortcut={isEnlarged ? "Esc" : undefined}
                    size="sm"
                    tooltipPlacement="bottom"
                    onClick={() =>
                      setEnlargedVideo(isEnlarged ? null : info.filename)
                    }
                  />
                  <IconButton
                    icon={X}
                    label={t("Hide Video")}
                    size="sm"
                    tooltipPlacement="bottom"
                    onClick={() => {
                      setHiddenVideos((prev) => [...prev, info.filename]);
                      // If the user hid the camera that was enlarged, clear
                      // the enlarged state too — otherwise it stays pointed
                      // at the now-hidden filename and pops back to fullscreen
                      // the moment the user un-hides it.
                      if (enlargedVideo === info.filename) {
                        setEnlargedVideo(null);
                      }
                    }}
                    disabled={visibleCount === 1}
                  />
                </span>
              </div>
              <div className="relative w-full">
                <video
                  ref={videoRefCallbacksRef.current[idx]}
                  className={`w-full object-contain ${
                    isEnlarged ? "max-h-[90vh]" : ""
                  } ${info.isGrayscale ? "opacity-0" : ""}`}
                  muted
                  preload="auto"
                  crossOrigin="anonymous"
                >
                  <source src={proxyHfUrl(info.url)} type="video/mp4" />
                  <T>Your browser does not support the video tag.</T>
                </video>
                {/* Grayscale feeds: the hidden <video> above still decodes and
                drives timing; this canvas paints its frames recolored with
                the viridis colormap. */}
                <ColormappedVideo
                  videoEl={videoEls[idx] ?? null}
                  active={info.isGrayscale}
                  range={info.colormapRange}
                />
                {/* VQA bbox/keypoint overlay. Reads atoms + drawMode from
                AnnotationsContext; pointer-events fall through when
                not in draw mode so video controls remain usable. */}
                <VideoOverlayCanvas
                  videoEl={videoEls[idx] ?? null}
                  cameraKey={info.filename}
                  objectAnnotations={
                    liveActive ? NO_OBJECTS : objectAnnotations
                  }
                />
                {/* Live segmentation (fast segmentation panel): drawn on
                top, follows the video element's own clock. */}
                <LiveSegmentationCanvas
                  videoEl={videoEls[idx] ?? null}
                  cameraKey={info.filename}
                  episodeId={annotationEpisodeId}
                  segmentStart={info.isSegmented ? (info.segmentStart ?? 0) : 0}
                />
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
};

export default SimpleVideosPlayer;
