"use client";
// The dataset viewer's 3D replay: an FR3 arm (joints mode), or only the
// end-effector path and coordinate axes (pose mode), following the episode's
// video. Loaded lazily (`ssr: false`) by the Episodes panel.
//
// It only receives data. Time comes in through `subscribe` (the TimeProvider)
// and the primary video (`startReplayClock`); each update samples the packed
// rows, poses the model(s) through their handles and calls `invalidate()`
// (the Canvas draws on demand). Nothing on that path goes through React state,
// so 30 updates a second do not re-render anything.
import { useCallback, useEffect, useMemo, useRef } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { usePrefersReducedMotion } from "@/lib/design/motion";
import type { ReplayData } from "@/lib/replay/frames";
import type { SimObjectsTrack } from "@/lib/replay/sim-objects";
import {
  startReplayClock,
  type ReplayClockOptions,
  type ReplayVideoSource,
} from "@/lib/replay/playback-clock";
import { createReplaySampler } from "@/lib/replay/sampler";
import {
  FR3_CANVAS_PROPS,
  FR3_GL_PARAMETERS,
  FR3_ORBIT_TARGET,
  Fr3Backdrop,
  Fr3CameraView,
  Fr3Robot,
  type Fr3RobotHandle,
  type Fr3View,
} from "./fr3-model";
import { createReplayRig, tintReconstructed } from "./replay-rig";
import { SafetyEnvelope } from "./safety-envelope";
import { SimObjects, type SimObjectsHandle } from "./sim-objects";
import { createGuardedRenderer, useContextLossWatch } from "./webgl-guard";

export interface ReplayScenePropsBase {
  data: ReplayData;
  /** Draw the action as a translucent second arm (joints) or axes (pose). */
  showAction: boolean;
  /** Draw the last <= 300 end-effector positions. */
  trail: boolean;
  /** Draw the safety limits (when the data has them and they can be placed). */
  safety?: boolean;
  /** A simulated episode's objects (`sim-objects.ts`), drawn as boxes; null: none. */
  simObjects?: SimObjectsTrack | null;
  /** Draw them (when there are any). */
  objects?: boolean;
  view: Fr3View;
  /** Bump to re-apply `view` (the view buttons do, so a second click resets the camera). */
  viewRevision: number;
  /** `useTime().subscribe`. */
  subscribe: ReplayClockOptions["subscribe"];
  /** The primary video; keep the object stable between renders. */
  video: ReplayVideoSource | null;
  /** Episode time to show until the clock reports one. */
  initialTime: number;
  /** false: the model or WebGL failed (the panel shows its retry state). */
  onLoad: (ok: boolean) => void;
}

function ReplayContents({
  data,
  showAction,
  trail,
  safety = true,
  simObjects = null,
  objects = true,
  view,
  viewRevision,
  subscribe,
  video,
  initialTime,
  onLoad,
}: ReplayScenePropsBase) {
  const { invalidate } = useThree();
  // drei's OrbitControls keeps turning after a drag (damping) unless told not to.
  const reducedMotion = usePrefersReducedMotion();
  const sampler = useMemo(() => createReplaySampler(data), [data]);
  // An arm is drawn from measured joints, or reconstructed from the pose.
  const drawsArm = data.mode === "joints" || data.reconstructed !== null;
  const rig = useMemo(() => createReplayRig(data, sampler), [data, sampler]);
  useEffect(() => () => rig.dispose(), [rig]);

  const solid = useRef<Fr3RobotHandle>(null);
  const ghost = useRef<Fr3RobotHandle>(null);
  const boxes = useRef<SimObjectsHandle>(null);
  const flags = useRef({ showAction, trail });
  flags.current = { showAction, trail };
  const lastTime = useRef(initialTime);
  const onLoadRef = useRef(onLoad);
  onLoadRef.current = onLoad;

  const apply = useCallback(
    (t: number) => {
      lastTime.current = t;
      const frame = sampler.at(t);
      if (drawsArm) solid.current?.setJoints(frame.joints);
      if (flags.current.showAction && data.actionMode === "joints") {
        ghost.current?.setJoints(frame.actionJoints);
      }
      rig.update(frame, flags.current);
      boxes.current?.update(t);
      invalidate();
    },
    [data, sampler, rig, invalidate, drawsArm],
  );

  // Show the current time now, and again whenever a toggle changes what is drawn.
  // The objects load after the scene: pose them as soon as they are there.
  useEffect(
    () => apply(lastTime.current),
    [apply, showAction, trail, safety, objects, simObjects],
  );
  useEffect(
    () => startReplayClock({ subscribe, video, onTime: apply }),
    [subscribe, video, apply],
  );

  // A model that finishes loading late is posed at the time then, not at the
  // time it was asked for. The callbacks are stable (through a ref): a new
  // `onLoad` would make the model load again.
  const applyRef = useRef(apply);
  applyRef.current = apply;
  const solidLoaded = useCallback((ok: boolean) => {
    if (ok) applyRef.current(lastTime.current);
    onLoadRef.current(ok);
  }, []);
  const ghostLoaded = useCallback((ok: boolean) => {
    if (ok) applyRef.current(lastTime.current);
  }, []);
  // Pose mode without a reconstructed arm has no model to wait for.
  useEffect(() => {
    if (!drawsArm) onLoadRef.current(true);
  }, [drawsArm]);

  return (
    <>
      <Fr3Backdrop />
      {drawsArm && (
        <Fr3Robot
          ref={solid}
          joints={sampler.frame.joints}
          onLoad={solidLoaded}
          decorate={data.reconstructed ? tintReconstructed : undefined}
        />
      )}
      {data.mode === "joints" && data.actionMode === "joints" && showAction && (
        <Fr3Robot
          ref={ghost}
          ghost
          joints={sampler.frame.actionJoints}
          onLoad={ghostLoaded}
        />
      )}
      <primitive object={rig.group} />
      {data.safety && data.safetyDrawn && (
        <SafetyEnvelope limits={data.safety} visible={safety} />
      )}
      {simObjects && (
        <SimObjects ref={boxes} track={simObjects} visible={objects} />
      )}
      <OrbitControls
        makeDefault
        enableDamping={!reducedMotion}
        minDistance={0.35}
        maxDistance={4}
        target={FR3_ORBIT_TARGET}
      />
      <Fr3CameraView view={view} revision={viewRevision} />
    </>
  );
}

export default function ReplayScene(props: ReplayScenePropsBase) {
  // No WebGL: the renderer cannot be made, which <Canvas> does not report by
  // itself (see webgl-guard.ts). One guard per mount; Retry mounts a new scene.
  const onLoadRef = useRef(props.onLoad);
  onLoadRef.current = props.onLoad;
  const gl = useMemo(
    () =>
      createGuardedRenderer(FR3_GL_PARAMETERS, (error) => {
        console.warn("3D replay: could not create a WebGL context.", error);
        onLoadRef.current(false);
      }),
    [],
  );
  // A context lost later (GPU reset, eviction) is reported the same way: the
  // panel shows its retry state, and Retry mounts a new scene.
  const canvas = useContextLossWatch(() => {
    console.warn("3D replay: the WebGL context was lost.");
    onLoadRef.current(false);
  });
  return (
    <Canvas {...FR3_CANVAS_PROPS} gl={gl} ref={canvas}>
      <ReplayContents {...props} />
    </Canvas>
  );
}
