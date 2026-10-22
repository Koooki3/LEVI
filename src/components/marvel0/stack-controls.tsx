"use client";
// The controls inside the card of one terminal (M, A, B, C): its state in
// words, why it is in that state, the ready lines seen and still missing while
// it starts, a Start and a Stop button each with the backend's own reason
// beside it when it is off, and the terminal's extras (A's FCI check, the
// checks before C, B's gripper test). What each shows is decided in
// stack-act-logic.ts; a click sends the action through the caller's `press`
// (owner decision 2026-11-11: no window, no tick boxes, nothing typed; a line
// beside the button names it and says what the press does). A stop of C with a
// client connected is a separate "Force stop" button that sends the override
// phrase itself.
import {
  Check,
  CircleDashed,
  Hand,
  Lock,
  MoveHorizontal,
  Play,
  ShieldCheck,
  Square,
} from "lucide-react";
import { Button, Progress } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { RefusedBlock, WordedText } from "./action-parts";
import { stopping, wordOf } from "./ctl-text";
import { useNow } from "./live-age";
import { Notice } from "./notice";
import { sayText } from "./marvel0-say";
import {
  canCheckFci,
  canCheckServer,
  checkShown,
  gripperOutcome,
  operationRunning,
  phraseFor,
  readinessProgress,
  startControl,
  stopControl,
  type ActView,
  type CheckShown,
  type CompId,
  type CompState,
  type CompView,
  type Control,
  type GripperLast,
} from "./stack-act-logic";
import { dialogSpec, type DialogKind } from "./stack-dialog-logic";
import { PressNote, PressRefusal } from "./stack-press";
import { deskStepsAt } from "./stack-sequence-logic";
import { workKey, type StackActions } from "./use-stack-actions";

/** The stops of the terminals the arm depends on (A holds the arm link, C
 * drives the arm) are outlined in the danger colour and say what is left
 * behind in the label. HOLD is the only solid danger button of the page. */
/** The terminal's name, in the accessible name of its Start and Stop. */
const TERMINAL_NAME: Record<CompId, string> = {
  M: "marvel0.ctl.name.M",
  A: "marvel0.ctl.name.A",
  B: "marvel0.ctl.name.B",
  C: "marvel0.ctl.name.C",
};
const DANGEROUS_STOP = {
  A: "marvel0.ctl.btn.stop_A",
  C: "marvel0.ctl.btn.stop_C",
};

export interface ControlProps {
  comp: CompView;
  act: ActView;
  actions: StackActions;
  /** Epoch milliseconds of the read behind `act` (the waited seconds count
   * on from it). */
  lastOk: number | null;
  /** Sends one action; `override` only from the Force stop button. */
  press: (want: DialogKind, input?: { override?: string }) => void;
  /** The guided start waits for the person to start this terminal. */
  next: boolean;
}

/** A stop note says what happened. The one that is a warning (C stopped and
 * the arm is still held) is in the warning colour; the others are plain. */
const STOP_NOTE_CLASS: Record<string, string> = {
  "c.stop_arm_still_held": "rg-warn",
};

/** What is left for the person in Franka Desk after the stack stopped. Said
 * once on the page (`deskStepsAt` decides where), always in this style. */
export function DeskSteps() {
  const { t } = useLocale();
  return (
    <Notice tone="warning" role="status" testId="marvel0-desk-steps">
      {t("marvel0.ctl.desk_steps")}
    </Notice>
  );
}

/** Whether the state explains by itself why a button is off. */
const SELF_EXPLAINING: readonly CompState[] = ["ready", "starting", "stopping"];
/** The states in which there is something of this page's to stop (or that it
 * cannot stop, for a reason worth saying). */
const STOPPABLE: readonly CompState[] = [
  "starting",
  "ready",
  "failed",
  "dead",
  "stopping",
  "foreign_running",
];

export function Reasons({
  label,
  control,
  testId,
  quiet = false,
}: {
  label: string;
  control: Control;
  testId: string;
  /** The state already says why the button is off. */
  quiet?: boolean;
}) {
  const { t } = useLocale();
  if (control.enabled || quiet) return null;
  const shown = stopping(control.blockers);
  // The first reason is the one to act on (the backend lists them in the
  // order things come up); the others are one click away, not off the page.
  const [first, ...rest] = shown;
  const item = (blocker: (typeof shown)[number]) => (
    <li key={blocker.code} data-code={blocker.code}>
      <WordedText worded={blocker.worded} />
    </li>
  );
  return (
    <div className="rg-block" data-testid={testId}>
      <span className="rg-block__label">
        <Lock size={12} aria-hidden="true" />
        {t(label)}
      </span>
      {!first ? (
        <span> {t("marvel0.ctl.no_reason")}</span>
      ) : (
        <>
          <ul className="rg-block__list">{item(first)}</ul>
          {rest.length > 0 && (
            <details className="rg-block__more">
              <summary>
                {t("marvel0.ctl.off.more").replace("{n}", String(rest.length))}
              </summary>
              <ul className="rg-block__list">{rest.map(item)}</ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}

/** The ready lines of a starting terminal: how many are seen, which, and how
 * long the start has been waiting. */
function Readiness({
  comp,
  lastOk,
}: {
  comp: CompView;
  lastOk: number | null;
}) {
  const { t } = useLocale();
  const now = useNow();
  const progress = readinessProgress(comp.readiness);
  const r = comp.readiness;
  if (!r || !progress) return null;
  const waited =
    r.waitedS === null
      ? null
      : r.waitedS +
        (comp.state === "starting" && lastOk
          ? Math.max(0, now - lastOk) / 1000
          : 0);
  const lines = (
    <ul className="rg-ready__lines">
      {r.seen.map((line) => (
        <li
          key={`s-${line.key}`}
          className="rg-ready__seen"
          data-key={line.key}
        >
          <Check size={14} aria-hidden="true" />
          <span className="ds-sr-only">{t("marvel0.ctl.ready.seen")}</span>
          <WordedText worded={line.worded} />
        </li>
      ))}
      {r.missing.map((line) => (
        <li
          key={`m-${line.key}`}
          className="rg-ready__missing"
          data-key={line.key}
        >
          <CircleDashed size={14} aria-hidden="true" />
          <span className="ds-sr-only">{t("marvel0.ctl.ready.missing")}</span>
          <WordedText worded={line.worded} />
        </li>
      ))}
    </ul>
  );
  const label = sayText(
    {
      key: "marvel0.ctl.ready.progress",
      params: { seen: progress.seen, total: progress.total },
    },
    t,
  );
  // A terminal that is ready keeps its evidence one click away; one that is
  // starting or failed shows it, with the wait so far.
  if (comp.state === "ready")
    return (
      <details className="rg-ready" data-testid={`marvel0-ready-${comp.id}`}>
        <summary>{label}</summary>
        {lines}
      </details>
    );
  return (
    <div className="rg-ready" data-testid={`marvel0-ready-${comp.id}`}>
      <Progress value={progress.seen} max={progress.total} label={label} />
      {lines}
      {waited !== null && comp.state === "starting" && (
        <p className="rg-muted" data-testid={`marvel0-waited-${comp.id}`}>
          {sayText(
            r.timeoutS === null
              ? {
                  key: "marvel0.ctl.ready.waited",
                  params: { s: Math.floor(waited) },
                }
              : {
                  key: "marvel0.ctl.ready.waited_of",
                  params: {
                    s: Math.floor(waited),
                    max: Math.round(r.timeoutS),
                  },
                },
            t,
          )}
        </p>
      )}
    </div>
  );
}

const CHECK_CLASS: Record<CheckShown["tone"], string> = {
  ok: "rg-ok",
  bad: "rg-bad",
  muted: "rg-muted",
};

/** What A's FCI check last found. */
function FciLine({ act, state }: { act: ActView; state: CompState }) {
  const { t } = useLocale();
  const fci = act.fci;
  if (!fci)
    return <p className="rg-muted">{t("marvel0.ctl.check.fci_none")}</p>;
  const open = fci.state === "open";
  const key = `marvel0.ctl.check.fci_${open ? "open" : fci.state === "closed" ? "closed" : "unreachable"}`;
  const shown = checkShown(open, fci.fresh, state);
  return (
    <p
      className={CHECK_CLASS[shown.tone]}
      data-testid="marvel0-check-fci"
      data-state={fci.state}
      data-fresh={String(fci.fresh)}
      data-tone={shown.tone}
    >
      {sayText({ key, params: { ago: { ago: fci.ageS } } }, t)}
      {shown.again && <> {t("marvel0.ctl.check.fci_again")}</>}
    </p>
  );
}

/** What the checks before C last found: each of the three, passed or not. */
function ServerLine({ act, state }: { act: ActView; state: CompState }) {
  const { t } = useLocale();
  const check = act.server;
  if (!check)
    return <p className="rg-muted">{t("marvel0.ctl.check.c_none")}</p>;
  const rows: Array<[string, boolean | null]> = [
    ["qos", check.qos],
    ["controllers", check.controllers],
    ["ee_frame", check.eeFrame],
  ];
  const shown = checkShown(check.ok === true, check.fresh, state);
  return (
    <div data-testid="marvel0-check-c" data-ok={String(check.ok)}>
      <p className={CHECK_CLASS[shown.tone]} data-tone={shown.tone}>
        {sayText(
          {
            key: check.ok
              ? "marvel0.ctl.check.c_passed"
              : "marvel0.ctl.check.c_failed",
            params: { ago: { ago: check.ageS } },
          },
          t,
        )}
        {shown.again && <> {t("marvel0.ctl.check.c_again")}</>}
      </p>
      <ul className="rg-notes">
        {rows.map(([name, ok]) => (
          <li key={name} data-ok={String(ok)}>
            {wordOf(t, "marvel0.ctl.check.c_", name)}:{" "}
            {t(
              ok === true
                ? "marvel0.stack.check.pass"
                : ok === false
                  ? "marvel0.stack.check.fail"
                  : "marvel0.stack.check.unknown",
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function GripperLastLine({ last }: { last: GripperLast | null }) {
  const { t } = useLocale();
  if (!last) return <p className="rg-muted">{t("marvel0.ctl.gripper.none")}</p>;
  const what =
    last.action === "close"
      ? "close"
      : last.action === "open"
        ? "open"
        : "position";
  const outcome = gripperOutcome(last);
  const age =
    last.at === null ? null : Math.max(0, Date.now() / 1000 - last.at);
  return (
    <p
      className={outcome === "reached" ? "rg-ok" : "rg-bad"}
      data-testid="marvel0-gripper-last"
      data-outcome={outcome}
      data-code={last.code ?? undefined}
    >
      {sayText(
        {
          key: `marvel0.ctl.gripper.last_${what}_${outcome}`,
          params: { ago: { ago: age } },
        },
        t,
      )}
      {outcome === "failed" && last.code && (
        <> {wordOf(t, "marvel0.ctl.gripper.code.", last.code)}</>
      )}
    </p>
  );
}

export function CompControls({
  comp,
  act,
  actions,
  lastOk,
  press,
  next,
}: ControlProps) {
  const { t } = useLocale();
  const start = startControl(comp);
  const stop = stopControl(comp);
  const free =
    actions.working === null && !actions.locked && !operationRunning(act);
  const startKey = workKey({ kind: "start", comp: comp.id });
  const stopKey = workKey({ kind: "stop", comp: comp.id });
  const showStop = STOPPABLE.includes(comp.state) || stop.enabled;
  // The stop of C is blocked by a client on the robot server, which only the
  // override phrase lifts: the plain Stop is off and Force stop is offered.
  const forcePhrase = stop.needsOverride
    ? dialogSpec({ kind: "stop", comp: comp.id }, act).override?.phrase
    : undefined;
  const refusedHere =
    actions.refused &&
    /^(start|stop|preflight):/.test(actions.refused.key) &&
    actions.refused.key.endsWith(`:${comp.id}`)
      ? actions.refused
      : null;
  return (
    <div
      className="rg-comp"
      data-testid={`marvel0-comp-${comp.id}`}
      data-state={comp.state}
      data-next={next || undefined}
    >
      {comp.reason && (
        <p
          className="rg-comp__reason"
          data-testid={`marvel0-reason-${comp.id}`}
        >
          <WordedText worded={comp.reason} />
        </p>
      )}
      {comp.failure && (comp.state === "failed" || comp.state === "dead") && (
        <p
          className="rg-bad"
          role="status"
          data-testid={`marvel0-failure-${comp.id}`}
        >
          <WordedText worded={comp.failure} />
        </p>
      )}
      {comp.readiness &&
        (comp.state === "starting" ||
          comp.state === "failed" ||
          comp.readiness.seen.length > 0) && (
          <Readiness comp={comp} lastOk={lastOk} />
        )}
      <div className="rg-comp__buttons">
        <Button
          variant="primary"
          icon={Play}
          size="md"
          loading={actions.working === startKey}
          disabled={!start.enabled || !free}
          data-next={next || undefined}
          aria-label={`${t("marvel0.ctl.btn.start")} · ${t(TERMINAL_NAME[comp.id])}`}
          onClick={() => press({ kind: "start", comp: comp.id })}
        >
          {t("marvel0.ctl.btn.start")}
        </Button>
        {showStop && (
          <Button
            variant="secondary"
            icon={Square}
            size="md"
            className={
              comp.id in DANGEROUS_STOP ? "rg-btn--danger-outline" : undefined
            }
            loading={actions.working === stopKey && !forcePhrase}
            disabled={!stop.enabled || !free || stop.needsOverride}
            aria-label={`${t(
              comp.id === "A" || comp.id === "C"
                ? DANGEROUS_STOP[comp.id]
                : "marvel0.ctl.btn.stop",
            )} · ${t(TERMINAL_NAME[comp.id])}`}
            onClick={() => press({ kind: "stop", comp: comp.id })}
          >
            {t(
              comp.id === "A" || comp.id === "C"
                ? DANGEROUS_STOP[comp.id]
                : "marvel0.ctl.btn.stop",
            )}
          </Button>
        )}
        {showStop && forcePhrase && (
          <Button
            variant="secondary"
            icon={Square}
            size="md"
            className="rg-btn--danger-outline"
            data-testid={`marvel0-force-stop-${comp.id}`}
            loading={actions.working === stopKey}
            disabled={!free}
            onClick={() =>
              press({ kind: "stop", comp: comp.id }, { override: forcePhrase })
            }
          >
            {t("marvel0.ctl.btn.force_stop")}
          </Button>
        )}
        {comp.id === "A" && (
          <Button
            variant="secondary"
            icon={ShieldCheck}
            size="md"
            loading={
              actions.working === workKey({ kind: "preflight", comp: "A" })
            }
            disabled={!canCheckFci(act) || !free}
            onClick={() => void actions.check("A")}
          >
            {t("marvel0.ctl.btn.fci")}
          </Button>
        )}
        {comp.id === "C" && (
          <Button
            variant="secondary"
            icon={ShieldCheck}
            size="md"
            loading={
              actions.working === workKey({ kind: "preflight", comp: "C" })
            }
            disabled={!canCheckServer(act) || !free}
            onClick={() => void actions.check("C")}
          >
            {t("marvel0.ctl.btn.preflight_c")}
          </Button>
        )}
      </div>
      <PressNote
        want={{ kind: "start", comp: comp.id }}
        act={act}
        label={t("marvel0.ctl.btn.start")}
        testId={`marvel0-press-start-${comp.id}`}
      />
      <Reasons
        label="marvel0.ctl.off.start"
        control={start}
        quiet={SELF_EXPLAINING.includes(comp.state)}
        testId={`marvel0-block-start-${comp.id}`}
      />
      {showStop && (
        <PressNote
          want={{ kind: "stop", comp: comp.id }}
          act={act}
          label={t(
            comp.id === "A" || comp.id === "C"
              ? DANGEROUS_STOP[comp.id]
              : "marvel0.ctl.btn.stop",
          )}
          testId={`marvel0-press-stop-${comp.id}`}
        />
      )}
      {showStop && forcePhrase && (
        <p className="rg-warn" data-testid={`marvel0-force-note-${comp.id}`}>
          {t("marvel0.ctl.force_note").replace(
            "{button}",
            t("marvel0.ctl.btn.force_stop"),
          )}
        </p>
      )}
      {showStop && (
        <Reasons
          label="marvel0.ctl.off.stop"
          control={stop}
          testId={`marvel0-block-stop-${comp.id}`}
        />
      )}
      {actions.working === startKey && (
        <p className="rg-working" role="status" data-testid="marvel0-working">
          {t("marvel0.ctl.working.start")}
        </p>
      )}
      {actions.working === stopKey && (
        <p className="rg-working" role="status" data-testid="marvel0-working">
          {t("marvel0.ctl.working.stop")}
        </p>
      )}
      {refusedHere && (
        <PressRefusal refused={refusedHere} testId="marvel0-refused" />
      )}
      {comp.stopNote && comp.state !== "ready" && comp.state !== "starting" && (
        <p
          className={STOP_NOTE_CLASS[comp.stopNote] ?? "rg-muted"}
          role="status"
          data-testid={`marvel0-stopnote-${comp.id}`}
        >
          {wordOf(t, "marvel0.ctl.stop_note.", comp.stopNote)}
        </p>
      )}
      {comp.id === "A" && deskStepsAt(act) === "A" && <DeskSteps />}
      {comp.id === "A" && <FciLine act={act} state={comp.state} />}
      {comp.id === "C" && <ServerLine act={act} state={comp.state} />}
      <p className="rg-muted rg-comp__hazard">
        {wordOf(t, "marvel0.ctl.hazard.card_", comp.id)}
      </p>
    </div>
  );
}

/** One explicit open/close click acknowledges the visible hands-clear notice.
 * Backend gates, request identity, busy locking and the last result are shared. */
export function GripperTest({
  act,
  actions,
}: {
  act: ActView;
  actions: StackActions;
}) {
  const { t } = useLocale();
  const g = act.gripper;
  const control: Control = {
    enabled: g.canRun,
    blockers: g.blockers,
    needsOverride: false,
  };
  const off =
    !g.canRun || g.running || actions.working !== null || actions.locked;
  const refused = actions.refused?.key.startsWith("gripper:")
    ? actions.refused
    : null;
  return (
    <section
      className="rg-gripper"
      aria-labelledby="marvel0-gripper-title"
      data-testid="marvel0-gripper-test"
    >
      <h4 id="marvel0-gripper-title" className="rg-gripper__title">
        {t("marvel0.ctl.gripper.title")}
      </h4>
      <p className="rg-muted" id="marvel0-gripper-click-notice">
        {t("marvel0.ctl.gripper.single_click")}
      </p>
      <div className="rg-comp__buttons">
        <Button
          icon={MoveHorizontal}
          loading={actions.working === "gripper:open"}
          disabled={off}
          aria-describedby="marvel0-gripper-click-notice"
          onClick={() => {
            if (!off)
              void actions.gripper("open", phraseFor(act, "gripper_open"));
          }}
        >
          {t("marvel0.ctl.btn.gripper_open")}
        </Button>
        <Button
          icon={Hand}
          loading={actions.working === "gripper:close"}
          disabled={off}
          aria-describedby="marvel0-gripper-click-notice"
          onClick={() => {
            if (!off)
              void actions.gripper("close", phraseFor(act, "gripper_close"));
          }}
        >
          {t("marvel0.ctl.btn.gripper_close")}
        </Button>
      </div>
      {g.running && (
        <p
          className="rg-working"
          role="status"
          data-testid="marvel0-gripper-running"
        >
          {t("marvel0.ctl.gripper.running")}
        </p>
      )}
      <Reasons
        label="marvel0.ctl.off.gripper"
        control={control}
        testId="marvel0-block-gripper"
      />
      {refused && (
        <RefusedBlock code={refused.failure.code}>
          <WordedText worded={refused.worded} />
        </RefusedBlock>
      )}
      <GripperLastLine last={g.last} />
    </section>
  );
}
