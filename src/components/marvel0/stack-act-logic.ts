// The controls of the arm stack, from the `act` part of `GET
// /api/levi/marvel0/stack` (`levi.marvel0.stack.v1`, levi/marvel0/stack_act.py):
// per terminal M, A, B and C its state, the ready lines seen and still
// missing, whether it can be started or stopped and, when not, the backend's
// own blockers; the arm-controller marker with its wait; the gripper test; the
// guided sequence; the checks the page may run. Pure: what each button shows
// and why it is off is decided here, from what the backend said. A value of
// the wrong type reads as unknown and switches the control off; the page
// never works out a blocker itself.
import {
  blockersOf,
  codedSay,
  paramsOf,
  stopping,
  type Blocker,
  type Known,
} from "./ctl-text";
import {
  bool,
  list,
  num,
  rec,
  str,
  type Rec,
  type Worded,
} from "./marvel0-json";
import type { Say } from "./marvel0-logic";
import type { StackView } from "./stack-status-logic";

export const COMPS = ["M", "A", "B", "C"] as const;
export type CompId = (typeof COMPS)[number];
export const lower = (id: CompId): string => id.toLowerCase();

export const COMP_STATES = [
  "idle",
  "starting",
  "ready",
  "failed",
  "dead",
  "unknown",
  "foreign_running",
  "stopping",
] as const;
export type CompState = (typeof COMP_STATES)[number];
export type Tone = "neutral" | "success" | "warning" | "danger" | "info";

export const STATE_TONE: Record<CompState, Tone> = {
  idle: "neutral",
  starting: "info",
  ready: "success",
  failed: "danger",
  dead: "danger",
  unknown: "warning",
  foreign_running: "warning",
  stopping: "info",
};
/** The catalogue key of each state's word. */
export const stateKey = (state: CompState): string =>
  `marvel0.ctl.state.${state}`;

/** A ready line: the evidence the backend waits for, as `{key, kind, text}`. */
export interface ReadyLine {
  key: string;
  /** `log`, `health` or `socket`: where the evidence is read. */
  kind: string;
  worded: Worded<Say>;
}
export interface Readiness {
  /** The lines already seen. */
  seen: ReadyLine[];
  /** The ones still to come. */
  missing: ReadyLine[];
  /** Seconds since the start. */
  waitedS: number | null;
  /** Seconds after which the backend calls a start failed. */
  timeoutS: number | null;
}

export interface CompView {
  id: CompId;
  state: CompState;
  /** Why the state is what it is, in the page's words or the server's. */
  reason: Worded<Say> | null;
  /** What went wrong after a start, when it did. */
  failure: Worded<Say> | null;
  unit: string | null;
  readiness: Readiness | null;
  canStart: boolean;
  startBlockers: Blocker[];
  canStop: boolean;
  stopBlockers: Blocker[];
  /** The phrases to type, as the backend names them. */
  confirm: { start: string | null; stop: string | null };
  /** The checks of the person a start asks for, by key. */
  attest: string[];
  /** The phrase that overrides the client rule of a stop (C only). */
  override: string | null;
  /** The stop is refused only because a client is on the robot server and
   * the override phrase would lift that. */
  canStopWithOverride: boolean;
  /** A remark to show after or beside a stop (the arm stays under control). */
  stopNote: string | null;
}

export interface MarkerAct {
  state: "present" | "absent" | "unknown";
  ageS: number | null;
  /** The page made it (it may remove it); a marker someone else made can be
   * adopted. */
  ours: boolean | null;
  /** Seconds the marker must exist before A may start. */
  waitS: number | null;
  /** Seconds of the wait that were left when the sample was taken. */
  remainingS: number | null;
  /** The marker is absent on a machine the page acts on: "Set marker" is
   * shown (on, or off with `touchBlockers` beside it). */
  showTouch: boolean;
  canTouch: boolean;
  /** What keeps "set marker" from being on besides the marker's own state (a
   * guided stop that runs), in the backend's words. */
  touchBlockers: Blocker[];
  canAdopt: boolean;
  /** Releasing is the S4-0 card's: only a marker of the page, and only when A
   * is gone and the arm shows no control connection. */
  canRelease: boolean;
  releaseBlockers: Blocker[];
}

export interface GripperLast {
  action: "open" | "close" | "position" | null;
  ok: boolean | null;
  /** The backend's word for how it ended (`reached`, `stalled`, ...). */
  code: string | null;
  reached: boolean | null;
  stalled: boolean | null;
  /** Epoch seconds. */
  at: number | null;
}
export interface GripperAct {
  /** A test is running now. */
  running: boolean;
  canRun: boolean;
  blockers: Blocker[];
  last: GripperLast | null;
  attest: string[];
}

/** How the last gripper test ended: it reached its position, it stalled, or
 * it did not reach it for another reason (or the backend did not say). */
export type GripperOutcome = "reached" | "stalled" | "failed";
export function gripperOutcome(last: GripperLast): GripperOutcome {
  if (last.stalled === true) return "stalled";
  return last.reached === true && last.ok !== false ? "reached" : "failed";
}
/** The last gripper test did not pass. B can still be ready (the controller is
 * up), so the strip and B's card say "Ready, test failed" and keep it in view
 * until a later test passes (the backend's `last` is the latest test). */
export function gripperTestFailed(gripper: GripperAct): boolean {
  return gripper.last !== null && gripperOutcome(gripper.last) !== "reached";
}

export const SEQUENCE_STATES = [
  "idle",
  "running",
  "waiting_confirm",
  "done",
  "failed",
  "cancelled",
] as const;
export type SequenceState = (typeof SEQUENCE_STATES)[number];
/** Which guided sequence the state is about: the start (M, marker, A, then B
 * and C by the person) or the stop of the whole stack (C, A, B in that order). */
export type SequenceKind = "start" | "stop";
export const SEQUENCE_STEP_STATES = [
  "pending",
  "running",
  "done",
  "skipped",
  "failed",
  "cancelled",
  "not_reached",
] as const;
export type SequenceStepState = (typeof SEQUENCE_STEP_STATES)[number];
/** One step of a guided start or stop and how far it is. A stop's steps are
 * terminals (`stop_c`, `stop_a`, `stop_b`); a start's are the chain `monitor`,
 * `probe`, `marker`, `wait`, `arm`, `await_a`, `b_probe`, `b`, `c_preflight`,
 * `c`. `terminal` is the terminal the step belongs to (the FCI check, the
 * marker and the wait belong to A). */
export interface SequenceStep {
  step: string;
  terminal: CompId;
  state: SequenceStepState;
  /** Seconds the step has taken in all; null until it has run (a step that was
   * skipped or not reached took none). The page shows where the time goes. */
  tookS: number | null;
}

/** What the start before A waits for, while it waits (the marker's age, the
 * heavy jobs of this computer, the arm's sockets). */
export interface SequenceWait {
  /** How old the marker is, and the age it must reach. */
  ageS: number | null;
  minS: number | null;
  /** Seconds to go; null while a heavy job runs (it yields within about
   * 30 s of the marker) or when nothing can be counted. */
  remainingS: number | null;
  /** Heavy jobs of the gate: `running` (a count), `unknown` (the fixed wait of
   * old applies) or `clear`. */
  heavy: { state: "clear" | "running" | "unknown"; count: number } | null;
  /** What still holds A back, by code: `marker_young`, `heavy_jobs_running`,
   * `heavy_jobs_unknown`, `arm_sockets`, `marker_absent`. */
  holds: string[];
  /** A heavy job that has not stopped after this long ends the start. */
  capS: number | null;
  /** Seconds the wait has lasted. */
  waitedS: number | null;
}

export interface SequenceAct {
  /** An idle sequence, or an older backend, names no kind: that is the start. */
  kind: SequenceKind;
  state: SequenceState;
  /** The step it is on while it runs (`monitor`, `probe`, `marker`, `wait`,
   * `arm`, `await_a` for the start; `stop_c`, `stop_a`, `stop_b` for the
   * stop). */
  step: string | null;
  /** The terminal the person has to start next while it waits. */
  next: CompId | null;
  reason: Worded<Say> | null;
  /** Seconds of the marker's wait left, while it waits for it. */
  remainingS: number | null;
  /** The steps in the order they run; empty while idle (and for an older
   * backend, which sent none for a start). */
  steps: SequenceStep[];
  /** What the start waits for before A (null outside that part of a start). */
  wait: SequenceWait | null;
  /** Seconds the steps took in all (set when it ended), and how long it has
   * been going. */
  tookS: number | null;
  elapsedS: number | null;
  /** How far the start goes by itself: to A only, or through B and C. */
  through: "a" | "c" | null;
  /** The start waits for the person's own Start of B / of C (`waiting_confirm`)
   * instead of starting it. Always true for a start that goes through A only. */
  pauseB: boolean;
  pauseC: boolean;
}

/** The stop of the whole stack: C, then A, then B (M stays), as one click.
 * The backend decides whether it is offered and says why not. */
export interface StopAllAct {
  /** The page acts on the real machine: the button and its reasons are shown.
   * (A stop needs no control file, so this is the profile alone.) */
  offered: boolean;
  canStop: boolean;
  /** Why it is not offered, in the backend's codes. */
  blockers: Blocker[];
}

export interface FciCheck {
  /** `open`, `closed` or `unreachable`. */
  state: string;
  ageS: number | null;
  /** The answer is recent enough for a start. */
  fresh: boolean;
}
export interface ServerCheck {
  ok: boolean | null;
  qos: boolean | null;
  controllers: boolean | null;
  eeFrame: boolean | null;
  ageS: number | null;
  fresh: boolean;
}
export interface OperationAct {
  /** `gripper`, `preflight_a`, `preflight_c`, `start`, `stop`... */
  kind: string;
  terminal: string | null;
  state: "running" | "done" | "failed";
  code: string | null;
  /** Epoch seconds the operation ended; null while it runs. */
  finishedAt: number | null;
}

/** One arm controller: the lab's, or the anyspeedup one with its preset. */
export interface ArmController {
  controller: "lab" | "anyspeedup";
  preset: string | null;
}

export type ArmStatus = "idle" | "match" | "changed" | "foreign" | "unknown";
/** Why rule v3 is refused at the client's start (the backend's `problem`). */
export type ArmProblem = "changed" | "foreign" | "unknown";

/** The arm controller chosen on A's card (levi/marvel0/arm_choice.py):
 * `default` (none: the control file's applies), `chosen`, `unusable` (the
 * file no longer allows it) or `unreadable`; in the last two A's start is
 * refused with `code`. */
export type ArmChoiceState = "default" | "chosen" | "unusable" | "unreadable";
export interface ArmChoice {
  state: ArmChoiceState;
  /** The saved choice; null for none (and for one that cannot be read). */
  choice: ArmController | null;
  code: string | null;
}
/** One entry of A's select: the file's default is marked, and an anyspeedup
 * entry without the file's `anyspeedup_root` cannot be chosen (`code`). */
export interface ArmOption extends ArmController {
  isDefault: boolean;
  allowed: boolean;
  code: string | null;
}

/** Which arm controller the page starts A as and which one A runs (the stack
 * document's `act.arm`). `configured` is what the page will start A as: the
 * choice made on A's card, else the control file's (`file`). `running` is
 * what the page's own A was started as: the page goes by the A that runs.
 * `alpha` is what rule v3's filter is forced to (the running A's preset's;
 * null when nothing is forced), `problem` why rule v3 is refused, `rampOk`
 * whether rules v1 and v2 are offered, and `suffix` what the default rollout
 * group gets. `options`, `chooseBlockers` and `canChoose` are A's select. */
export interface ArmView {
  configured: ArmController | null;
  /** The stack is switched on (the page starts A). */
  enabled: boolean;
  running: ArmController | null;
  status: ArmStatus;
  alpha: number | null;
  problem: ArmProblem | null;
  rampOk: boolean;
  suffix: string;
  /** The control file's own controller: the default of A. */
  file: ArmController | null;
  choice: ArmChoice;
  /** Empty when the backend does not offer the select (an older one). */
  options: ArmOption[];
  chooseBlockers: Blocker[];
  canChoose: boolean;
}

/** A line of the control file the backend refused: the field and a short
 * code, never a value. */
export interface ControlError {
  field: string;
  code: string;
}

export interface ActView {
  enabled: boolean;
  /** The product LEVI acts on the real machine; anything else only shows. */
  real: boolean;
  comps: Record<CompId, CompView>;
  marker: MarkerAct;
  gripper: GripperAct;
  sequence: SequenceAct;
  stopAll: StopAllAct;
  fci: FciCheck | null;
  server: ServerCheck | null;
  /** An operation of the page that runs now, or ended last. */
  operation: OperationAct | null;
  /** Which arm controller the control file names and which one A runs; null
   * when the document does not say (an older backend). */
  arm: ArmView | null;
  /** Why the control file is not valid, when it is not (field and code). */
  controlErrors: ControlError[];
  /** Notices of the backend, by code, with their facts. */
  notices: Array<{ code: string; params: Record<string, string | number> }>;
  /** The phrases to type, by name, as the backend names them. */
  phrases: Record<string, string>;
  /** Epoch seconds of the sample. */
  sampledAt: number | null;
}

const REASON = ["marvel0.ctl.reason.", "marvel0.stack.code."];
/** Why a guided start or stop ended: its own reasons, then the codes of a
 * refusal (a stop that met a client ends there with that code). */
const SEQUENCE_REASON = ["marvel0.ctl.seq.reason.", "marvel0.ctl.block."];
const FAILURE = ["marvel0.ctl.failure."];

function compState(value: unknown): CompState {
  return COMP_STATES.includes(value as CompState)
    ? (value as CompState)
    : "unknown";
}

function coded(
  prefixes: string[],
  raw: unknown,
  known: Known,
  params: Record<string, string | number> = {},
): Worded<Say> | null {
  const code = str(raw, 80);
  return code ? codedSay(prefixes, code, code, params, known) : null;
}

function lines(raw: unknown, known: Known): ReadyLine[] {
  return list(raw).flatMap((entry): ReadyLine[] => {
    const item = rec(entry);
    const key = str(item?.key, 80);
    if (!item || !key) return [];
    return [
      {
        key,
        kind: str(item.kind, 20) ?? "log",
        worded: codedSay(
          "marvel0.ctl.ready.",
          key,
          str(item.text, 200) ?? key,
          {},
          known,
        ),
      },
    ];
  });
}

function readiness(raw: unknown, known: Known): Readiness | null {
  const item = rec(raw);
  if (!item) return null;
  return {
    seen: lines(item.seen, known),
    missing: lines(item.missing, known),
    waitedS: num(item.waited_s),
    timeoutS: num(item.timeout_s),
  };
}

function strings(raw: unknown): string[] {
  return list(raw)
    .map((entry) => str(entry, 80))
    .filter((entry): entry is string => entry !== null);
}

function comp(
  id: CompId,
  raw: Rec | null,
  known: Known,
  real: boolean,
): CompView {
  const confirm = rec(raw?.confirm);
  const attest = rec(raw?.attest);
  return {
    id,
    state: compState(raw?.state),
    reason: coded(REASON, raw?.reason, known),
    failure: coded(FAILURE, raw?.failure, known),
    unit: str(raw?.unit, 120),
    readiness: readiness(raw?.readiness, known),
    // The backend decides; the page only adds that nothing is offered when it
    // does not act (a worktree instance) or sent no answer for this terminal.
    canStart: real && raw !== null && bool(raw.can_start) === true,
    startBlockers: blockersOf(raw?.start_blockers, known),
    canStop: real && raw !== null && bool(raw.can_stop) === true,
    stopBlockers: blockersOf(raw?.stop_blockers, known),
    confirm: { start: str(confirm?.start, 80), stop: str(confirm?.stop, 80) },
    attest: strings(attest?.start),
    override: str(raw?.override, 80),
    canStopWithOverride:
      real && raw !== null && bool(raw.can_stop_with_override) === true,
    stopNote: str(raw?.stop_note, 80),
  };
}

function markerAct(
  raw: Rec | null,
  real: boolean,
  enabled: boolean,
  passive: StackView | null,
  known: Known,
): MarkerAct {
  const state =
    raw?.state === "present" || raw?.state === "absent" ? raw.state : "unknown";
  const ours = bool(raw?.ours);
  const touchBlockers = blockersOf(raw?.touch_blockers, known);
  return {
    state,
    ageS: num(raw?.age_s),
    ours,
    waitS: num(raw?.wait_s),
    remainingS: num(raw?.remaining_s),
    showTouch: real && enabled && state === "absent",
    canTouch:
      real &&
      enabled &&
      state === "absent" &&
      stopping(touchBlockers).length === 0,
    touchBlockers,
    canAdopt: real && enabled && state === "present" && ours === false,
    canRelease:
      real &&
      state === "present" &&
      ours === true &&
      passive?.marker.canClear === true,
    releaseBlockers: [],
  };
}

function gripperAct(raw: Rec | null, known: Known, real: boolean): GripperAct {
  const last = rec(raw?.last);
  const action =
    last?.action === "open" ||
    last?.action === "close" ||
    last?.action === "position"
      ? last.action
      : null;
  return {
    running: raw?.state === "running",
    canRun: real && bool(raw?.can_run) === true,
    blockers: blockersOf(raw?.blockers, known),
    last: last
      ? {
          action,
          ok: bool(last.ok),
          code: str(last.code, 40),
          reached: bool(last.reached),
          stalled: bool(last.stalled),
          at: num(last.at),
        }
      : null,
    attest: strings(raw?.attest),
  };
}

function sequenceAct(raw: Rec | null, known: Known): SequenceAct {
  const next = str(raw?.next, 4)?.toUpperCase();
  return {
    kind: raw?.kind === "stop" ? "stop" : "start",
    state: SEQUENCE_STATES.includes(raw?.state as SequenceState)
      ? (raw!.state as SequenceState)
      : "idle",
    step: str(raw?.step, 40),
    next: COMPS.includes(next as CompId) ? (next as CompId) : null,
    reason: coded(
      SEQUENCE_REASON,
      raw?.reason,
      known,
      paramsOf(raw?.reason_params),
    ),
    remainingS: num(raw?.remaining_s),
    steps: sequenceSteps(raw?.steps),
    wait: sequenceWait(rec(raw?.wait)),
    tookS: num(raw?.took_s),
    elapsedS: num(raw?.elapsed_s),
    through: raw?.through === "a" || raw?.through === "c" ? raw.through : null,
    pauseB: bool(rec(raw?.pauses)?.b) === true,
    pauseC: bool(rec(raw?.pauses)?.c) === true,
  };
}

function stopAllAct(
  act: Rec,
  checks: Rec | null,
  known: Known,
  offered: boolean,
): StopAllAct {
  return {
    offered,
    // The backend decides; nothing is offered when this page does not act.
    canStop: offered && bool(checks?.can_stop_all) === true,
    blockers: blockersOf(act.stop_all_blockers, known),
  };
}

function sequenceWait(raw: Rec | null): SequenceWait | null {
  if (!raw) return null;
  const heavy = rec(raw.heavy);
  const state = heavy?.state;
  return {
    ageS: num(raw.age_s),
    minS: num(raw.min_s),
    remainingS: num(raw.remaining_s),
    heavy: heavy
      ? {
          state: state === "running" || state === "unknown" ? state : "clear",
          count: num(heavy.count) ?? 0,
        }
      : null,
    holds: strings(raw.holds),
    capS: num(raw.cap_s),
    waitedS: num(raw.waited_s),
  };
}

function sequenceSteps(raw: unknown): SequenceStep[] {
  return list(raw).flatMap((entry): SequenceStep[] => {
    const item = rec(entry);
    const step = str(item?.step, 40);
    const terminal = str(item?.terminal, 4)?.toUpperCase();
    const state = item?.state;
    if (!item || !step || !COMPS.includes(terminal as CompId)) return [];
    return [
      {
        step,
        terminal: terminal as CompId,
        state: SEQUENCE_STEP_STATES.includes(state as SequenceStepState)
          ? (state as SequenceStepState)
          : "pending",
        tookS: num(item.took_s),
      },
    ];
  });
}

function fciCheck(raw: unknown): FciCheck | null {
  const item = rec(raw);
  const state = str(item?.state, 20);
  return item && state
    ? { state, ageS: num(item.age_s), fresh: bool(item.fresh) === true }
    : null;
}

function serverCheck(raw: unknown): ServerCheck | null {
  const item = rec(raw);
  return item
    ? {
        ok: bool(item.ok),
        qos: bool(item.qos),
        controllers: bool(item.controllers),
        eeFrame: bool(item.ee_frame),
        ageS: num(item.age_s),
        fresh: bool(item.fresh) === true,
      }
    : null;
}

function operationAct(raw: unknown): OperationAct | null {
  const item = rec(raw);
  const kind = str(item?.kind, 40);
  const state = item?.state;
  if (!item || !kind) return null;
  return {
    kind,
    terminal: str(item.terminal, 4),
    state: state === "running" || state === "failed" ? state : "done",
    code: str(item.code, 80),
    finishedAt: num(item.finished_at),
  };
}

function phraseMap(raw: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [name, value] of Object.entries(rec(raw) ?? {})) {
    const text = str(value, 80);
    if (text) out[name] = text;
  }
  return out;
}

const ARM_STATUS: readonly ArmStatus[] = [
  "idle",
  "match",
  "changed",
  "foreign",
  "unknown",
];
const ARM_PROBLEMS: readonly ArmProblem[] = ["changed", "foreign", "unknown"];
/** A status the page does not know: nothing is forced (the backend's `unknown`). */
const ARM_STATUS_NOT_KNOWN: ArmStatus = "unknown";

function armController(raw: unknown): ArmController | null {
  const item = rec(raw);
  if (!item) return null;
  if (item.controller === "lab") return { controller: "lab", preset: null };
  if (item.controller === "anyspeedup")
    return { controller: "anyspeedup", preset: str(item.preset, 16) };
  return null;
}

const ARM_CHOICE_STATES: readonly ArmChoiceState[] = [
  "default",
  "chosen",
  "unusable",
  "unreadable",
];

function armChoice(raw: unknown): ArmChoice {
  const item = rec(raw);
  // (an older backend has no choice: the file's default applies)
  const state =
    ARM_CHOICE_STATES.find((entry) => entry === item?.state) ??
    (item ? "unreadable" : "default");
  return {
    state,
    choice: item ? armController(item) : null,
    code: str(item?.code, 80),
  };
}

function armOptions(raw: unknown): ArmOption[] {
  return list(raw).flatMap((entry): ArmOption[] => {
    const item = rec(entry);
    const controller = armController(item);
    if (!item || !controller) return [];
    if (controller.controller === "anyspeedup" && !controller.preset) return [];
    return [
      {
        ...controller,
        isDefault: bool(item.default) === true,
        allowed: bool(item.allowed) === true,
        code: str(item.code, 80),
      },
    ];
  });
}

/** `act.arm` of the stack document; anything that is not a record reads as
 * "not said". A status it does not know reads as `unknown` (nothing is
 * forced), a missing `ramp_ok` as true (an older backend). The select is off
 * unless the backend says it can be used (`can_choose`). */
export function armView(
  raw: unknown,
  known: Known = new Set<string>(),
): ArmView | null {
  const arm = rec(raw);
  if (!arm) return null;
  const status =
    ARM_STATUS.find((entry) => entry === arm.status) ?? ARM_STATUS_NOT_KNOWN;
  const problem = ARM_PROBLEMS.find((entry) => entry === arm.problem) ?? null;
  const suffix = str(arm.suffix, 40);
  const options = armOptions(arm.options);
  return {
    configured: armController(arm.configured),
    enabled: bool(arm.enabled) === true,
    running: armController(arm.running),
    status,
    alpha: num(arm.alpha),
    problem,
    rampOk: bool(arm.ramp_ok) !== false,
    suffix: suffix !== null && /^[A-Za-z0-9._-]+$/.test(suffix) ? suffix : "",
    file: armController(arm.file),
    choice: armChoice(arm.choice),
    options,
    chooseBlockers: blockersOf(arm.choose_blockers, known),
    canChoose: options.length > 0 && bool(arm.can_choose) === true,
  };
}

/** The value of a controller in A's select (`lab`, `anyspeedup:S1`). */
export const armValue = (entry: ArmController): string =>
  entry.controller === "anyspeedup"
    ? `anyspeedup:${entry.preset ?? ""}`
    : "lab";

/** What a pick in A's select asks the backend for: the file's default is
 * asked for as `default` (the choice is cleared, so A follows the file again),
 * any other entry by itself; null when nothing would change (the entry shown
 * already, or one that cannot be chosen). */
export function armPick(
  arm: ArmView,
  value: string,
): { controller: string; preset: string | null } | null {
  const option = arm.options.find((entry) => armValue(entry) === value);
  if (!option || !option.allowed) return null;
  if (arm.configured && armValue(arm.configured) === value) return null;
  if (option.isDefault) return { controller: "default", preset: null };
  return { controller: option.controller, preset: option.preset };
}

/** The controller the facts are about: the one that runs, else the file's. */
export const armSubject = (arm: ArmView): ArmController | null =>
  arm.running ?? arm.configured;

function controlErrors(raw: unknown): ControlError[] {
  return list(rec(raw)?.errors).flatMap((entry) => {
    const item = rec(entry);
    const field = str(item?.field, 60);
    const code = str(item?.code, 60);
    return field && code ? [{ field, code }] : [];
  });
}

/** The control view of the stack document, or null when it has no `act` part
 * (an older backend, or an instance without the actions): the page then shows
 * the passive card alone. `passive` is the S4-0 view of the same document; the
 * marker's release is its. */
export function actView(
  raw: unknown,
  known: Known,
  passive: StackView | null = null,
): ActView | null {
  const doc = rec(raw);
  const act = rec(doc?.act);
  if (!doc || !act) return null;
  const enabled = bool(act.enabled) === true;
  const real = doc.profile === "real" && enabled;
  const terminals = rec(act.terminals);
  const checks = rec(act.checks);
  return {
    enabled,
    real,
    comps: {
      M: comp("M", rec(terminals?.m), known, real),
      A: comp("A", rec(terminals?.a), known, real),
      B: comp("B", rec(terminals?.b), known, real),
      C: comp("C", rec(terminals?.c), known, real),
    },
    marker: markerAct(
      rec(act.marker),
      doc.profile === "real",
      enabled,
      passive,
      known,
    ),
    gripper: gripperAct(rec(act.gripper_test), known, real),
    sequence: sequenceAct(rec(act.sequence), known),
    stopAll: stopAllAct(act, checks, known, doc.profile === "real"),
    fci: fciCheck(checks?.fci),
    server: serverCheck(checks?.c_preflight),
    operation: operationAct(act.operation),
    arm: armView(act.arm, known),
    controlErrors: controlErrors(act.control),
    notices: list(act.notices).flatMap((entry) => {
      const item = rec(entry);
      const code = str(item?.code, 80);
      return code ? [{ code, params: paramsOf(item?.params) }] : [];
    }),
    phrases: { ...phraseMap(doc.phrases), ...phraseMap(act.phrases) },
    sampledAt: num(doc.sampled_at),
  };
}

// -- the phrases (the design record, section 5.2, as the backend names them)

const DEFAULT_PHRASES: Record<string, string> = {
  monitor_start: "start health monitor",
  monitor_stop: "stop health monitor",
  arm_start: "start arm stack",
  arm_stop: "stop arm stack",
  gripper_start: "start gripper stack",
  gripper_stop: "stop gripper stack",
  robot_server_start: "start robot server",
  robot_server_stop: "stop robot server",
  sequence_start: "start arm stack",
  sequence_stop: "stop whole stack",
  gripper_open: "gripper open",
  gripper_close: "gripper close",
  marker_touch: "set marker",
  marker_adopt: "adopt marker",
  marker_clear: "clear marker",
  client_override: "stop robot server with client connected",
};

/** The phrase to type for one named action: the backend's, else the one of
 * the design record. */
export function phraseFor(act: ActView | null, name: string): string {
  return act?.phrases[name] ?? DEFAULT_PHRASES[name] ?? name.replace(/_/g, " ");
}

const NAME_OF: Record<CompId, string> = {
  M: "monitor",
  A: "arm",
  B: "gripper",
  C: "robot_server",
};
/** The phrase for starting or stopping a terminal. */
export function compPhrase(
  act: ActView | null,
  op: "start" | "stop",
  id: CompId,
): string {
  const own = act?.comps[id].confirm[op];
  if (own) return own;
  return phraseFor(act, `${NAME_OF[id]}_${op}`);
}

// -- what a control shows

/** What a button of a terminal says about itself: on, or off with the
 * backend's reasons. */
export interface Control {
  enabled: boolean;
  blockers: Blocker[];
  /** A stop that meets a client on the robot server asks for the override
   * phrase too. */
  needsOverride: boolean;
}

export function startControl(view: CompView): Control {
  return {
    enabled: view.canStart,
    blockers: view.startBlockers,
    needsOverride: false,
  };
}

/** The stop of C is refused while a client is connected, unless the override
 * phrase is sent: the backend says when that is the only thing in the way
 * (`can_stop_with_override`), and then the plain Stop is off and the separate
 * Force stop button sends the phrase. */
export function stopControl(view: CompView): Control {
  const overridable = !view.canStop && view.canStopWithOverride;
  return {
    enabled: view.canStop || overridable,
    blockers: view.stopBlockers,
    needsOverride: overridable,
  };
}

/** The seconds of the marker's wait that are left, counting on from the
 * sample by `sinceSampleS`. Null: no marker, no wait, or nothing to count. */
export function markerRemaining(
  marker: MarkerAct,
  sinceSampleS: number,
): number | null {
  if (marker.state !== "present" || marker.remainingS === null) return null;
  return Math.max(0, marker.remainingS - Math.max(0, sinceSampleS));
}

/** The progress of a starting terminal: how many of its ready lines are seen. */
export function readinessProgress(
  readiness: Readiness | null,
): { seen: number; total: number } | null {
  if (!readiness) return null;
  const total = readiness.seen.length + readiness.missing.length;
  return total === 0 ? null : { seen: readiness.seen.length, total };
}

/** An operation of the page runs now: the buttons that start another wait. */
export const operationRunning = (act: ActView): boolean =>
  act.operation?.state === "running";

/** The check before A is offered while A is not up and nothing else runs; the
 * backend refuses it (in words) when the arm already has a control
 * connection. */
export function canCheckFci(act: ActView): boolean {
  const a = act.comps.A.state;
  return (
    act.real && (a === "idle" || a === "unknown") && !operationRunning(act)
  );
}
/** How a card shows the last result of its check before a start (A's FCI
 * check, the checks before C). */
export interface CheckShown {
  /** `ok` (green), `bad` (red) or `muted` (grey: the last result, no alarm). */
  tone: "ok" | "bad" | "muted";
  /** Say what a start does with an old result: Start whole stack runs the
   * check again itself (stack_act.py `_seq_probe`, `_seq_c_preflight`); the
   * card's own Start refuses until the check is run again (`gate.fci_probe`,
   * `c_preflight`, both required gates). */
  again: boolean;
}

/** Red only for a result that failed and is recent. An old result, passed or
 * not, is the last result in grey with what a start will do (2026-10-22: a
 * passed check shown red as "too old" after a start that succeeded and after a
 * stop was read as an error). A terminal that is up or starting is past the
 * check: its result is history and never red. */
export function checkShown(
  passed: boolean,
  fresh: boolean,
  state: CompState,
): CheckShown {
  if (state === "ready" || state === "starting")
    return { tone: passed && fresh ? "ok" : "muted", again: false };
  if (!fresh) return { tone: "muted", again: true };
  return { tone: passed ? "ok" : "bad", again: false };
}

/** The checks before C need A and B ready. */
export function canCheckServer(act: ActView): boolean {
  return (
    act.real &&
    act.comps.A.state === "ready" &&
    act.comps.B.state === "ready" &&
    !operationRunning(act)
  );
}
/** The stop of the whole stack is offered when the backend says so. A guided
 * START that is running does not hold it back (the way out does not depend on
 * the way in: the backend ends the start and any read-only check first); only a
 * guided STOP already running does (it would be the same request). */
export function canStopSequence(act: ActView): boolean {
  return (
    act.stopAll.canStop &&
    !(act.sequence.kind === "stop" && act.sequence.state === "running")
  );
}
/** Why the start of the whole stack is not offered, when the page can say
 * (the key under `marvel0.ctl.seq.needs_`): another operation runs, A, B and C
 * are all ready already, or A is in a state the chain cannot start from. Null:
 * it is offered, or a sequence that runs says it itself, or the page only
 * shows. */
export type StartNeed = "free" | "all_ready" | "a_unfit";
export function startNeed(act: ActView): StartNeed | null {
  if (!act.real) return null;
  if (operationRunning(act)) return "free";
  if (act.sequence.state === "running") return null;
  if (act.sequence.state === "waiting_confirm") return null;
  if (["A", "B", "C"].every((id) => act.comps[id as CompId].state === "ready"))
    return "all_ready";
  // The chain starts A when it is idle and goes on from one that is ready or
  // starting; a failed, vanished, foreign, stopping or unreadable A is for the
  // person to look at first.
  return ["idle", "ready", "starting"].includes(act.comps.A.state)
    ? null
    : "a_unfit";
}
/** The start of the whole stack is offered while nothing else runs and
 * something of A, B, C is not ready yet: it starts what is not up and skips
 * what is (press it again after a failure). The backend decides the rest and
 * refuses in words. */
export function canStartSequence(act: ActView): boolean {
  return (
    act.real &&
    startNeed(act) === null &&
    act.sequence.state !== "running" &&
    act.sequence.state !== "waiting_confirm"
  );
}

// -- the arm controller on A's card

/** The sentence of each reason rule v3 is refused (the card and the command card). */
export const ARM_PROBLEM_KEY: Record<ArmProblem, string> = {
  changed: "marvel0.ctl.arm.problem_changed",
  foreign: "marvel0.ctl.arm.problem_foreign",
  unknown: "marvel0.ctl.arm.problem_unknown",
};

/** A controller's name, as the card and the select say it. */
export const armName = (entry: ArmController): Say =>
  entry.controller === "anyspeedup"
    ? {
        key: "marvel0.ctl.arm.name_anyspeedup",
        params: { preset: entry.preset ?? "?" },
      }
    : { key: "marvel0.ctl.arm.name_lab" };

/** What the card says of the arm controller, sentence by sentence (the page
 * joins them): what A starts as (chosen on the card, or the control file's
 * default; or that A does not start while a saved choice cannot be used or
 * read, since the backend then refuses A's start instead of falling back to
 * the file's), what A runs, why rule v3 is refused, the alpha it is tied to,
 * and how to change it. */
export function armSays(arm: ArmView): Say[] {
  const name = armName;
  const out: Say[] = [];
  const blocked =
    arm.choice.state === "unusable" || arm.choice.state === "unreadable";
  const file = arm.file ?? arm.configured;
  if (blocked && file)
    out.push({
      key: "marvel0.ctl.arm.configured_blocked",
      params: { file: name(file) },
    });
  else if (arm.configured && !arm.enabled)
    out.push({
      key: "marvel0.ctl.arm.configured_off",
      params: { what: name(arm.configured) },
    });
  else if (arm.configured && arm.choice.state === "chosen" && arm.file)
    out.push({
      key: "marvel0.ctl.arm.configured_chosen",
      params: { what: name(arm.configured), file: name(arm.file) },
    });
  else if (arm.configured)
    out.push({
      key: "marvel0.ctl.arm.configured",
      params: { what: name(arm.configured) },
    });
  if (arm.running)
    out.push({
      key: "marvel0.ctl.arm.running",
      params: { what: name(arm.running) },
    });
  if (arm.problem) out.push({ key: ARM_PROBLEM_KEY[arm.problem] });
  if (arm.alpha !== null)
    out.push({ key: "marvel0.ctl.arm.alpha", params: { alpha: arm.alpha } });
  const anyspeedup =
    arm.running?.controller === "anyspeedup" ||
    (arm.configured?.controller === "anyspeedup" && arm.enabled);
  // No "has not run on the arm yet" line any more: anyspeedup today and S1 ran on the arm on 2026-11-03
  // (MARVEL0-ARM-UNTRIED-SENTENCE).
  if (anyspeedup) out.push({ key: "marvel0.ctl.arm.change" });
  return out;
}
