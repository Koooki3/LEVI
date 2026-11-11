"use client";
// Step 1 of the marvel0 page: the arm stack. One card per terminal in the
// order they come up (M, Desk, A, B, C): the status card the passive probes
// feed, with the terminal's controls under its summary (stack-controls.tsx),
// Desk read-only because a person does it in Franka Desk. Above the cards: the
// guided "Start whole stack" and "Stop whole stack" buttons (with their
// progress) and the arm-controller marker with its wait; under them the
// passive evidence folded away. Every start and stop is one press (owner
// decision 2026-11-11): no window, no tick boxes, nothing typed; the page
// sends the action's fixed phrase and attest codes with the press, and a line
// beside the button says what the press does (stack-press.tsx).
//
// The page reads the stack every 2 s and a click is "working" from the moment
// it is made until the next read has come back. Every button that is off says
// why in the backend's words; the page does not work a reason out itself.
// What the gates are worth is said where they are used: they stop mistakes,
// not another program of the same account; Desk and the physical emergency
// stop are the barrier.
import { useState } from "react";
import { CircleAlert, CircleX, RefreshCw } from "lucide-react";
import { Badge, Button, Card, Field, Select } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { Notice } from "./notice";
import { RefusedBlock, WordedText } from "./action-parts";
import { nodeAnchor, type ChainId } from "./chain-logic";
import { wordOf } from "./ctl-text";
import { LiveAge, useNow } from "./live-age";
import { Marvel0CardView, StepHeading } from "./marvel0-card";
import type { Marvel0Card, Marvel0CardId, Marvel0State } from "./marvel0-logic";
import { sayText } from "./marvel0-say";
import {
  STATE_TONE,
  gripperTestFailed,
  markerRemaining,
  operationRunning,
  stateKey,
  armName,
  armPick,
  armSays,
  armValue,
  type ActView,
  type ArmOption,
  type ArmView,
  type ControlError,
  type CompState,
  type CompId,
} from "./stack-act-logic";
import type { StackApi } from "./stack-api";
import { CompControls, GripperTest, Reasons } from "./stack-controls";
import { SequenceBlock } from "./stack-sequence";
import { PressNote, PressRefusal } from "./stack-press";
import { dialogSpec, type DialogKind } from "./stack-dialog-logic";
import { StackEvidence } from "./stack-evidence";
import type { Polled } from "./use-polled";
import {
  ARM_CHOICE_KEY,
  useStackActions,
  type StackActions,
} from "./use-stack-actions";
import { STACK_FRESH_MS, type StackDoc } from "./use-stack-poll";

const COMP_OF: Partial<Record<Marvel0CardId, CompId>> = {
  monitor: "M",
  arm: "A",
  gripper: "B",
  robot_server: "C",
};
const NODE_OF: Partial<Record<Marvel0CardId, ChainId>> = {
  monitor: "M",
  desk: "desk",
  arm: "A",
  gripper: "B",
  robot_server: "C",
};
/** The coloured edge of a card by the state of its terminal. */
const EDGE: Record<CompState, Marvel0State | "working"> = {
  idle: "not_started",
  starting: "working",
  ready: "ok",
  failed: "red",
  dead: "red",
  unknown: "unknown",
  foreign_running: "stale",
  stopping: "working",
};
/** A failed operation is shown for this long after it ended. */
const FAILED_SHOWN_S = 180;

function MarkerBlock({
  act,
  lastOk,
  actions,
  press,
}: {
  act: ActView;
  lastOk: number | null;
  actions: StackActions;
  press: (want: DialogKind) => void;
}) {
  const { t } = useLocale();
  const now = useNow();
  const marker = act.marker;
  const since = lastOk === null ? 0 : Math.max(0, now - lastOk) / 1000;
  const remaining = markerRemaining(marker, since);
  const busy =
    actions.working !== null || actions.locked || operationRunning(act);
  return (
    <div
      className="rg-marker"
      data-testid="marvel0-marker"
      data-state={marker.state}
    >
      <div className="rg-marker__head">
        <h4 className="rg-marker__title">{t("marvel0.ctl.marker.title")}</h4>
        <Badge
          tone={
            marker.state === "present"
              ? remaining !== null && remaining > 0
                ? "info"
                : "success"
              : "neutral"
          }
        >
          {wordOf(t, "marvel0.ctl.marker.state.", marker.state)}
        </Badge>
      </div>
      <p className="rg-muted">
        {marker.state === "present" && marker.ageS !== null
          ? sayText(
              {
                key: "marvel0.ctl.marker.set_ago",
                params: {
                  age: { ago: marker.ageS + since },
                  who: {
                    key:
                      marker.ours === true
                        ? "marvel0.ctl.marker.ours"
                        : marker.ours === false
                          ? "marvel0.ctl.marker.not_ours"
                          : "marvel0.ctl.marker.who_unknown",
                  },
                },
              },
              t,
            )
          : t("marvel0.ctl.marker.why")}
      </p>
      {remaining !== null && (
        <p
          className={remaining > 0 ? "rg-working" : "rg-ok"}
          role="status"
          data-testid="marvel0-marker-countdown"
          data-remaining={Math.ceil(remaining)}
        >
          {remaining > 0
            ? sayText(
                {
                  key: "marvel0.ctl.marker.countdown",
                  params: { s: Math.ceil(remaining) },
                },
                t,
              )
            : t("marvel0.ctl.marker.wait_over")}
        </p>
      )}
      <div className="rg-comp__buttons">
        {marker.showTouch && (
          <Button
            disabled={busy || !marker.canTouch}
            onClick={() => press({ kind: "marker", op: "touch" })}
          >
            {t("marvel0.ctl.btn.marker_touch")}
          </Button>
        )}
        {marker.canAdopt && (
          <Button
            disabled={busy}
            onClick={() => press({ kind: "marker", op: "adopt" })}
          >
            {t("marvel0.ctl.btn.marker_adopt")}
          </Button>
        )}
        {marker.canRelease && (
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => press({ kind: "marker", op: "release" })}
          >
            {t("marvel0.ctl.btn.marker_release")}
          </Button>
        )}
      </div>
      {marker.showTouch && (
        <PressNote
          want={{ kind: "marker", op: "touch" }}
          act={act}
          label={t("marvel0.ctl.btn.marker_touch")}
          testId="marvel0-press-marker-touch"
        />
      )}
      {marker.canAdopt && (
        <PressNote
          want={{ kind: "marker", op: "adopt" }}
          act={act}
          label={t("marvel0.ctl.btn.marker_adopt")}
          testId="marvel0-press-marker-adopt"
        />
      )}
      {marker.canRelease && (
        <PressNote
          want={{ kind: "marker", op: "release" }}
          act={act}
          label={t("marvel0.ctl.btn.marker_release")}
          testId="marvel0-press-marker-release"
        />
      )}
      {marker.showTouch && (
        <Reasons
          label="marvel0.ctl.off.marker"
          control={{
            enabled: marker.canTouch,
            blockers: marker.touchBlockers,
            needsOverride: false,
          }}
          testId="marvel0-block-marker"
        />
      )}
    </div>
  );
}

/** The arm controller of terminal A: a select of the offered controllers (the
 * control file's marked as the default; saved on the page, never in the file,
 * and only while A is stopped: off with the backend's reason otherwise), a
 * way back to the file's default, and what A starts as and what A runs
 * (stack-act-logic `armSays`: A's own record, not the select), why rule v3 is
 * refused, the alpha the client command is tied to, and how to change it.
 *
 * A pick only moves the select; "Use this controller" saves it. On Linux and
 * Windows the arrow keys on a closed select fire `change` at every step, so a
 * select that saved on `change` would save each entry a keyboard user passes
 * (and lose the next key while the write is in flight). Until it is saved, the
 * card says what A still starts as. */
function ArmController({
  arm,
  actions,
}: {
  arm: ArmView;
  actions: StackActions;
}) {
  const { t } = useLocale();
  const current = arm.configured ? armValue(arm.configured) : null;
  const offered = arm.options.length > 0 && current !== null;
  const off = !arm.canChoose || actions.working !== null || actions.locked;
  const [picked, setPicked] = useState<string | null>(null);
  // A pick does not outlive the select being closed (A started, the stack
  // off): adjusted during the render, React's way for state that follows a
  // prop.
  const [open, setOpen] = useState(arm.canChoose);
  if (open !== arm.canChoose) {
    setOpen(arm.canChoose);
    if (!arm.canChoose) setPicked(null);
  }
  const pending =
    arm.canChoose && picked !== null && picked !== current ? picked : null;
  const pick = pending === null ? null : armPick(arm, pending);
  const save = () => {
    if (!pick || off) return;
    void actions.chooseArm(pick).then(() => setPicked(null));
  };
  const refused =
    actions.refused?.key === ARM_CHOICE_KEY ? actions.refused : null;
  const problem =
    arm.choice.state === "unusable" || arm.choice.state === "unreadable"
      ? arm.choice.code
      : null;
  const label = (option: ArmOption) => {
    const what = armName(option);
    if (!option.allowed)
      return sayText(
        { key: "marvel0.ctl.arm.option_unavailable", params: { what } },
        t,
      );
    return option.isDefault
      ? sayText({ key: "marvel0.ctl.arm.option_default", params: { what } }, t)
      : sayText(what, t);
  };
  return (
    <div
      className="rg-arm-choice"
      data-testid="marvel0-arm-choice"
      data-choice={arm.choice.state}
    >
      {offered && (
        <Field
          label={t("marvel0.ctl.arm.select_label")}
          hint={t("marvel0.ctl.arm.select_hint")}
        >
          <Select
            data-testid="marvel0-arm-select"
            value={pending ?? current}
            disabled={off}
            onChange={(event) => {
              if (!off) setPicked(event.target.value);
            }}
          >
            {arm.options.map((option) => (
              <option
                key={armValue(option)}
                value={armValue(option)}
                disabled={!option.allowed}
              >
                {label(option)}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {offered && pending !== null && arm.configured && (
        <p className="rg-muted" data-testid="marvel0-arm-pending">
          {sayText(
            {
              key: "marvel0.ctl.arm.pending",
              params: { what: armName(arm.configured) },
            },
            t,
          )}
        </p>
      )}
      {offered && (pending !== null || arm.choice.state !== "default") && (
        <div className="rg-comp__buttons">
          {pending !== null && (
            <Button
              size="sm"
              disabled={off || pick === null}
              loading={actions.working === ARM_CHOICE_KEY}
              onClick={save}
            >
              {t("marvel0.ctl.arm.apply")}
            </Button>
          )}
          {arm.choice.state !== "default" && (
            <Button
              size="sm"
              variant="secondary"
              disabled={off}
              loading={pending === null && actions.working === ARM_CHOICE_KEY}
              onClick={() => {
                if (off) return;
                void actions
                  .chooseArm({ controller: "default", preset: null })
                  .then(() => setPicked(null));
              }}
            >
              {t("marvel0.ctl.arm.use_default")}
            </Button>
          )}
        </div>
      )}
      {offered && (
        <Reasons
          label="marvel0.ctl.off.arm_choice"
          control={{
            enabled: arm.canChoose,
            blockers: arm.chooseBlockers,
            needsOverride: false,
          }}
          testId="marvel0-block-arm-choice"
        />
      )}
      {problem && (
        <p className="rg-bad" data-testid="marvel0-arm-choice-problem">
          {wordOf(t, "marvel0.ctl.block.", problem)}
        </p>
      )}
      {refused && (
        <RefusedBlock
          testId="marvel0-arm-choice-refused"
          code={refused.failure.code}
        >
          <WordedText worded={refused.worded} />
        </RefusedBlock>
      )}
      <p
        className="rg-muted"
        data-testid="marvel0-arm-controller"
        data-status={arm.status}
        data-running={arm.running?.controller ?? "none"}
      >
        {armSays(arm)
          .map((say) => sayText(say, t))
          .join(" ")}
      </p>
    </div>
  );
}

/** Why the control file is not valid, line by line: the field and a short
 * code (never a value); the ones about the arm controller have sentences. */
function ControlErrors({ errors }: { errors: ControlError[] }) {
  const { t } = useLocale();
  const worded = (error: ControlError) => {
    const id = `${error.field}.${error.code}`;
    const word = wordOf(t, "marvel0.ctl.control_error.", id);
    return word !== id
      ? word
      : sayText(
          {
            key: "marvel0.ctl.control_error.other",
            params: { field: error.field, code: error.code },
          },
          t,
        );
  };
  return (
    <Notice tone="warning" testId="marvel0-control-errors">
      <ul className="rg-scope">
        {errors.map((error) => (
          <li key={`${error.field}:${error.code}`}>{worded(error)}</li>
        ))}
      </ul>
    </Notice>
  );
}

/** A notice names its unit by the backend's key (`a`, `b`, `c`); the page
 * calls the terminals by their letters. */
function unitName(
  params: Record<string, string | number>,
): Record<string, string | number> {
  const unit = params.unit;
  return typeof unit === "string" && /^[abc]$/.test(unit)
    ? { ...params, unit: unit.toUpperCase() }
    : params;
}

/** The backend's own operation (a start waiting for its units, a check, the
 * gripper test) and the notices it attaches to the stack. */
function Operation({ act }: { act: ActView }) {
  const { t } = useLocale();
  const now = useNow();
  const op = act.operation;
  const failed =
    op?.state === "failed" &&
    op.finishedAt !== null &&
    now / 1000 - op.finishedAt <= FAILED_SHOWN_S;
  return (
    <>
      {op?.state === "running" && (
        <p className="rg-working" role="status" data-testid="marvel0-operation">
          {sayText(
            {
              key: "marvel0.ctl.op.running",
              params: { what: { raw: wordOf(t, "marvel0.ctl.op.", op.kind) } },
            },
            t,
          )}
        </p>
      )}
      {op && failed && (
        <p
          className="rg-bad rg-op-failed"
          role="status"
          data-testid="marvel0-operation-failed"
        >
          <CircleX size={14} aria-hidden="true" />
          {sayText(
            {
              key: "marvel0.ctl.op.failed",
              params: {
                what: { raw: wordOf(t, "marvel0.ctl.op.", op.kind) },
                code: {
                  raw: op.code
                    ? wordOf(t, "marvel0.ctl.opcode.", op.code)
                    : "?",
                },
              },
            },
            t,
          )}
        </p>
      )}
      {act.notices.map((notice) => (
        <Notice
          key={notice.code + JSON.stringify(notice.params)}
          tone="warning"
          testId="marvel0-notice"
          code={notice.code}
        >
          {sayText(
            {
              key: `marvel0.ctl.notice.${notice.code.replace(/^notice\./, "")}`,
              params: unitName(notice.params),
            },
            t,
          )}
        </Notice>
      ))}
    </>
  );
}

export function StackPanel({
  api,
  poll,
  cards,
}: {
  api: StackApi;
  poll: Polled<StackDoc>;
  /** The step's status cards in the order M, Desk, A, B, C. */
  cards: Marvel0Card[];
}) {
  const { t } = useLocale();
  const actions = useStackActions(api, poll);
  const [pause, setPause] = useState(false);
  const doc = poll.value;
  const act = doc?.act ?? null;
  const passive = doc?.passive ?? null;
  // One press sends the action: the page sends the spec's fixed phrase and
  // attest codes (the backend still checks them); the actions' own busy guard
  // makes a second press during the write send nothing. `override` is set only
  // by the Force stop button of C.
  const press = (want: DialogKind, input: { override?: string } = {}) => {
    actions.clear();
    void actions
      .confirm(want, dialogSpec(want, act), {
        override: input.override ?? "",
        pause: want.kind === "sequence" && pause,
      })
      .then((outcome) => {
        // The pause is a choice for this one start: off again once it went
        // through. A refused or unanswered start keeps it, so the retry is the
        // same request with the same pause.
        if (want.kind === "sequence" && outcome.ok) setPause(false);
      });
  };
  // The refusals of the writes that have no card of their own (the marker and
  // the guided start and stop) are shown under them.
  const toolbarRefused =
    actions.refused && /^(marker|sequence)/.test(actions.refused.key)
      ? actions.refused
      : null;

  return (
    <section
      className="rg-section rg-step"
      aria-labelledby="marvel0-step-arm"
      data-testid="marvel0-step-arm"
    >
      <div className="rg-step__head">
        <StepHeading n={1} id="marvel0-step-arm">
          {t("marvel0.step.arm")}
        </StepHeading>
        <span className="rg-step__tools">
          <LiveAge
            lastOk={poll.lastOk}
            warnAfterMs={STACK_FRESH_MS / 2}
            testId="marvel0-stack-age"
          />
          <Button
            size="sm"
            variant="ghost"
            icon={RefreshCw}
            onClick={() => void poll.refresh()}
          >
            {t("Refresh")}
          </Button>
        </span>
      </div>
      <p className="rg-step__lead">{t("marvel0.step.arm_lead")}</p>

      {!doc && poll.loaded && (
        <Notice tone="warning" role="status" testId="marvel0-stack-unreadable">
          {t("marvel0.ctl.unreadable")}
        </Notice>
      )}
      {doc && !poll.current && (
        <Notice tone="warning" role="status" testId="marvel0-stack-stale">
          {t("marvel0.ctl.stale")}
        </Notice>
      )}
      {passive && !passive.real && (
        <Notice tone="info" testId="marvel0-stack-fake">
          {t("marvel0.stack.fake")}
        </Notice>
      )}
      {doc && !act && (
        <Notice tone="info" testId="marvel0-stack-noact">
          {t("marvel0.ctl.no_act")}
        </Notice>
      )}
      {act && !act.enabled && (
        <Notice tone="info" testId="marvel0-stack-disabled">
          {t("marvel0.ctl.disabled")}
        </Notice>
      )}
      {act && act.controlErrors.length > 0 && (
        <ControlErrors errors={act.controlErrors} />
      )}
      {passive?.notices
        .filter((n) => "key" in n && n.key === "marvel0.stack.logout")
        .map((n, index) => (
          <Notice key={index} tone="warning" testId="marvel0-stack-logout">
            {sayText(n, t)}
          </Notice>
        ))}

      {act && (
        <>
          <Operation act={act} />
          <Card
            padding="compact"
            className="rg-toolbar"
            data-testid="marvel0-stack-toolbar"
          >
            <SequenceBlock
              act={act}
              actions={actions}
              press={press}
              pause={pause}
              onPause={setPause}
            />
            <MarkerBlock
              act={act}
              lastOk={poll.lastOk}
              actions={actions}
              press={press}
            />
            {toolbarRefused && (
              <div className="rg-toolbar__refused">
                <PressRefusal
                  refused={toolbarRefused}
                  testId="marvel0-toolbar-refused"
                />
              </div>
            )}
          </Card>
        </>
      )}

      <div className="rg-grid rg-grid--stack">
        {cards.map((card) => {
          const comp = COMP_OF[card.id];
          const node = NODE_OF[card.id];
          const view = comp && act ? act.comps[comp] : null;
          // B is up but its last gripper test failed: not a green "Ready".
          const testFailed =
            comp === "B" &&
            view?.state === "ready" &&
            act !== null &&
            gripperTestFailed(act.gripper);
          return (
            <Marvel0CardView
              key={card.id}
              card={card}
              domId={node ? nodeAnchor(node) : undefined}
              edge={
                view ? (testFailed ? "stale" : EDGE[view.state]) : undefined
              }
              badge={
                view ? (
                  testFailed ? (
                    <Badge tone="warning" icon={CircleAlert}>
                      {t("marvel0.chain.state.ready_test_failed")}
                    </Badge>
                  ) : (
                    <Badge tone={STATE_TONE[view.state]}>
                      {t(stateKey(view.state))}
                    </Badge>
                  )
                ) : undefined
              }
              controls={
                comp && view && act ? (
                  <>
                    <CompControls
                      comp={view}
                      act={act}
                      actions={actions}
                      lastOk={poll.lastOk}
                      press={press}
                      next={
                        act.sequence.state === "waiting_confirm" &&
                        act.sequence.next === comp
                      }
                    />
                    {comp === "A" && act.arm && (
                      <ArmController arm={act.arm} actions={actions} />
                    )}
                    {comp === "B" && (
                      <GripperTest act={act} actions={actions} />
                    )}
                  </>
                ) : card.id === "desk" ? (
                  <p className="rg-muted" data-testid="marvel0-desk-readonly">
                    {t("marvel0.ctl.desk.by_hand")}
                  </p>
                ) : undefined
              }
            />
          );
        })}
      </div>
      {passive && <StackEvidence view={passive} />}
      <p className="rg-muted" data-testid="marvel0-stack-honest">
        {t("marvel0.ctl.honest")}
      </p>
    </section>
  );
}
