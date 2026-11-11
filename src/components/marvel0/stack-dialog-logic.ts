// What each press of the arm stack's start and stop buttons says and sends:
// the fixed sentence about the physical e-stop, the hazard lines of the
// action, the statements one press makes (the backend's attest codes, all sent
// true with the press) and the confirmation phrase the page sends itself.
// There is no window, no tick box and no typed phrase (owner decision
// 2026-11-11); the override of a stop of C with a client connected is its own
// "Force stop" button, which sends the override phrase itself. Pure: the
// press line (stack-press.tsx) prints this and the action sends nothing the
// spec does not name.
//
// The hazard lines are the page's own words about what the action does to the
// machine; none of them has been checked on the real machine yet (starting
// and stopping from the page is new).
import type { Say } from "./marvel0-logic";
import {
  armName,
  compPhrase,
  phraseFor,
  stopControl,
  type ActView,
  type ArmController,
  type CompId,
} from "./stack-act-logic";
import type { GripperAction, MarkerOp } from "./stack-api";

export type DialogKind =
  | { kind: "start"; comp: CompId }
  | { kind: "stop"; comp: CompId }
  | { kind: "marker"; op: MarkerOp }
  | { kind: "gripper"; action: GripperAction }
  | { kind: "sequence" }
  | { kind: "sequence_stop" };

export interface Attest {
  /** The key sent in `attest`. */
  code: string;
  label: Say;
}

export interface DialogSpec {
  intro: Say | null;
  /** Lines about what the action does to the machine, most important first. */
  hazards: Say[];
  /** A hand on the physical e-stop, and the gates' honest limits. */
  estop: boolean;
  /** The statements one press makes, each sent as a true attest code. */
  attest: Attest[];
  /** The confirmation phrase of the backend's catalogue. The page sends it
   * with the press; nobody types it. */
  phrase: string;
  /** The phrase that overrides the client rule of a stop of C, and whether
   * the stop is blocked by that rule now. The "Force stop" button sends it:
   * it cuts a client off. */
  override: { phrase: string; now: boolean } | null;
  /** The arm controller the line names for A (A's start and the whole
   * stack's; null for every other press, or when the backend names none). It
   * is sent with the start: the backend starts A only as that one and refuses
   * (`arm_choice_changed`) when it would now start another. */
  arm: ArmController | null;
}

const k = (key: string, params?: Record<string, string | number | Say>): Say =>
  params ? { key, params } : { key };

/** The hazard lines of starting or stopping a terminal. */
const START_HAZARD: Record<CompId, string[]> = {
  M: [],
  A: ["marvel0.ctl.hazard.start_A"],
  B: ["marvel0.ctl.hazard.start_B"],
  C: ["marvel0.ctl.hazard.start_C_sag", "marvel0.ctl.hazard.start_C_port"],
};
const STOP_HAZARD: Record<CompId, string[]> = {
  M: ["marvel0.ctl.hazard.stop_M"],
  A: ["marvel0.ctl.hazard.stop_A"],
  B: ["marvel0.ctl.hazard.stop_B"],
  C: ["marvel0.ctl.hazard.stop_C"],
};

const attestOf = (keys: string[]): Attest[] =>
  keys.map((code) => ({ code, label: k(`marvel0.ctl.attest.${code}`) }));

/** The arm controller the line beside a button that starts A names: the one the page would
 * start A as now (`act.arm.configured`). The hazard line and the request both
 * take it from here, so what is sent is what was read. */
const namedArm = (act: ActView | null): ArmController | null =>
  act?.arm?.configured ?? null;

/** The hazard lines of starting a terminal, with the arm controller A is
 * started as right after A's own line (it can be chosen on A's card, so the
 * line beside the button that starts A says which one). */
function startHazards(ids: CompId[], act: ActView | null): Say[] {
  const arm = namedArm(act);
  return ids.flatMap((id) => [
    ...START_HAZARD[id].map((key) => k(key)),
    ...(id === "A" && arm
      ? [k("marvel0.ctl.hazard.arm_controller", { what: armName(arm) })]
      : []),
  ]);
}

/** The checks of the whole stack's start: those of A, B and C, each once, in
 * the order the terminals come up (the backend names them per terminal). */
export function sequenceAttest(act: ActView | null): string[] {
  const keys = (["A", "B", "C"] as const).flatMap(
    (id) => act?.comps[id].attest ?? [],
  );
  return [...new Set(keys)];
}

export function dialogSpec(want: DialogKind, act: ActView | null): DialogSpec {
  switch (want.kind) {
    case "start":
      return {
        intro: null,
        hazards: startHazards([want.comp], act),
        estop: want.comp !== "M",
        attest: attestOf(act?.comps[want.comp].attest ?? []),
        phrase: compPhrase(act, "start", want.comp),
        override: null,
        arm: want.comp === "A" ? namedArm(act) : null,
      };
    case "stop": {
      const comp = act?.comps[want.comp];
      const overridden = comp?.override ?? null;
      return {
        intro: k("marvel0.ctl.dialog.stop_intro"),
        hazards: STOP_HAZARD[want.comp].map((key) => k(key)),
        estop: want.comp !== "M",
        attest: [],
        phrase: compPhrase(act, "stop", want.comp),
        override: overridden
          ? {
              phrase: overridden,
              now: comp ? stopControl(comp).needsOverride : false,
            }
          : null,
        arm: null,
      };
    }
    case "gripper":
      return {
        intro: k("marvel0.ctl.dialog.gripper_intro"),
        hazards: [k("marvel0.ctl.hazard.gripper")],
        estop: true,
        attest: attestOf(act?.gripper.attest ?? []),
        phrase: phraseFor(act, `gripper_${want.action}`),
        override: null,
        arm: null,
      };
    case "marker": {
      const name = {
        touch: "marker_touch",
        adopt: "marker_adopt",
        release: "marker_clear",
      }[want.op];
      return {
        intro: k(`marvel0.ctl.dialog.marker_${want.op}_intro`),
        hazards: [],
        estop: false,
        attest: [],
        phrase: phraseFor(act, name),
        override: null,
        arm: null,
      };
    }
    case "sequence":
      // One press for the whole chain: the hazard sentences and the checks
      // of A, B and C, all of them, because nothing asks again between the
      // steps (unless the person asks for the pause).
      return {
        intro: k("marvel0.ctl.dialog.sequence_intro"),
        hazards: [
          k("marvel0.ctl.hazard.sequence_through"),
          ...startHazards(["A", "B", "C"], act),
        ],
        estop: true,
        attest: attestOf(sequenceAttest(act)),
        phrase: phraseFor(act, "sequence_start"),
        override: null,
        arm: namedArm(act),
      };
    case "sequence_stop":
      return {
        intro: k("marvel0.ctl.dialog.stop_all_intro"),
        hazards: [
          k("marvel0.ctl.hazard.stop_all_order"),
          k("marvel0.ctl.hazard.stop_all_arm"),
          k("marvel0.ctl.hazard.stop_all_client"),
        ],
        estop: true,
        attest: [],
        phrase: phraseFor(act, "sequence_stop"),
        override: null,
        arm: null,
      };
  }
}

/** The `attest` object of a request: every statement of the spec, true. */
export const attestBody = (spec: DialogSpec): Record<string, boolean> =>
  Object.fromEntries(spec.attest.map((a) => [a.code, true]));
