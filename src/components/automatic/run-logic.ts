// Pure rules of the run window: the state graph, the blind-label rule, the
// resume result messages, polling and the metrics table. No React here, so the
// tests can call it directly. Texts are catalogue keys (`automatic.run.*`).
import type {
  CommandResult,
  ExecutionMode,
  MetricsReport,
  OperatorLabel,
  PendingCard,
  ResetMode,
  RunEvent,
  RunProgress,
  RunSnapshot,
} from "./types";

// ── State graph ───────────────────────────────────────────────────────────

/** The 16 states of `levi/domain/aeri.py` (`AERI_STATES`), by lane. */
export const STATE_LANES: { id: string; key: string; states: string[] }[] = [
  {
    id: "forward",
    key: "automatic.run.lane.forward",
    states: [
      "PREFLIGHT",
      "VERIFY_INITIAL",
      "FORWARD_ACTIVE",
      "FORWARD_JUDGING",
      "FORWARD_STOPPING",
      "FORWARD_FINALIZE",
      "ROBOT_HOME",
      "SCENE_ASSESS",
    ],
  },
  {
    id: "reset",
    key: "automatic.run.lane.reset",
    states: [
      // The operator's takeover before the reset policy (subtask.grasp_assist).
      "GRASP_ASSIST",
      "RESET_ACTIVE",
      "RESET_JUDGING",
      "RESET_VERIFY",
      "RESET_FINALIZE",
    ],
  },
  {
    id: "end",
    key: "automatic.run.lane.end",
    states: ["WAIT_HUMAN", "FAULT_LOCKED", "COMPLETED"],
  },
];
export const RESET_STATES = [
  "GRASP_ASSIST",
  "RESET_ACTIVE",
  "RESET_JUDGING",
  "RESET_VERIFY",
  "RESET_FINALIZE",
];

export const STATE_LABEL: Record<string, string> = {
  INIT: "automatic.run.state.INIT",
  PREFLIGHT: "automatic.run.state.PREFLIGHT",
  VERIFY_INITIAL: "automatic.run.state.VERIFY_INITIAL",
  FORWARD_ACTIVE: "automatic.run.state.FORWARD_ACTIVE",
  FORWARD_JUDGING: "automatic.run.state.FORWARD_JUDGING",
  FORWARD_STOPPING: "automatic.run.state.FORWARD_STOPPING",
  FORWARD_FINALIZE: "automatic.run.state.FORWARD_FINALIZE",
  ROBOT_HOME: "automatic.run.state.ROBOT_HOME",
  SCENE_ASSESS: "automatic.run.state.SCENE_ASSESS",
  GRASP_ASSIST: "automatic.run.state.GRASP_ASSIST",
  RESET_ACTIVE: "automatic.run.state.RESET_ACTIVE",
  RESET_JUDGING: "automatic.run.state.RESET_JUDGING",
  RESET_VERIFY: "automatic.run.state.RESET_VERIFY",
  RESET_FINALIZE: "automatic.run.state.RESET_FINALIZE",
  WAIT_HUMAN: "automatic.run.state.WAIT_HUMAN",
  FAULT_LOCKED: "automatic.run.state.FAULT_LOCKED",
  COMPLETED: "automatic.run.state.COMPLETED",
};

export type NodeStatus = "current" | "disabled" | "normal";
export interface GraphNode {
  state: string;
  status: NodeStatus;
}
export interface GraphLane {
  id: string;
  key: string;
  nodes: GraphNode[];
}

/** In `human_assisted` the RESET_* states (and GRASP_ASSIST) are never entered. */
export function resetUnused(mode: ResetMode | null | undefined): boolean {
  return mode === "human_assisted";
}

export function stateGraph(
  state: string,
  mode: ResetMode | null | undefined,
): GraphLane[] {
  const lanes: GraphLane[] = STATE_LANES.map((lane) => ({
    id: lane.id,
    // A subtask loop has no reset policy: its reverse loop's subtasks are
    // the reset episodes.
    key:
      lane.id === "reset" && mode === "subtask_loop"
        ? "automatic.run.lane.reset_subtask"
        : lane.key,
    nodes: lane.states.map((name) => ({
      state: name,
      status:
        name === state
          ? "current"
          : resetUnused(mode) && RESET_STATES.includes(name)
            ? "disabled"
            : "normal",
    })),
  }));
  // A state this page does not know (INIT, or one added later) is still shown.
  const known = STATE_LANES.some((lane) => lane.states.includes(state));
  if (state && !known)
    lanes.unshift({
      id: "other",
      key: "automatic.run.lane.other",
      nodes: [{ state, status: "current" }],
    });
  return lanes;
}

export const EXECUTION_MODE_LABEL: Record<ExecutionMode, string> = {
  dry_run: "automatic.run.mode.dry_run",
  shadow: "automatic.run.mode.shadow",
  assisted: "automatic.run.mode.assisted",
  autonomous: "automatic.run.mode.autonomous",
};
export const RESET_MODE_LABEL: Record<ResetMode, string> = {
  single_reset_policy: "automatic.run.reset.single_reset_policy",
  human_assisted: "automatic.run.reset.human_assisted",
  subtask_loop: "automatic.run.reset.subtask_loop",
};
/** The progress label of a run: a subtask loop counts rounds, not episodes
 * (its `episodes.done` / `episodes_done` is the rounds ended). */
export function progressKey(mode: string | null | undefined): string {
  return mode === "subtask_loop"
    ? "automatic.run.list.progress_rounds"
    : "automatic.run.list.progress";
}
/** Modes that move the robot (the first release has no adapter for them). */
export function movesRobot(mode: ExecutionMode | string | undefined): boolean {
  return !!mode && mode !== "dry_run" && mode !== "shadow";
}

// ── Blind labels ──────────────────────────────────────────────────────────

/** True while the operator has not labelled the last episode: the automatic
 * verdict and how the episode ended must not be shown or hinted at. */
export function isBlind(card: PendingCard | null | undefined): boolean {
  return !!card && card.operator_label.hidden_until_labelled !== false;
}
/** The automatic verdict, only after the operator's label. */
export function visibleVerdict(card: PendingCard): string | null {
  return isBlind(card) ? null : card.operator_label.automatic_verdict;
}
/** How the last episode ended (an early stop is a hint of the verdict). */
export function visibleEnding(card: PendingCard): {
  endedBy: string | null;
  stopReason: string | null;
  rolloutLabel: string | null;
} {
  if (isBlind(card) || !card.last_episode)
    return { endedBy: null, stopReason: null, rolloutLabel: null };
  return {
    endedBy: card.last_episode.ended_by ?? null,
    stopReason: card.last_episode.stop_reason ?? null,
    rolloutLabel: card.last_episode.rollout_label ?? null,
  };
}
/** After a label is posted the answer's card is shown until a poll catches
 * up; a poll that still says "blind" for the same episode is older. */
export function mergeCard(
  polled: PendingCard | null,
  posted: PendingCard | null,
): PendingCard | null {
  if (!posted) return polled;
  if (!polled) return null;
  const same =
    polled.last_episode?.episode_id === posted.last_episode?.episode_id;
  return same && isBlind(polled) && !isBlind(posted) ? posted : polled;
}
/** The fields that could tell the verdict of an unlabelled episode. */
const REVEALING = /early[_ -]?stop|goal[_ -]?verified|verdict|outcome/i;
export function maskEvent(event: RunEvent, blind: boolean): RunEvent {
  if (!blind) return event;
  const reveals = [event.kind, event.reason, event.to].some(
    (field) => !!field && REVEALING.test(field),
  );
  return reveals ? { ...event, reason: null, kind: "hidden" } : event;
}

export const LABEL_KEY: Record<OperatorLabel, string> = {
  success: "automatic.run.label.success",
  failure: "automatic.run.label.failure",
  discarded: "automatic.run.label.discarded",
  unclear: "automatic.run.label.unclear",
};
export const LABELS: OperatorLabel[] = [
  "success",
  "failure",
  "discarded",
  "unclear",
];

// ── Resume and stop results ───────────────────────────────────────────────

export const RESULT_KEY: Record<string, string> = {
  applied: "automatic.run.result.applied",
  repeated: "automatic.run.result.repeated",
  stale_sequence: "automatic.run.result.stale_sequence",
  confirmations_missing: "automatic.run.result.confirmations_missing",
  not_waiting: "automatic.run.result.not_waiting",
  not_running: "automatic.run.result.not_running",
  refused: "automatic.run.result.refused",
};
export function resultKey(result: CommandResult | null): string | null {
  if (!result) return null;
  if (result.code && result.code in RESULT_KEY) return RESULT_KEY[result.code];
  return RESULT_KEY[result.result] ?? RESULT_KEY.refused;
}
/** A result that ends the dialog (done or already done). */
export function resultDone(result: CommandResult | null): boolean {
  return result?.result === "applied" || result?.result === "repeated";
}

// ── Scene check ───────────────────────────────────────────────────────────

export type SceneAnswer = true | false | null;
/** Only the predicates the question named, each answered; "cannot see" is null. */
export function sceneAnswers(
  names: string[],
  chosen: Record<string, SceneAnswer | undefined>,
): Record<string, SceneAnswer> {
  const out: Record<string, SceneAnswer> = {};
  for (const name of names) out[name] = chosen[name] ?? null;
  return out;
}
export function sceneComplete(
  required: string[],
  chosen: Record<string, SceneAnswer | undefined>,
): boolean {
  return required.every((name) => chosen[name] !== undefined);
}
/** Seconds left to answer, never below zero. */
export function sceneSecondsLeft(
  askedAt: number,
  timeoutS: number,
  now: number,
): number {
  return Math.max(0, Math.ceil((askedAt + timeoutS * 1000 - now) / 1000));
}

// ── Polling ───────────────────────────────────────────────────────────────

const ACTIVE_MS = 2000;
const HIDDEN_MS = 15000;
const IDLE_MS = 10000;
const MAX_BACKOFF_MS = 30000;
export const FINISHED_STATES = ["COMPLETED"];

/** A run whose journal has had no new line for this long is drawn as quiet in
 * the list. A run waiting for a person or inside a long episode can be quiet
 * too, so the row only says how old the last line is; it never says "dead". */
export const STALE_RUN_MS = 10 * 60_000;
export function isStaleRun(
  run: { state: string; updated_at?: number | null },
  now: number,
): boolean {
  return (
    !FINISHED_STATES.includes(run.state) &&
    typeof run.updated_at === "number" &&
    now - run.updated_at > STALE_RUN_MS
  );
}

/** 2 s while the run is going, a lot slower in a hidden tab or after it ended;
 * a failed request doubles the wait up to 30 s. */
export function nextPollDelay(opts: {
  hidden: boolean;
  state?: string;
  failures?: number;
}): number {
  const base = opts.hidden
    ? HIDDEN_MS
    : opts.state && FINISHED_STATES.includes(opts.state)
      ? IDLE_MS
      : ACTIVE_MS;
  return Math.min(MAX_BACKOFF_MS, base * 2 ** Math.min(opts.failures ?? 0, 5));
}

/** What the run window refreshes on. The metrics follow the journal, the
 * labels and the manifest; the event list appends when the journal grows
 * and reads its window again when `visibility` changes. A snapshot of an
 * older server (no `revisions`) falls back to the journal `seq` alone.
 * Controls never use these: resume sends the journal sequence. */
export function displayRevisions(snapshot: RunSnapshot | null | undefined): {
  journalSeq: number | undefined;
  metricsKey: string | undefined;
  visibility: string | undefined;
} {
  if (!snapshot) {
    return {
      journalSeq: undefined,
      metricsKey: undefined,
      visibility: undefined,
    };
  }
  const found = snapshot.revisions;
  if (!found) {
    return {
      journalSeq: snapshot.seq,
      metricsKey: String(snapshot.seq),
      visibility: undefined,
    };
  }
  return {
    journalSeq: found.journal_seq,
    metricsKey: `${found.journal_seq}:${found.labels}:${found.manifest}`,
    visibility: found.visibility,
  };
}

// ── Durations ─────────────────────────────────────────────────────────────

/** A duration in the page language: `t` is the catalogue lookup. */
export function localDuration(ms: number, t: (key: string) => string): string {
  if (ms < 1000)
    return t("automatic.duration.ms").replace("{ms}", String(Math.round(ms)));
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60)
    return t("automatic.duration.s").replace("{s}", String(seconds));
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60)
    return t("automatic.duration.min")
      .replace("{m}", String(minutes))
      .replace("{s}", String(seconds % 60));
  return t("automatic.duration.h")
    .replace("{h}", String(Math.floor(minutes / 60)))
    .replace("{m}", String(minutes % 60));
}

// ── Metrics ───────────────────────────────────────────────────────────────

export interface MetricRow {
  path: string;
  /** A ratio over nothing (`0 / 0`): no data, which is not a rate of zero. */
  noData?: boolean;
  /** A time in milliseconds (shown as a duration). */
  ms?: boolean;
  /** The top-level group (`agreement`, `turnaround`, ...). */
  group: string;
  value: string;
  /** A rate with its Wilson 95 % interval. */
  interval?: [number, number];
  comparable: boolean | null;
}

function isRatio(value: unknown): value is {
  n: number;
  of: number;
  rate: number | null;
  wilson95: [number, number] | null;
} {
  if (!value || typeof value !== "object") return false;
  const v = value as Record<string, unknown>;
  return "n" in v && "of" in v && "rate" in v && "wilson95" in v;
}
const pct = (x: number) => `${(x * 100).toFixed(1)} %`;

/** Flatten the report into rows: a `{n, of, rate, wilson95}` object becomes one
 * row with its interval; scalars become rows; long lists and deep objects are
 * left out. `blind` removes the agreement group (it would compare the
 * operator's label with the automatic verdict). */
export function metricRows(report: MetricsReport, blind: boolean): MetricRow[] {
  const comparable = new Set(report.comparable ?? []);
  const specific = new Set(report.mode_specific ?? []);
  const rows: MetricRow[] = [];
  const kind = (path: string): boolean | null => {
    for (const name of comparable)
      if (path === name || path.startsWith(`${name}.`)) return true;
    for (const name of specific)
      if (path === name || path.startsWith(`${name}.`)) return false;
    return null;
  };
  const SKIP = new Set([
    "schema",
    "note",
    "comparable",
    "mode_specific",
    "mode_source",
    "truth",
    "reset_mode",
    "scene_check",
  ]);
  const walk = (value: unknown, path: string, depth: number) => {
    const group = path.split(".")[0];
    if (blind && group === "agreement") return;
    if (isRatio(value)) {
      const text =
        value.rate == null
          ? `${value.n} / ${value.of}`
          : `${value.n} / ${value.of} (${pct(value.rate)})`;
      rows.push({
        path,
        group,
        value: text,
        interval: value.wilson95 ?? undefined,
        comparable: kind(path),
        noData: value.of === 0,
      });
      return;
    }
    if (value === null || value === undefined) return;
    if (typeof value === "object") {
      if (Array.isArray(value) || depth >= 3) return;
      for (const [key, inner] of Object.entries(value))
        if (!(depth === 0 && SKIP.has(key)))
          walk(inner, path ? `${path}.${key}` : key, depth + 1);
      return;
    }
    rows.push({
      path,
      group,
      value: String(value),
      comparable: kind(path),
      ms: typeof value === "number" && isMs(path),
    });
  };
  walk(report, "", 0);
  return rows;
}

// ── Metrics in words ──────────────────────────────────────────────────────

/** Last path segments that count things even under a `*_ms` parent. */
const COUNT_LAST = new Set(["n", "open_waits", "unmeasured", "count"]);
/** Whether a numeric metric is a time in milliseconds. */
export function isMs(path: string): boolean {
  const parts = path.split(".");
  const last = parts[parts.length - 1];
  if (COUNT_LAST.has(last)) return false;
  return parts.some((part) => part.endsWith("_ms"));
}

/** The groups of the metrics section, in reading order: the top-level key of
 * the report decides the group (anything unlisted goes to the overview). */
export const METRIC_GROUPS: { id: string; paths: string[] }[] = [
  {
    id: "overview",
    paths: [
      "truth_labels",
      "time_per_valid_episode_ms",
      "human_minutes_per_valid_episode",
      "scene_decisions_by_human",
    ],
  },
  { id: "intervention", paths: ["automation", "turnaround"] },
  { id: "early", paths: ["early_termination", "autonomous"] },
  { id: "reset", paths: ["reset"] },
  { id: "agreement", paths: ["agreement"] },
];

export interface MetricGroup {
  id: string;
  rows: MetricRow[];
}

/** Rows sorted into their groups; an empty group is not returned. */
export function metricGroups(rows: MetricRow[]): MetricGroup[] {
  const out = METRIC_GROUPS.map((g) => ({ id: g.id, rows: [] as MetricRow[] }));
  for (const row of rows) {
    const top = row.path.split(".")[0];
    const at = METRIC_GROUPS.findIndex((g) => g.paths.includes(top));
    out[at === -1 ? 0 : at].rows.push(row);
  }
  return out.filter((g) => g.rows.length > 0);
}

/** The heading of a metrics group. */
export function groupName(id: string, t: (key: string) => string): string {
  return known(`automatic.metric.group.${id}`, id, t);
}

/** A path segment in plain words when the catalogue knows it, else its own
 * words (underscores to spaces). */
function segmentText(segment: string, t: (key: string) => string): string {
  const key = `automatic.metric.seg.${segment}`;
  const text = t(key);
  return text === key ? segment.replace(/_/g, " ") : text;
}

/** The name of a metric: its path without the group's own key, each segment
 * in words. */
export function metricName(path: string, t: (key: string) => string): string {
  const parts = path.split(".");
  const shown = parts.length > 1 ? parts.slice(1) : parts;
  return shown.map((part) => segmentText(part, t)).join(" · ");
}

/** The value cell of a metric in words. */
export function metricValue(
  row: MetricRow,
  t: (key: string) => string,
): string {
  if (row.noData) return t("automatic.metric.no_data");
  if (row.ms) return localDuration(Number(row.value), t);
  if (row.value === "true") return t("automatic.metric.yes");
  if (row.value === "false") return t("automatic.metric.no");
  if (row.value in RESET_MODE_LABEL)
    return t(RESET_MODE_LABEL[row.value as ResetMode]);
  return row.value;
}

// ── Events and cards in words ─────────────────────────────────────────────

function known(key: string, fallback: string, t: (key: string) => string) {
  const text = t(key);
  return text === key ? fallback : text;
}

/** What kind of journal line this is (`committed`, `note`). */
export function eventKind(kind: string, t: (key: string) => string): string {
  return known(`automatic.event.kind.${kind}`, kind, t);
}
/** Why a state moved or what a note says, in words when the page knows the
 * code, else the code as the server sent it. */
export function eventReason(
  reason: string,
  t: (key: string) => string,
): string {
  return known(`automatic.event.reason.${reason}`, reason, t);
}
/** The scene check's decision (`ready`, `reset_required`, `unknown`). */
export function decisionText(
  decision: string,
  t: (key: string) => string,
): string {
  return known(`automatic.assess.decision.${decision}`, decision, t);
}
/** The episode the run is on: the server sends its id (older fixtures sent an
 * object with `no` or `episode_id`). */
export function currentEpisodeText(
  current: unknown,
  previous: string | null = null,
): string | null {
  if (typeof current === "string" && current) return current;
  if (current && typeof current === "object") {
    const c = current as { no?: number | string; episode_id?: string };
    const named = c.no ?? c.episode_id;
    if (named !== undefined && named !== null && named !== "")
      return String(named);
  }
  return previous;
}

/** The step of the episode being run as words. A number from the server is a
 * lower bound (the run's step file is written in blocks); with none, a dash
 * and the reason the server gave: never a guess. */
export function stepProgressText(
  progress: RunProgress,
  t: (key: string) => string,
): string {
  const limit = progress.max_steps != null ? ` / ${progress.max_steps}` : "";
  if (typeof progress.step === "number") {
    const bound = progress.lower_bound !== false;
    return `${bound ? "≥ " : ""}${progress.step}${limit}${
      bound ? ` (${t("automatic.req.step_lower_bound")})` : ""
    }`;
  }
  const key = `automatic.req.step_reason.${progress.reason ?? ""}`;
  const why = progress.reason && t(key) !== key ? ` (${t(key)})` : "";
  return `—${limit}${why}`;
}
