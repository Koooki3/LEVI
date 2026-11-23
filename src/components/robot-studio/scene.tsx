"use client";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import { Canvas, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import * as THREE from "three";
import { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import { bindTargetControls, type TargetCallbacks } from "./transform-session";
import { mediaColor } from "@/components/viewer/data-palette";
import { usePrefersReducedMotion } from "@/lib/design/motion";
import { FR3_INITIAL_JOINTS } from "@/lib/robot-studio/fr3-kinematics";
import {
  FR3_CANVAS_PROPS,
  FR3_GL_PARAMETERS,
  FR3_ORBIT_TARGET,
  Fr3Backdrop,
  Fr3CameraView,
  Fr3Robot,
  orbitControlsOf,
  type Fr3View,
} from "@/components/robot-3d/fr3-model";
import {
  createGuardedRenderer,
  useContextLossWatch,
} from "@/components/robot-3d/webgl-guard";
import type { PreviewPose, Waypoint } from "./preview-state";
import ToolModel, { tintMeasured } from "./tool-model";
import type { ToolDraft } from "./tool-draft";
import type { WorkspaceBox } from "./workspace-draft";
import {
  ORBIT_MAX_DISTANCE,
  ORBIT_MIN_DISTANCE,
  fitCamera,
  visibleMeshBounds,
} from "./fit-view";
const IGNORE_LOAD = () => {};

export type StudioMode = "view" | "translate" | "rotate";
type Props = {
  joints: number[];
  poseVisible: boolean;
  toolVisible: boolean;
  openingRatio: number;
  toolDraft: ToolDraft;
  measuredJoints: number[] | null;
  measuredOpeningRatio: number | null;
  workspaceBox: WorkspaceBox | null;
  target: PreviewPose;
  mode: StudioMode;
  space: "world" | "local";
  view: Fr3View;
  /** Bump to frame what is drawn ("Fit view"); `view` alone applies its preset. */
  fitRevision: number;
  cancelRevision: number;
  waypoints: Waypoint[];
  onTarget: (pose: PreviewPose) => void;
  onDragStart: () => void;
  onDragEnd: () => void;
  onLoad: (ok: boolean) => void;
};

// The loader, tint plumbing and joint posing live in the shared FR3 model
// (`robot-3d/fr3-model.tsx`); `measured` only chooses the tint.
function Robot({
  joints,
  onLoad,
  measured = false,
}: {
  joints: readonly number[];
  onLoad: Props["onLoad"];
  measured?: boolean;
}) {
  return (
    <Fr3Robot
      joints={joints}
      onLoad={onLoad}
      decorate={measured ? tintMeasured : undefined}
    />
  );
}

/**
 * "Fit view": each press frames what is drawn under `content` (the arm, the
 * gripper, the measured overlay, the workspace box and saved poses) from the
 * chosen preset's direction. With nothing drawn yet it applies the preset.
 */
function FitView({
  revision,
  view,
  content,
}: {
  revision: number;
  view: Fr3View;
  content: RefObject<THREE.Group | null>;
}) {
  const { camera, controls, invalidate } = useThree();
  const applied = useRef(revision);
  useEffect(() => {
    if (revision === applied.current) return;
    applied.current = revision;
    const root = content.current;
    const lens = camera as THREE.PerspectiveCamera;
    if (!root || !lens.isPerspectiveCamera) return;
    const fit = fitCamera(visibleMeshBounds(root), view, lens.fov, lens.aspect);
    camera.up.set(0, 0, 1);
    camera.position.set(...fit.position);
    const orbit = orbitControlsOf(controls);
    if (orbit) {
      orbit.target.set(...fit.target);
      orbit.update();
    }
    camera.lookAt(...fit.target);
    invalidate();
  }, [revision, view, camera, controls, invalidate, content]);
  return null;
}

function SceneContents(props: Props) {
  const { onLoad } = props;
  const content = useRef<THREE.Group>(null);
  // drei's OrbitControls keeps turning after a drag (damping) unless told not to.
  const reducedMotion = usePrefersReducedMotion();
  const [dragging, setDragging] = useState(false);
  const [armReady, setArmReady] = useState<boolean | null>(null);
  const [toolReady, setToolReady] = useState<boolean | null>(null);
  // The measured overlay is mounted at the first edit and kept from then on.
  const [overlayMounted, setOverlayMounted] = useState(false);
  if (props.measuredJoints !== null && !overlayMounted) setOverlayMounted(true);
  const armLoaded = useCallback((ok: boolean) => setArmReady(ok), []);
  const toolLoaded = useCallback((ok: boolean) => setToolReady(ok), []);
  useEffect(() => {
    if (armReady === false || toolReady === false) onLoad(false);
    else if (armReady && toolReady) onLoad(true);
  }, [armReady, toolReady, onLoad]);
  const targetObject = useMemo(() => new THREE.Group(), []);
  const { invalidate } = useThree();
  useEffect(() => {
    targetObject.position.set(...props.target.position);
    targetObject.quaternion.set(...props.target.quaternion);
    targetObject.updateMatrixWorld(true);
    invalidate();
  }, [targetObject, props.target, invalidate]);
  const { camera, gl, scene, controls: orbitControls } = useThree();
  const callbacks = useRef<TargetCallbacks>({
    onTarget: props.onTarget,
    onStart: props.onDragStart,
    onEnd: props.onDragEnd,
  });
  callbacks.current = {
    onTarget: props.onTarget,
    onStart: () => {
      if (orbitControls instanceof OrbitControlsImpl)
        orbitControls.enabled = false;
      setDragging(true);
      props.onDragStart();
    },
    onEnd: () => {
      if (orbitControls instanceof OrbitControlsImpl)
        orbitControls.enabled = true;
      setDragging(false);
      props.onDragEnd();
    },
  };
  useEffect(() => {
    if (props.mode === "view") return;
    return bindTargetControls({
      camera,
      element: gl.domElement,
      scene,
      target: targetObject,
      mode: props.mode,
      space: props.space,
      callbacks: () => callbacks.current,
      invalidate,
    });
  }, [
    camera,
    gl,
    scene,
    targetObject,
    props.mode,
    props.space,
    props.cancelRevision,
    invalidate,
  ]);
  return (
    <>
      <Fr3Backdrop />
      {/* What "Fit view" frames; the target handle and the floor stay out. */}
      <group ref={content}>
        <group visible={props.poseVisible}>
          <Robot joints={props.joints} onLoad={armLoaded} />
          <group visible={props.toolVisible}>
            <ToolModel
              joints={props.joints}
              openingRatio={props.openingRatio}
              draft={props.toolDraft}
              onLoad={toolLoaded}
            />
          </group>
        </group>
        {/* The measured overlay (edit mode), once mounted, is only shown or
            hidden: mounted on demand, every follow-to-edit switch and every
            flicker of the gripper feedback fetched and parsed the arm and the
            gripper again. While hidden it holds the illustrative pose. */}
        {overlayMounted && (
          <group visible={props.measuredJoints !== null}>
            <Robot
              joints={props.measuredJoints ?? FR3_INITIAL_JOINTS}
              onLoad={IGNORE_LOAD}
              measured
            />
            <group visible={props.measuredOpeningRatio !== null}>
              <ToolModel
                joints={props.measuredJoints ?? FR3_INITIAL_JOINTS}
                openingRatio={props.measuredOpeningRatio ?? 1}
                draft={props.toolDraft}
                onLoad={IGNORE_LOAD}
                measured
              />
            </group>
          </group>
        )}
        {props.workspaceBox && (
          <mesh
            position={
              props.workspaceBox.min.map(
                (v, i) => (v + props.workspaceBox!.max[i]) / 2,
              ) as [number, number, number]
            }
          >
            <boxGeometry
              args={
                props.workspaceBox.max.map(
                  (v, i) => v - props.workspaceBox!.min[i],
                ) as [number, number, number]
              }
            />
            <meshBasicMaterial
              color={mediaColor(3)}
              wireframe
              transparent
              opacity={0.5}
              depthWrite={false}
            />
          </mesh>
        )}
        {props.waypoints.map((point, index) => (
          <mesh key={index} position={point.pose.position}>
            <sphereGeometry args={[0.008, 12, 8]} />
            <meshBasicMaterial color={mediaColor(2)} />
          </mesh>
        ))}
      </group>
      <primitive object={targetObject} visible={props.poseVisible}>
        <axesHelper args={[0.11]} />
        <mesh>
          <sphereGeometry args={[0.009, 16, 10]} />
          <meshBasicMaterial color={mediaColor(3)} />
        </mesh>
      </primitive>
      <OrbitControls
        makeDefault
        enabled={!dragging}
        enableDamping={!reducedMotion}
        minDistance={ORBIT_MIN_DISTANCE}
        maxDistance={ORBIT_MAX_DISTANCE}
        target={FR3_ORBIT_TARGET}
      />
      <Fr3CameraView view={props.view} revision={0} />
      <FitView
        revision={props.fitRevision}
        view={props.view}
        content={content}
      />
    </>
  );
}

export default function RobotStudioScene(props: Props) {
  // No WebGL, or a context lost later, reaches the page as onLoad(false), so
  // its error state with "Reload model" comes up (see webgl-guard.ts). Such a
  // failure is final for this mount: a model that finishes loading afterwards
  // must not report the dead scene ready again. Reload mounts a new scene.
  const onLoadRef = useRef(props.onLoad);
  onLoadRef.current = props.onLoad;
  const failed = useRef(false);
  const report = useCallback((ok: boolean) => {
    if (failed.current) return;
    if (!ok) failed.current = true;
    onLoadRef.current(ok);
  }, []);
  const gl = useMemo(
    () =>
      createGuardedRenderer(FR3_GL_PARAMETERS, (error) => {
        console.warn("Robot studio: could not create a WebGL context.", error);
        report(false);
      }),
    [report],
  );
  const canvas = useContextLossWatch(() => {
    console.warn("Robot studio: the WebGL context was lost.");
    report(false);
  });
  return (
    <Canvas {...FR3_CANVAS_PROPS} gl={gl} ref={canvas}>
      <SceneContents {...props} onLoad={report} />
    </Canvas>
  );
}
