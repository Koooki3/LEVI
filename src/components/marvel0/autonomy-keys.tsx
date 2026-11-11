"use client";
// The keys of terminal D as small buttons. Each button carries the byte it
// stands for (a badge: `Enter`, `y`, `s` ...), what it does in words, and one
// line under it: that the arm moves, how long until it can be clicked, or why
// it is off. Colour carries state only: no motion is neutral, an arm that moves
// has a warning edge AND a line of words AND an icon, never the colour alone.
//
// Every key is one press (owner decision 2026-11-11): no window, no tick boxes,
// nothing typed. A level B or C key stays off until its 1.5 s delay and the 3 s
// gap after the last key have passed, then one press sends it: the page sends
// the phrase of a level C key itself, the document's own word for word, and
// the codes of every check terminal D and the stack ask for (all of them, as
// the press states them in the line under the button); the backend still
// checks the phrase, the codes, the prompt and the state counter. The line
// under a button names it and says what the press does. The screen D printed
// above its phrase prompt is shown above the keys. A click is a person's
// decision; nothing here sends a key by itself. The one place where a click
// sends more than one key is a one-click sequence (the startup homing o, p, h:
// autonomy-macro.ts): one button, the sentences it stands for written beside
// it; each key still goes through the ordinary key request, only when D shows
// its prompt.
import { useId } from "react";
import { Footprints, TriangleAlert } from "lucide-react";
import { Button, Kbd } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { WordedText } from "./action-parts";
import { Notice } from "./notice";
import {
  ASSIST_KEY_IDS,
  isAssistKey,
  type AssistFact,
  type KeyId,
  type KeyView,
  type RunView,
} from "./autonomy-doc";
import {
  groupBySlot,
  homingKey,
  homingStep,
  keyChecks,
  keyPhrase,
  promptContext,
  requiredAttest,
  takeoverDrift,
  takeoverWaits,
  type KeyVM,
} from "./autonomy-logic";
import { CLICK_MACROS, MACRO_OF_KEY, macroOffered } from "./autonomy-macro";
import type { MacroControl } from "./use-macro";
import type { AutonomyActions } from "./use-autonomy";

/** The label of each key: what it does, in the page's words. */
export const KEY_LABEL: Record<KeyId, string> = {
  execute: "marvel0.autonomy.key.execute",
  execute_variant: "marvel0.autonomy.key.execute_variant",
  inventory_yes: "marvel0.autonomy.key.inventory_yes",
  inventory_no: "marvel0.autonomy.key.inventory_no",
  home_o: "marvel0.autonomy.key.home_o",
  home_p: "marvel0.autonomy.key.home_p",
  home_h: "marvel0.autonomy.key.home_h",
  release_round: "marvel0.autonomy.key.release_round",
  verdict_success: "marvel0.autonomy.key.verdict_success",
  verdict_failure: "marvel0.autonomy.key.verdict_failure",
  verdict_discard: "marvel0.autonomy.key.verdict_discard",
  resume_ask: "marvel0.autonomy.key.resume_ask",
  resume_confirm: "marvel0.autonomy.key.resume_confirm",
  resume_cancel: "marvel0.autonomy.key.resume_cancel",
  assist_x_pos: "marvel0.autonomy.key.assist_x_pos",
  assist_x_neg: "marvel0.autonomy.key.assist_x_neg",
  assist_y_pos: "marvel0.autonomy.key.assist_y_pos",
  assist_y_neg: "marvel0.autonomy.key.assist_y_neg",
  assist_z_pos: "marvel0.autonomy.key.assist_z_pos",
  assist_z_neg: "marvel0.autonomy.key.assist_z_neg",
  assist_yaw_pos: "marvel0.autonomy.key.assist_yaw_pos",
  assist_yaw_neg: "marvel0.autonomy.key.assist_yaw_neg",
  assist_close: "marvel0.autonomy.key.assist_close",
  assist_lift: "marvel0.autonomy.key.assist_lift",
  assist_open: "marvel0.autonomy.key.assist_open",
  assist_handback: "marvel0.autonomy.key.assist_handback",
  assist_abort: "marvel0.autonomy.key.assist_abort",
  quit: "marvel0.autonomy.key.quit",
};

/** The label of a key as shown: `resume_ask` has two sentences, by what D
 * does after the Enter; a document that does not say gets the stricter one
 * (the arm may move at once). */
export function keyLabelKey(key: KeyView): string {
  return key.id === "resume_ask" && key.variant === "confirm_reason"
    ? "marvel0.autonomy.key.resume_ask_confirm"
    : KEY_LABEL[key.id];
}

/** What a key does that its label does not say: the sentences beside it. */
const KEY_HAZARD: Partial<Record<KeyId, string[]>> = {
  execute: ["marvel0.autonomy.hazard.execute"],
  execute_variant: ["marvel0.autonomy.hazard.execute"],
  inventory_yes: ["marvel0.autonomy.hazard.inventory_yes"],
  home_o: ["marvel0.autonomy.hazard.home_o"],
  home_p: ["marvel0.autonomy.hazard.home_p"],
  home_h: ["marvel0.autonomy.hazard.home_h"],
  release_round: ["marvel0.autonomy.hazard.release_round"],
  verdict_success: ["marvel0.autonomy.hazard.verdict"],
  verdict_failure: ["marvel0.autonomy.hazard.verdict"],
  verdict_discard: ["marvel0.autonomy.hazard.discard"],
  resume_ask: ["marvel0.autonomy.hazard.resume_ask"],
  resume_confirm: ["marvel0.autonomy.hazard.resume_confirm"],
};

/** The sentences beside a key. `resume_ask` has two: a wait that asks for
 * a second confirmation (`confirm_reason`: the Enter is step 1 of 2) and one D
 * resumes on at once. The backend says which from the profile's table of
 * waits, which is an inference, so both carry the same level and delay; the
 * line for the first says so, and that a D that resumes at once would move
 * the arm. */
function hazardsOf(key: KeyView): string[] {
  return key.id === "resume_ask" && key.variant === "confirm_reason"
    ? ["marvel0.autonomy.hazard.resume_ask_confirm"]
    : (KEY_HAZARD[key.id] ?? []);
}

const MOTION_KEY: Record<KeyView["motion"], string | null> = {
  none: null,
  arm_moves: "marvel0.autonomy.motion.arm_moves",
  may_move: "marvel0.autonomy.motion.may_move",
};

const seconds = (ms: number): string => (ms / 1000).toFixed(1);

/** The line under a button: the lock, the countdown or the reason it is off. */
function StatusLine({ vm }: { vm: KeyVM }) {
  const { t } = useLocale();
  if (vm.lock === "sending") return <>{t("marvel0.autonomy.lock.sending")}</>;
  if (vm.lock === "sent") return <>{t("marvel0.autonomy.lock.sent")}</>;
  if (vm.lock === "taken") return <>{t("marvel0.autonomy.lock.taken")}</>;
  if (vm.lock === "unseen") return <>{t("marvel0.autonomy.lock.unseen")}</>;
  if (vm.mode === "wait")
    return <>{t("marvel0.autonomy.wait").replace("{s}", seconds(vm.waitMs))}</>;
  if (vm.mode === "off" && vm.why) return <WordedText worded={vm.why} />;
  return null;
}

export function KeyButton({
  vm,
  onPress,
  label,
  badge,
  hazards = [],
  action,
}: {
  vm: KeyVM;
  onPress: (key: KeyView) => void;
  /** The words of the button when they are not the key's own (a sequence). */
  label?: string;
  /** What the badge shows when it is not the key's byte (`o p h`). */
  badge?: string;
  /** Sentences shown beside the button, always (what a click stands for). */
  hazards?: string[];
  /** `data-action` when it is not the key's id (a sequence). */
  action?: string;
}) {
  const { t } = useLocale();
  const id = useId();
  const { key } = vm;
  const motion = MOTION_KEY[key.motion];
  const clickable = vm.mode === "ready";
  return (
    <div
      className="rg-akey"
      data-action={action ?? key.id}
      data-mode={vm.mode}
      data-lock={vm.lock ?? undefined}
      data-motion={key.motion}
      data-slot={key.slot}
      data-level={key.level}
    >
      <Button
        size="lg"
        variant="secondary"
        className={`rg-akey__btn${key.motion === "none" ? "" : " rg-akey__btn--moves"}`}
        disabled={!clickable}
        loading={vm.lock === "sending"}
        aria-describedby={id}
        data-action={action ?? key.id}
        onClick={() => onPress(key)}
        // One click is one key: a held Enter repeats `click` on a focused
        // button, and a takeover key must never repeat by itself.
        onKeyDown={(event) => {
          if (event.repeat) event.preventDefault();
        }}
      >
        <Kbd>{badge ?? key.byte}</Kbd>
        <span className="rg-akey__label">{label ?? t(keyLabelKey(key))}</span>
      </Button>
      {hazards.map((hazard) => (
        // Beside the button, not in a window: the click is the confirmation,
        // and these are the sentences it confirms.
        <p
          key={hazard}
          className="rg-akey__hazard"
          data-testid={`marvel0-autonomy-hazard-${action ?? key.id}`}
        >
          {hazard}
        </p>
      ))}
      <p id={id} className="rg-akey__note">
        {motion && (
          <span
            className="rg-akey__moves"
            data-testid={`marvel0-autonomy-moves-${key.id}`}
          >
            <TriangleAlert size={13} aria-hidden="true" />
            {t(motion)}
          </span>
        )}
        <span className="rg-akey__state" role="status">
          <StatusLine vm={vm} />
        </span>
      </p>
      {/* A key whose sentences the caller writes beside it (the release, the
          start, a sequence) already says what its press states. */}
      {hazards.length === 0 && action === undefined && (
        <PressLine keyView={key} label={t(keyLabelKey(key))} />
      )}
    </div>
  );
}

/** The line under a key that moves the arm or asks for checks: what one press
 * of it does and states. A key with nothing to say (a level A key) has none. */
function PressLine({ keyView, label }: { keyView: KeyView; label: string }) {
  const { t } = useLocale();
  const hazards = hazardsOf(keyView).map((hazard) => t(hazard));
  const checks = keyChecks(keyView.id).map((check) => t(check.label));
  if (hazards.length === 0 && checks.length === 0) return null;
  return (
    <div
      className="rg-presswarn"
      data-testid={`marvel0-autonomy-press-${keyView.id}`}
    >
      {hazards.map((hazard, index) => (
        <p key={index} className="rg-warn">
          {hazard}
        </p>
      ))}
      {checks.length > 0 && (
        <p
          className="rg-warn"
          data-testid={`marvel0-autonomy-press-${keyView.id}-states`}
        >
          {t("marvel0.ctl.press.states")
            .replace("{button}", label)
            .replace("{checks}", checks.join("; "))}
        </p>
      )}
    </div>
  );
}

/** The three homing confirmations in order, so that the person sees where in
 * the three they are: each is its own press. */
function HomingSteps({ step }: { step: 1 | 2 | 3 }) {
  const { t } = useLocale();
  return (
    <ol
      className="rg-ahome"
      data-testid="marvel0-autonomy-homing"
      data-step={step}
    >
      {([1, 2, 3] as const).map((n) => (
        <li
          key={n}
          aria-current={n === step ? "step" : undefined}
          data-done={n < step || undefined}
        >
          {t(homingKey(n))}
        </li>
      ))}
    </ol>
  );
}

/** The takeover (GRASP_ASSIST): one button per key, grouped as an operator thinks
 * of them (three axes, the gripper, then the two ways out). A click is one key
 * of terminal D, sent at once: no window, no ticks, no repeat. What the line
 * says (the measured opening, the last holding fact) is shown beside them. */
const TAKEOVER_ROWS: ReadonlyArray<{ title: string; keys: readonly KeyId[] }> =
  [
    {
      title: "marvel0.autonomy.takeover.move",
      keys: ASSIST_KEY_IDS.slice(0, 6),
    },
    {
      title: "marvel0.autonomy.takeover.yaw",
      keys: ASSIST_KEY_IDS.slice(6, 8),
    },
    {
      title: "marvel0.autonomy.takeover.gripper",
      keys: ASSIST_KEY_IDS.slice(8, 11),
    },
    {
      title: "marvel0.autonomy.takeover.exit",
      keys: ASSIST_KEY_IDS.slice(11),
    },
  ];

const ASSIST_FACT_LABEL: Record<AssistFact, string> = {
  holding_candidate: "marvel0.autonomy.takeover.fact.holding_candidate",
  holding_verified: "marvel0.autonomy.takeover.fact.holding_verified",
  empty: "marvel0.autonomy.takeover.fact.empty",
  open: "marvel0.autonomy.takeover.fact.open",
  unknown: "marvel0.autonomy.takeover.fact.unknown",
  refused: "marvel0.autonomy.takeover.fact.refused",
  unreadable: "marvel0.autonomy.takeover.fact.unreadable",
};

function TakeoverReadings({ run }: { run: RunView }) {
  const { t } = useLocale();
  const take = run.takeover;
  if (!take) return null;
  const fact = t(
    take.fact
      ? ASSIST_FACT_LABEL[take.fact]
      : "marvel0.autonomy.takeover.fact.none",
  );
  return (
    <dl
      className="rg-atake__facts"
      data-testid="marvel0-autonomy-takeover-facts"
    >
      <div>
        <dt>{t("marvel0.autonomy.takeover.opening")}</dt>
        <dd data-testid="marvel0-autonomy-takeover-opening">
          {take.opening === null ? "-" : take.opening.toFixed(3)}
        </dd>
      </div>
      <div>
        <dt>{t("marvel0.autonomy.takeover.fact")}</dt>
        <dd
          data-testid="marvel0-autonomy-takeover-fact"
          data-fact={take.fact ?? "none"}
        >
          {fact}
        </dd>
      </div>
      <div>
        <dt>{t("marvel0.autonomy.takeover.used")}</dt>
        <dd>
          {take.steps ?? "-"}/{take.maxSteps ?? "-"}
        </dd>
      </div>
    </dl>
  );
}

export function TakeoverBlock({
  run,
  vms,
  onPress,
}: {
  run: RunView;
  vms: KeyVM[];
  onPress: (key: KeyView) => void;
}) {
  const { t } = useLocale();
  const byId = new Map(vms.map((vm) => [vm.key.id, vm]));
  return (
    <div
      className="rg-akeys rg-atake"
      data-testid="marvel0-autonomy-takeover"
      data-state={run.state.id}
    >
      <h4 className="rg-marker__title">
        {t("marvel0.autonomy.takeover.title")}
      </h4>
      <p
        className="rg-atake__estop"
        data-testid="marvel0-autonomy-takeover-estop"
      >
        <TriangleAlert size={14} aria-hidden="true" />
        {t("marvel0.autonomy.takeover.estop")}
      </p>
      {takeoverDrift(run) ? (
        <Notice
          tone="warning"
          role="status"
          testId="marvel0-autonomy-takeover-drift"
        >
          {t("marvel0.autonomy.takeover.drift")}
        </Notice>
      ) : (
        <p className="rg-muted">{t("marvel0.autonomy.takeover.once")}</p>
      )}
      <TakeoverReadings run={run} />
      {TAKEOVER_ROWS.map((row) => {
        const shown = row.keys.flatMap((id) => {
          const vm = byId.get(id);
          return vm ? [vm] : [];
        });
        if (shown.length === 0) return null;
        return (
          <div key={row.title} className="rg-atake__row">
            <p className="rg-akeys__second">{t(row.title)}</p>
            <div className="rg-akeys__cols rg-akeys__cols--two rg-atake__keys">
              {shown.map((vm) => (
                <KeyButton key={vm.key.id} vm={vm} onPress={onPress} />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** The words of a sequence's button (literal keys: the catalogue test reads them). */
const MACRO_TEXT: Record<
  (typeof CLICK_MACROS)[number],
  { label: string; hazard: string }
> = {
  home: {
    label: "marvel0.autonomy.macro.home.label",
    hazard: "marvel0.autonomy.macro.home.hazard",
  },
  inventory: {
    label: "marvel0.autonomy.macro.inventory.label",
    hazard: "marvel0.autonomy.macro.inventory.hazard",
  },
};

/** The badge of a sequence's button: the keys it sends, in order. */
const MACRO_BADGE: Record<(typeof CLICK_MACROS)[number], string> = {
  home: "o p h",
  inventory: "y Enter",
};

/** The keys offered now, in two groups: the first step, and the step after it,
 * which sits apart so that one hand cannot press both in the same place. */
export function KeysBlock({
  run,
  vms,
  onPress,
  macro,
}: {
  run: RunView;
  vms: KeyVM[];
  onPress: (key: KeyView) => void;
  /** The one-click sequences: their keys are one button each, not three. */
  macro: MacroControl;
}) {
  const { t } = useLocale();
  // The keys a sequence stands for are not shown one by one: one button is one
  // decision. While a sequence is under way none of them is shown at all.
  const offered = macroOffered(run);
  const entry =
    offered === null
      ? null
      : (vms.find((vm) => MACRO_OF_KEY[vm.key.id] === offered) ?? null);
  // (and, while the sequence that answers D's start prompt runs, not that key
  // either: it is being sent)
  const single = vms.filter(
    (vm) =>
      !(vm.key.id in MACRO_OF_KEY) &&
      !(vm.key.id === "execute" && macro.active?.id === "start"),
  );
  const groups = groupBySlot(single.map((vm) => vm.key));
  const byId = new Map(single.map((vm) => [vm.key.id, vm]));
  const render = (keys: KeyView[]) =>
    keys.map((key) => (
      <KeyButton
        key={key.id}
        vm={byId.get(key.id)!}
        onPress={onPress}
        hazards={
          // One click, no window: what it stands for is written beside it.
          key.id === "release_round"
            ? [
                t("marvel0.autonomy.hazard.release_round"),
                t("marvel0.autonomy.release.inline"),
              ]
            : key.id === "execute"
              ? [
                  t("marvel0.autonomy.hazard.execute"),
                  t("marvel0.autonomy.execute.inline"),
                ]
              : []
        }
      />
    ));
  const step = homingStep(run.state.id);
  const context = vms.some(
    (vm) => vm.key.id === "execute" || vm.key.id === "execute_variant",
  )
    ? promptContext(run)
    : [];
  if (vms.length === 0) return null;
  const macroButton =
    offered !== null && entry !== null && macro.active === null ? (
      <KeyButton
        vm={entry}
        onPress={() => macro.start(offered)}
        action={`macro_${offered}`}
        badge={MACRO_BADGE[offered]}
        label={t(MACRO_TEXT[offered].label)}
        hazards={[t(MACRO_TEXT[offered].hazard)]}
      />
    ) : null;
  if (
    (takeoverWaits(run) || takeoverDrift(run)) &&
    vms.every((vm) => isAssistKey(vm.key.id))
  )
    return <TakeoverBlock run={run} vms={vms} onPress={onPress} />;
  return (
    <div
      className="rg-akeys"
      data-testid="marvel0-autonomy-keys"
      data-state={run.state.id}
    >
      <h4 className="rg-marker__title">{t("marvel0.autonomy.keys.title")}</h4>
      {context.length > 0 && (
        // What D printed above the phrase prompt (the reviewed summary, the
        // logs of an earlier policy switch that did not end cleanly) is what
        // the person presses Execute on.
        <>
          <p className="rg-muted">{t("marvel0.autonomy.confirm.screen")}</p>
          <pre
            className="rg-acontext"
            data-testid="marvel0-autonomy-key-context"
            lang={run.profile?.consoleLang ?? undefined}
          >
            {context.join("\n")}
          </pre>
        </>
      )}
      {step !== 0 && <HomingSteps step={step} />}
      {macroButton}
      <div
        className={`rg-akeys__cols${groups.first.length > 0 && groups.second.length > 0 ? " rg-akeys__cols--two" : ""}`}
      >
        {groups.first.length > 0 && (
          <div className="rg-akeys__col" data-slot="first">
            {render(groups.first)}
          </div>
        )}
        {groups.second.length > 0 && (
          <div
            className="rg-akeys__col rg-akeys__col--second"
            data-slot="second"
          >
            <p className="rg-akeys__second">
              <Footprints size={14} aria-hidden="true" />
              {t("marvel0.autonomy.keys.second")}
            </p>
            {render(groups.second)}
          </div>
        )}
      </div>
    </div>
  );
}

/** Sends a key with one press, in the state the page is looking at: the phrase
 * of a level C key (the document's, word for word), and the codes of every
 * check of the key. `pressKey` still refuses a key whose prompt is not the one
 * the page sees. */
export function useKeyPress(
  run: RunView | null,
  actions: AutonomyActions,
): { press: (key: KeyView) => void } {
  const press = (key: KeyView) => {
    if (!run) return;
    actions.clear();
    // One press for every key. The level B delay and gap still hold a key back
    // (`keyVM`); a key with no phrase and no checks (level A, the takeover keys)
    // sends neither.
    void actions.pressKey(
      key,
      run,
      keyPhrase(key) ?? undefined,
      requiredAttest(key.id),
    );
  };
  return { press };
}
