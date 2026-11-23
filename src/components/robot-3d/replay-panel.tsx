"use client";
// The 3D replay panel of the Episodes tab: beside the video(s) on a wide
// screen, below them on a narrow one. Joints mode draws the FR3; pose mode
// (no joint columns) draws only the end-effector path and axes, and says the
// pose frame is not verified. The scene itself (three.js, React Three Fiber)
// is loaded on demand and only when the panel is open.
import {
  Component,
  useCallback,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import dynamic from "next/dynamic";
import { ChevronDown, ChevronUp, RotateCw } from "lucide-react";
import {
  Badge,
  Button,
  EmptyState,
  SegmentedControl,
  Switch,
} from "@/components/ds";
import { fill } from "@/components/viewer/analysis-ui";
import { SeriesSwatch } from "@/components/viewer/series-swatch";
import { useLocale } from "@/components/levi-locale";
import { useTime } from "@/context/time-context";
import { indexAt } from "@/lib/replay/clock";
import type {
  Fr3GripperKind,
  Fr3ReplayDetection,
} from "@/lib/replay/fr3-columns";
import {
  GRIPPER_CLOSED_SERIES,
  GRIPPER_OPEN_SERIES,
  buildReplayData,
  type ReplayData,
} from "@/lib/replay/frames";
import type { ReplayVideoSource } from "@/lib/replay/playback-clock";
import {
  composePose,
  normalizedQuaternion,
  rpyFromQuaternion,
} from "@/lib/replay/pose";
import { ENVELOPE_SERIES } from "@/lib/replay/safety";
import {
  simObjectBoxAt,
  simObjectSeries,
  type SimObjectRole,
  type SimObjectsTrack,
  type SimulationInfo,
} from "@/lib/replay/sim-objects";
import {
  FR3_JOINT_LIMITS,
  forwardPose,
} from "@/lib/robot-studio/fr3-kinematics";
import { ROBOTIQ_STROKE_M } from "@/lib/robot-studio/robotiq-2f85";
import type { Fr3View } from "./fr3-model";
import { SafetyReadout } from "./safety-readout";
import { useReplayDeclarations } from "./use-replay-declarations";
import { useSimObjects } from "./use-sim-objects";
import {
  readBrowserStorage,
  writeBrowserStorage,
} from "@/utils/browserStorage";
import "./replay-panel.css";

// While the chunk loads the viewport shows the "Loading" line of the panel.
const ReplayScene = dynamic(() => import("./replay-scene"), {
  ssr: false,
  loading: () => null,
});

const OPEN_KEY = "replay3dOpen";
const PREFS_KEY = "replay3dPrefs";
const VIEWS: readonly Fr3View[] = ["perspective", "front", "top"];

interface Prefs {
  action: boolean;
  trail: boolean;
  /** The safety limits, shown by default when an episode has them. */
  safety: boolean;
  /** A simulated episode's objects, shown by default when it has them. */
  objects: boolean;
  view: Fr3View;
}
const DEFAULT_PREFS: Prefs = {
  action: false,
  trail: false,
  safety: true,
  objects: true,
  view: "perspective",
};

/** The toggles and the view, kept for the session so browsing episodes does not reset them. */
function readPrefs(): Prefs {
  try {
    const parsed = JSON.parse(
      readBrowserStorage("session", PREFS_KEY) ?? "null",
    );
    if (!parsed || typeof parsed !== "object") return DEFAULT_PREFS;
    return {
      action: parsed.action === true,
      trail: parsed.trail === true,
      safety: parsed.safety !== false,
      objects: parsed.objects !== false,
      view: VIEWS.includes(parsed.view) ? parsed.view : DEFAULT_PREFS.view,
    };
  } catch {
    return DEFAULT_PREFS;
  }
}

/** WebGL or a render error in the scene shows the retry state instead of an empty page. */
class SceneBoundary extends Component<
  { children: ReactNode; onFailure: () => void },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    this.props.onFailure();
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

/**
 * The panel's own controls handle Space and the arrow keys (a switch toggles,
 * the view buttons move); the page's shortcuts (play/pause, previous and next
 * episode) must not fire as well.
 */
function keepKeysLocal(event: KeyboardEvent) {
  if (event.key === " " || event.key === "ArrowUp" || event.key === "ArrowDown")
    event.stopPropagation();
}

/**
 * What the gripper column is called. Only a measured width and LEVI's own
 * command (open = 1) say more than "a number"; any other column (a DROID view's
 * measured `gripper`, whose direction is the opposite) is shown as the bare
 * value, with no claim about what it means or which way is open.
 */
const GRIPPER_TEXT: Record<Fr3GripperKind, { bar: string; value: string }> = {
  width: {
    bar: "viewer.replay3d.gripperWidthBar",
    value: "viewer.replay3d.gripperWidth",
  },
  command: {
    bar: "viewer.replay3d.gripperBar",
    value: "viewer.replay3d.gripper",
  },
  unknown: {
    bar: "viewer.replay3d.gripperUnknownBar",
    value: "viewer.replay3d.gripperUnknown",
  },
};

/** The words for an object's role (`sim-objects.ts`). */
const ROLE_TEXT: Record<SimObjectRole, string> = {
  task: "viewer.replay3d.objects.role.task",
  distractor: "viewer.replay3d.objects.role.distractor",
  object: "viewer.replay3d.objects.role.object",
};

type SceneStatus = "loading" | "ready" | "failed";
const DEG = 180 / Math.PI;

const fixed = (
  values: ArrayLike<number>,
  from: number,
  count: number,
  digits: number,
) =>
  Array.from({ length: count }, (_, i) => {
    const v = values[from + i];
    return Number.isFinite(v) ? v.toFixed(digits) : "–";
  }).join(", ");

export interface ReplayPanelProps {
  detection: Fr3ReplayDetection;
  /** The episode's `flatChartData`. */
  rows: readonly Record<string, number>[];
  /** The primary video, from `SimpleVideosPlayer`'s `onPrimaryVideo`; keep it stable. */
  video: ReplayVideoSource | null;
  /**
   * The dataset, for what it declares about its poses
   * (`meta/levi_replay.json`); without it nothing is declared.
   */
  repoId?: string | null;
  version?: string | null;
  /** The episode index, for its own declarations. */
  episodeIndex?: number | null;
}

/** The end effector of a joints row in the declared frame (FK, then the frame); null when it cannot be computed. */
function declaredEndEffector(data: ReplayData, at: number): number[] | null {
  return declaredEndEffectorPose(data, at)?.position ?? null;
}

/** Position and orientation of that point. */
function declaredEndEffectorPose(
  data: ReplayData,
  at: number,
): { position: number[]; quaternion: number[] } | null {
  if (!data.eeFrame || data.mode !== "joints") return null;
  const joints = Array.from({ length: 7 }, (_, c) =>
    Math.min(
      FR3_JOINT_LIMITS[c].upper,
      Math.max(FR3_JOINT_LIMITS[c].lower, data.state.values[at + c]),
    ),
  );
  if (!joints.every(Number.isFinite)) return null;
  const flange = forwardPose(joints);
  const position = [0, 0, 0];
  const quaternion = [0, 0, 0, 1];
  composePose(
    flange.position,
    flange.quaternion,
    data.eeFrame,
    position,
    quaternion,
  );
  return { position, quaternion };
}

/**
 * The point the safety limits apply to, at a row: the recorded pose (pose
 * mode), or the declared frame computed from the joints.
 */
function safetyPoint(
  data: ReplayData,
  at: number,
): { position: number[] | null; rpy: number[] | null } {
  const v = data.state.values;
  if (data.mode === "pose") {
    return {
      position: [v[at], v[at + 1], v[at + 2]],
      rpy:
        data.rotation === "quaternion"
          ? rpyFromQuaternion(
              normalizedQuaternion(v[at + 3], v[at + 4], v[at + 5], v[at + 6]),
            )
          : [v[at + 3], v[at + 4], v[at + 5]],
    };
  }
  const pose = declaredEndEffectorPose(data, at);
  return pose
    ? { position: pose.position, rpy: rpyFromQuaternion(pose.quaternion) }
    : { position: null, rpy: null };
}

export default function ReplayPanel({
  detection,
  rows,
  video,
  repoId = null,
  version = null,
  episodeIndex = null,
}: ReplayPanelProps) {
  const { t } = useLocale();
  const { currentTime, subscribe } = useTime();
  // undefined while the dataset's declarations load: nothing is drawn or
  // said about the frame until they are known.
  const declarations = useReplayDeclarations(repoId, version, episodeIndex);
  // A simulated episode's objects: undefined while they load, null for none.
  const simObjects = useSimObjects(
    repoId,
    version,
    episodeIndex,
    declarations?.simObjects,
  );
  const drawnObjects =
    simObjects?.objects.filter((object) => object.extents).length ?? 0;
  const data = useMemo(
    () =>
      declarations ? buildReplayData(detection, rows, declarations) : null,
    [detection, rows, declarations],
  );
  // Open by default in both modes (the 3D view is meant to sit beside the
  // video); a choice the user made is kept for the session.
  const [open, setOpen] = useState(
    () => readBrowserStorage("session", OPEN_KEY) !== "0",
  );
  // The time the scene starts at when the panel is opened.
  const timeNow = useRef(currentTime);
  timeNow.current = currentTime;
  const [openedAt, setOpenedAt] = useState(currentTime);
  const toggle = useCallback(() => {
    const next = !open;
    writeBrowserStorage("session", OPEN_KEY, next ? "1" : "0");
    setOpen(next);
    setOpenedAt(timeNow.current);
    setStatus("loading");
  }, [open]);

  const [prefs, setPrefs] = useState(readPrefs);
  const [viewRevision, setViewRevision] = useState(0);
  const changePrefs = useCallback(
    (change: Partial<Prefs>) => {
      const next = { ...prefs, ...change };
      writeBrowserStorage("session", PREFS_KEY, JSON.stringify(next));
      setPrefs(next);
    },
    [prefs],
  );
  const [status, setStatus] = useState<SceneStatus>("loading");
  const onLoad = useCallback(
    (ok: boolean) => setStatus(ok ? "ready" : "failed"),
    [],
  );
  const onFailure = useCallback(() => setStatus("failed"), []);
  // While failed the scene is not rendered, so loading again mounts it afresh.
  const retry = useCallback(() => setStatus("loading"), []);
  const titleId = useId();
  const bodyId = useId();
  const readoutId = useId();

  if (!declarations) {
    return (
      <section className="vw-card vw-r3d" aria-labelledby={titleId}>
        <h2 id={titleId} className="vw-label">
          {t("viewer.replay3d.title")}
        </h2>
        <p className="vw-r3d-note" role="status">
          {t("viewer.replay3d.loading")}
        </p>
      </section>
    );
  }
  if (!data) {
    return (
      <section className="vw-card vw-r3d" aria-labelledby={titleId}>
        <h2 id={titleId} className="vw-label">
          {t("viewer.replay3d.title")}
        </h2>
        <p className="vw-r3d-note">{t("viewer.replay3d.empty")}</p>
      </section>
    );
  }

  const joints = data.mode === "joints";
  const row = indexAt(currentTime, data.state.t);
  const width = data.state.width;
  const at = row * width;
  const gripperRow = data.gripper ? indexAt(currentTime, data.gripper.t) : -1;
  const gripper =
    data.gripper && gripperRow >= 0 ? data.gripper.values[gripperRow] : null;
  // The bar is 0..1: the command as it is, a measured width against the
  // Robotiq 2F-85's full stroke (the only gripper the studio models).
  const measuredGripper = data.gripperKind === "width";
  const gripperText = GRIPPER_TEXT[data.gripperKind ?? "unknown"];
  const clampedGripper =
    gripper !== null && Number.isFinite(gripper)
      ? Math.min(
          1,
          Math.max(0, measuredGripper ? gripper / ROBOTIQ_STROKE_M : gripper),
        )
      : null;

  return (
    <section className="vw-card vw-r3d" aria-labelledby={titleId}>
      <div className="vw-r3d-head">
        <h2 id={titleId} className="vw-label">
          {t("viewer.replay3d.title")}
        </h2>
        <Badge tone="neutral" icon={null}>
          {t(
            joints
              ? "viewer.replay3d.mode.joints"
              : "viewer.replay3d.mode.pose",
          )}
        </Badge>
        {data.reconstructed && (
          <Badge tone="warning" icon={null}>
            {t("viewer.replay3d.mode.reconstructed")}
          </Badge>
        )}
        {declarations.simulation && (
          <Badge tone="info">{t("viewer.replay3d.simulation.badge")}</Badge>
        )}
        <span className="vw-r3d-spacer" />
        <Button
          size="sm"
          variant="ghost"
          icon={open ? ChevronUp : ChevronDown}
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={toggle}
        >
          {t(open ? "viewer.replay3d.hide" : "viewer.replay3d.show")}
        </Button>
      </div>
      {declarations.simulation && (
        <SimulationLine info={declarations.simulation} />
      )}
      {open && (
        <div id={bodyId} className="vw-r3d-body">
          <div
            className="vw-r3d-viewport"
            data-theme="dark"
            role="group"
            aria-label={t(
              joints
                ? "viewer.replay3d.viewportJoints"
                : data.reconstructed
                  ? "viewer.replay3d.viewportReconstructed"
                  : "viewer.replay3d.viewportPose",
            )}
            aria-describedby={readoutId}
          >
            {status === "failed" ? (
              <div role="alert">
                <EmptyState
                  title={t("viewer.replay3d.errorTitle")}
                  description={t("viewer.replay3d.errorBody")}
                  action={
                    <Button variant="primary" icon={RotateCw} onClick={retry}>
                      {t("viewer.replay3d.retry")}
                    </Button>
                  }
                />
              </div>
            ) : (
              <SceneBoundary onFailure={onFailure}>
                <ReplayScene
                  data={data}
                  showAction={prefs.action && data.actionMode !== "none"}
                  trail={prefs.trail}
                  safety={prefs.safety}
                  simObjects={drawnObjects > 0 ? simObjects : null}
                  objects={prefs.objects}
                  view={prefs.view}
                  viewRevision={viewRevision}
                  subscribe={subscribe}
                  video={video}
                  initialTime={openedAt}
                  onLoad={onLoad}
                />
              </SceneBoundary>
            )}
            {status === "loading" && (joints || data.reconstructed) && (
              <p className="vw-r3d-status vw-r3d-status--over" role="status">
                {t("viewer.replay3d.loading")}
              </p>
            )}
          </div>
          <div className="vw-r3d-controls" onKeyDown={keepKeysLocal}>
            <SegmentedControl
              size="sm"
              label={t("viewer.replay3d.viewLabel")}
              value={prefs.view}
              onChange={(value) => {
                changePrefs({ view: value as Fr3View });
                setViewRevision((revision) => revision + 1);
              }}
              options={[
                {
                  value: "perspective",
                  label: t("viewer.replay3d.viewPerspective"),
                },
                { value: "front", label: t("viewer.replay3d.viewFront") },
                { value: "top", label: t("viewer.replay3d.viewTop") },
              ]}
            />
            {data.actionMode !== "none" && (
              <Switch
                label={t(
                  data.actionCheck.kind === "next-state"
                    ? "viewer.replay3d.showActionNext"
                    : "viewer.replay3d.showAction",
                )}
                checked={prefs.action}
                onChange={(event) =>
                  changePrefs({ action: event.target.checked })
                }
              />
            )}
            <Switch
              label={t("viewer.replay3d.trail")}
              checked={prefs.trail}
              onChange={(event) => changePrefs({ trail: event.target.checked })}
            />
            {data.safetyDrawn && (
              <Switch
                label={t("viewer.replay3d.safetySwitch")}
                checked={prefs.safety}
                onChange={(event) =>
                  changePrefs({ safety: event.target.checked })
                }
              />
            )}
            {drawnObjects > 0 && (
              <Switch
                label={t("viewer.replay3d.objects.switch")}
                checked={prefs.objects}
                onChange={(event) =>
                  changePrefs({ objects: event.target.checked })
                }
              />
            )}
          </div>
          <ReplayLegend
            data={data}
            showAction={prefs.action && data.actionMode !== "none"}
            trail={prefs.trail}
            safety={prefs.safety && data.safetyDrawn}
            simObjects={
              prefs.objects && drawnObjects > 0 ? (simObjects ?? null) : null
            }
          />
          <div id={readoutId} className="vw-r3d-readout">
            <p>
              {fill(t("viewer.replay3d.frame"), {
                row: row + 1,
                rows: data.rows,
                time: currentTime.toFixed(2),
              })}
            </p>
            {joints ? (
              <>
                <p>
                  {fill(t("viewer.replay3d.readoutJoints"), {
                    values: Array.from({ length: 7 }, (_, c) => {
                      const v = data.stateRaw[at + c] * DEG;
                      return Number.isFinite(v) ? v.toFixed(1) : "–";
                    }).join(", "),
                  })}
                </p>
                {data.eeFrame && (
                  <p>
                    {fill(t("viewer.replay3d.readoutFrame"), {
                      frame: data.eeFrame.name,
                      values: fixed(
                        declaredEndEffector(data, at) ?? [NaN, NaN, NaN],
                        0,
                        3,
                        3,
                      ),
                    })}
                  </p>
                )}
              </>
            ) : (
              <>
                <p>
                  {fill(t("viewer.replay3d.readoutPosition"), {
                    values: fixed(data.state.values, at, 3, 3),
                  })}
                </p>
                <p>
                  {data.rotation === "quaternion"
                    ? fill(t("viewer.replay3d.readoutQuaternion"), {
                        values: fixed(data.state.values, at + 3, 4, 3),
                      })
                    : fill(t("viewer.replay3d.readoutEuler"), {
                        values: fixed(data.state.values, at + 3, 3, 2),
                      })}
                </p>
              </>
            )}
          </div>
          {data.safety && data.safetyDrawn && (
            <SafetyReadout limits={data.safety} {...safetyPoint(data, at)} />
          )}
          {simObjects && drawnObjects > 0 && prefs.objects && (
            <ObjectsReadout track={simObjects} time={currentTime} />
          )}
          {data.gripper && (
            <div className="vw-r3d-gripper">
              <div
                className="vw-r3d-gripper-bar"
                // A meter needs a value (aria-valuenow is required): with
                // none, the bar is empty decoration and the text beside it
                // says "–".
                {...(clampedGripper === null
                  ? { "aria-hidden": true }
                  : {
                      role: "meter",
                      "aria-label": t(gripperText.bar),
                      "aria-valuemin": 0,
                      "aria-valuemax": 1,
                      "aria-valuenow": clampedGripper,
                    })}
                style={
                  { "--vw-r3d-grip": clampedGripper ?? 0 } as CSSProperties
                }
              />
              <p>
                {fill(t(gripperText.value), {
                  value:
                    gripper !== null && Number.isFinite(gripper)
                      ? gripper.toFixed(measuredGripper ? 3 : 2)
                      : "–",
                })}
              </p>
            </div>
          )}
          <ReplayNotes data={data} />
          <ObjectNotes
            declared={declarations.simObjects.length}
            track={simObjects}
            error={declarations.simObjectsError}
          />
        </div>
      )}
    </section>
  );
}

function ReplayLegend({
  data,
  showAction,
  trail,
  safety,
  simObjects,
}: {
  data: ReplayData;
  showAction: boolean;
  trail: boolean;
  safety: boolean;
  /** The drawn objects (switch on), for one line each. */
  simObjects: SimObjectsTrack | null;
}) {
  const { t } = useLocale();
  const joints = data.mode === "joints";
  return (
    <ul className="vw-r3d-legend" aria-label={t("viewer.replay3d.legendLabel")}>
      <li>
        <SeriesSwatch index={0} />
        {t(
          joints
            ? "viewer.replay3d.legendState"
            : "viewer.replay3d.legendStatePose",
        )}
      </li>
      {showAction && (
        <>
          <li>
            <SeriesSwatch index={1} />
            {t(
              data.actionCheck.kind === "next-state"
                ? data.actionMode === "joints"
                  ? "viewer.replay3d.legendActionNext"
                  : "viewer.replay3d.legendActionNextPose"
                : data.actionMode === "joints"
                  ? "viewer.replay3d.legendAction"
                  : "viewer.replay3d.legendActionPose",
            )}
          </li>
          {data.actionCheck.kind === "unchecked" && (
            <li>{t("viewer.replay3d.legendNextState")}</li>
          )}
        </>
      )}
      {data.gripperLevels && (trail || data.mode === "pose") && (
        <>
          <li>
            <SeriesSwatch index={GRIPPER_OPEN_SERIES} />
            {t("viewer.replay3d.legendGripperOpen")}
          </li>
          <li>
            <SeriesSwatch index={GRIPPER_CLOSED_SERIES} />
            {t(
              data.gripperKind === "width"
                ? "viewer.replay3d.legendGripperClosed"
                : "viewer.replay3d.legendGripperClosedCommand",
            )}
          </li>
        </>
      )}
      {data.reconstructed && (
        <li>{t("viewer.replay3d.legendReconstructed")}</li>
      )}
      {joints && data.eeFrame && (
        <li>
          <SeriesSwatch index={0} />
          {fill(t("viewer.replay3d.legendFrame"), {
            frame: data.eeFrame.name,
          })}
        </li>
      )}
      {trail && <li>{t("viewer.replay3d.legendTrail")}</li>}
      {safety && (
        <li>
          <SeriesSwatch index={ENVELOPE_SERIES} />
          {t("viewer.replay3d.legendSafety")}
        </li>
      )}
      {simObjects && <li>{t("viewer.replay3d.objects.legend")}</li>}
      {simObjects?.objects.map((object, index) =>
        object.extents ? (
          <li key={object.name}>
            <SeriesSwatch index={simObjectSeries(index)} />
            {fill(
              t(
                object.extentsAssumed
                  ? "viewer.replay3d.objects.itemAssumed"
                  : "viewer.replay3d.objects.item",
              ),
              {
                label: object.label,
                name: object.name,
                role: t(ROLE_TEXT[object.role]),
                size: object.extents
                  .map((v) => (v * 100).toFixed(1))
                  .join(" × "),
              },
            )}
          </li>
        ) : null,
      )}
    </ul>
  );
}

/** That the episode is simulated, and what the simulation says about it. */
function SimulationLine({ info }: { info: SimulationInfo }) {
  const { t } = useLocale();
  const parts = [t("viewer.replay3d.simulation.summary")];
  if (info.outcome)
    parts.push(
      fill(t("viewer.replay3d.simulation.outcome"), { outcome: info.outcome }),
    );
  if (info.maxProgress !== null)
    parts.push(
      fill(t("viewer.replay3d.simulation.progress"), {
        progress: Math.round(info.maxProgress * 100),
      }),
    );
  if (info.task)
    parts.push(fill(t("viewer.replay3d.simulation.task"), { task: info.task }));
  if (info.seed !== null)
    parts.push(fill(t("viewer.replay3d.simulation.seed"), { seed: info.seed }));
  if (info.run)
    parts.push(fill(t("viewer.replay3d.simulation.run"), { run: info.run }));
  return <p className="vw-r3d-note vw-r3d-sim">{parts.join(" · ")}</p>;
}

/** Each drawn object's box centre at the current time. */
function ObjectsReadout({
  track,
  time,
}: {
  track: SimObjectsTrack;
  time: number;
}) {
  const { t } = useLocale();
  const scratch = {
    sample: new Float64Array(7),
    position: new Float64Array(3),
    quaternion: new Float64Array(4),
  };
  return (
    <div className="vw-r3d-readout">
      {track.objects.map((object, index) => {
        if (!object.extents) return null;
        simObjectBoxAt(track, index, time, scratch);
        return (
          <p key={object.name}>
            {fill(t("viewer.replay3d.objects.readout"), {
              label: object.label,
              values: fixed(scratch.position, 0, 3, 3),
            })}
          </p>
        );
      })}
    </div>
  );
}

/** What the panel could not draw of the episode's objects, and why. */
function ObjectNotes({
  declared,
  track,
  error,
}: {
  declared: number;
  track: SimObjectsTrack | null | undefined;
  error: string | null;
}) {
  const { t } = useLocale();
  const unsized = track ? track.objects.filter((o) => !o.extents) : [];
  const notes: string[] = [];
  if (error)
    notes.push(fill(t("viewer.replay3d.objects.error"), { reason: error }));
  if (declared > 0 && track === null)
    notes.push(t("viewer.replay3d.objects.missing"));
  if (unsized.length > 0)
    notes.push(
      fill(t("viewer.replay3d.objects.noSize"), {
        count: unsized.length,
        names: unsized.map((o) => o.name).join(", "),
      }),
    );
  if (notes.length === 0) return null;
  return (
    <ul className="vw-r3d-notes">
      {notes.map((note) => (
        <li key={note}>{note}</li>
      ))}
    </ul>
  );
}

/** Distance of the declared frame from the flange, in millimetres, for the notes. */
const frameDistanceMm = (data: ReplayData) =>
  data.eeFrame ? (Math.hypot(...data.eeFrame.position) * 1000).toFixed(1) : "";

function ReplayNotes({ data }: { data: ReplayData }) {
  const { t } = useLocale();
  return (
    <ul className="vw-r3d-notes">
      {data.mode === "pose" && !data.eeFrame && (
        <li>{t("viewer.replay3d.poseNote")}</li>
      )}
      {data.eeFrame && (
        <li>
          {fill(t("viewer.replay3d.frameDeclared"), {
            frame: data.eeFrame.name,
            distance: frameDistanceMm(data),
          })}
        </li>
      )}
      {data.reconstructed && data.eeFrame && (
        <li>
          {fill(t("viewer.replay3d.reconstructedNote"), {
            frame: data.eeFrame.name,
          })}
        </li>
      )}
      {data.reconstructed && data.reconstructed.failed > 0 && (
        <li>
          {fill(t("viewer.replay3d.reconstructedFailed"), {
            rows: data.reconstructed.failed,
          })}
        </li>
      )}
      {data.safety && !data.safetyDrawn && (
        <li>{t("viewer.replay3d.safety.notDrawn")}</li>
      )}
      {data.eeFrameName && !data.eeFrame && (
        <li>
          {fill(t("viewer.replay3d.frameUnknown"), {
            frame: data.eeFrameName,
          })}
        </li>
      )}
      {data.actionCheck.kind === "next-state" && (
        <li>
          {fill(t("viewer.replay3d.actionIsNextState"), {
            rows: data.actionCheck.rows,
          })}
        </li>
      )}
      {data.actionCheck.kind === "differs" && (
        <li>
          {fill(t("viewer.replay3d.actionDiffers"), {
            rows: data.actionCheck.rows,
            differing: data.actionCheck.differing,
          })}
        </li>
      )}
      {data.actionMode !== "none" &&
        data.actionCheck.kind === "unchecked" &&
        data.actionCheck.reason === "thinned" && (
          <li>{t("viewer.replay3d.actionUncheckedThinned")}</li>
        )}
      {data.mode === "joints" &&
        data.actionMode === "pose" &&
        !data.eeFrame && <li>{t("viewer.replay3d.actionFrameNote")}</li>}
      {data.gripper && <li>{t("viewer.replay3d.noGripperModel")}</li>}
      {data.gripperKind === "unknown" && (
        <li>{t("viewer.replay3d.gripperUnknownNote")}</li>
      )}
      {data.maybeSampled && (
        <li>{fill(t("viewer.replay3d.sampled"), { rows: data.rows })}</li>
      )}
      {data.warnings.map((warning) =>
        warning.kind === "joints-clamped" ? (
          <li key={`clamp-${warning.track}`}>
            {fill(
              t(
                warning.track === "state"
                  ? "viewer.replay3d.warnClampedState"
                  : "viewer.replay3d.warnClampedAction",
              ),
              { rows: warning.rows, far: warning.farRows },
            )}
          </li>
        ) : (
          <li key="missing">
            {fill(t("viewer.replay3d.warnMissing"), { rows: warning.rows })}
          </li>
        ),
      )}
    </ul>
  );
}
