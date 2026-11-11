"use client";
// The Policy server card of the marvel0: pick a model, RTC and a VRAM
// fraction, deploy the policy server in one press, see its state and log, and
// stop it. It starts and stops the one `systemd --user` unit this page
// created (LEVI's backend, levi/marvel0/deploy.py) and nothing else: not the arm
// stack, the gripper stack, the robot server or the demo client, and not a
// server started by hand. Nothing on it is an emergency stop.
//
// What the card shows is decided in deploy-logic.ts; what the server refuses is
// worded in marvel0-failure.ts. Both writes go through the same-origin proxy that
// adds the person's token (nothing here reads one) and carry a request id kept
// across a retry. Every press is one press (owner decision 2026-11-11): no
// window, no tick box, nothing typed. Deploy sends the fixed confirmation
// phrase the page holds (for a model with no recorded real-GPU check the
// button says so and the press accepts it). Stop sends its phrase when no
// client is connected to the policy server; with a client connected the plain
// Stop is off and a separate "Force stop" button sends the extra override
// phrase itself (stopRoute in deploy-logic.ts). The server still checks every
// phrase and still refuses a stop under a client without the override.
import { nodeAnchor } from "./chain-logic";
import {
  inferenceMode,
  modeLabel,
  validOverlap,
  type InferenceMode,
} from "./inference-mode";
import { useId, useMemo, useRef, useState } from "react";
import {
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleX,
  Clock,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import { Badge, Button, Card, Field, Input, Select } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { Note } from "@/components/pages-ui/feedback";
import { RequestIds } from "@/components/live/live-service-logic";
import { ReadNote, Refusal, WordedText } from "./action-parts";
import { ChecksBlock, LogBlock, ModelFacts, StatusBlock } from "./deploy-parts";
import {
  modelOptionText,
  problemSay,
  skippedSay,
  type ModelRow,
} from "./catalog-logic";
import type { ApiFailure, Marvel0Api } from "./deploy-api";
import {
  STATE_KEY,
  STATE_TONE,
  deployBlock,
  deployBody,
  deployPhrase,
  deployResult,
  initialForm,
  newRequestId,
  noteSay,
  overridePhrase,
  parseScale,
  resolveForm,
  presetRows,
  stopBody,
  stopControl,
  stopPhrase,
  stopResult,
  stopRoute,
  type ActionResult,
  type DeployForm,
  type DeployState,
} from "./deploy-logic";
import { sayStopRefusal } from "./marvel0-failure";
import { sayText } from "./marvel0-say";
import {
  isFormat,
  type DeployPoll,
  type Marvel0Catalog,
} from "./use-marvel0-actions";
import {
  effectiveSelection,
  serverHolding,
  type ChoiceState,
} from "./selection";

const STATE_ICON: Record<DeployState, LucideIcon> = {
  idle: CircleDashed,
  starting: Clock,
  ready: CircleCheck,
  failed: CircleX,
  dead: CircleX,
  unknown: CircleHelp,
  foreign_listener: TriangleAlert,
  stopping: Clock,
};
const EDGE: Record<DeployState, string> = {
  idle: "unknown",
  starting: "stale",
  ready: "ok",
  failed: "red",
  dead: "red",
  unknown: "unknown",
  foreign_listener: "stale",
  stopping: "stale",
};
type Pending = "deploy" | "stop" | null;
interface Problem {
  action: "deploy" | "stop";
  failure: ApiFailure;
}

/** Marks the model control: the command card's "use another model" link moves
 * the keyboard to the element that carries it. (Not an id: the label of the
 * field points at the control by the id the field gives it.) */
export const MODEL_CONTROL = "data-model-control";

export function DeployPanel({
  api,
  catalog,
  poll,
  onLogOpen,
  choice: shared,
}: {
  api: Marvel0Api;
  catalog: Marvel0Catalog;
  poll: DeployPoll;
  onLogOpen: (open: boolean) => void;
  /** The page's one selected model (selection.ts): what is chosen here is
   * what the command and the run follow. */
  choice: ChoiceState;
}) {
  const { t } = useLocale();
  const status = poll.status;
  const site = catalog.site;
  const models = catalog.models?.models ?? [];
  const initial = useMemo(
    () => (catalog.models && site ? initialForm(catalog.models, site) : null),
    [catalog.models, site],
  );
  const [edits, setEdits] = useState<Partial<DeployForm>>({});
  const [pending, setPending] = useState<Pending>(null);
  const [result, setResult] = useState<ActionResult | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const busy = useRef(false);
  const ids = useRef(new RequestIds(newRequestId)).current;
  const stopLineId = useId();
  const deployLineId = useId();

  // The model, RTC and guidance strength are the page's one selection: this
  // card chooses them, the command and the run follow. While the policy
  // server of this page runs, what it runs is the selection and the controls
  // are read-only.
  const effective = effectiveSelection(catalog.models, shared.choice, status);
  const held = serverHolding(status) !== null && effective?.source === "server";
  const form: DeployForm | null =
    initial && catalog.models && site
      ? resolveForm(
          initial,
          {
            ...edits,
            ...(effective
              ? {
                  modelId: effective.modelId,
                  rtc: effective.rtc,
                  inferenceMode: effective.inferenceMode,
                  vlashOverlapSteps: effective.vlashOverlapSteps,
                }
              : {}),
            scale: held
              ? effective?.cfgScale === null ||
                effective?.cfgScale === undefined
                ? ""
                : String(effective.cfgScale)
              : shared.choice.scale,
          },
          catalog.models,
          site,
        )
      : null;
  const modelId = form?.modelId ?? "";
  const model: ModelRow | null = models.find((m) => m.id === modelId) ?? null;
  const edit = (change: Partial<DeployForm>) => {
    const {
      modelId: pickedModel,
      rtc,
      inferenceMode: mode,
      vlashOverlapSteps,
      scale: typedScale,
      ...own
    } = change;
    if (
      pickedModel !== undefined ||
      rtc !== undefined ||
      mode !== undefined ||
      vlashOverlapSteps !== undefined ||
      typedScale !== undefined
    )
      shared.pick({
        ...(pickedModel !== undefined ? { modelId: pickedModel } : {}),
        ...(rtc !== undefined ? { rtc } : {}),
        ...(mode !== undefined ? { inferenceMode: mode } : {}),
        ...(vlashOverlapSteps !== undefined ? { vlashOverlapSteps } : {}),
        ...(typedScale !== undefined ? { scale: typedScale } : {}),
      });
    if (Object.keys(own).length > 0)
      setEdits((current) => ({ ...current, ...own }));
  };

  const control = stopControl(status);
  const current = poll.current && status !== null;
  const block =
    form && current
      ? deployBlock(status, form, model, site, pending !== null)
      : null;
  const deployOff = !form || !model || !current || block !== null;
  const stopOff = !current || pending !== null || control.operation;
  const state: DeployState = status ? status.state : "unknown";
  const rows = status ? presetRows(status) : [];
  const scale = form && model ? parseScale(form.scale, model, site) : null;

  async function send(action: "deploy" | "stop", force = false) {
    if (busy.current || !form || !status) return;
    busy.current = true;
    setPending(action);
    setProblem(null);
    setResult(null);
    const id = ids.next(action);
    let answer;
    try {
      answer =
        action === "deploy"
          ? await api.startDeploy(
              deployBody(
                id,
                // The button of a model with no recorded real-GPU check says
                // so; pressing it is the acceptance, for this press only.
                { ...form, acceptUnverified: !model!.verified },
                model!,
                deployPhrase(status, modelId),
                site,
              ),
            )
          : await api.stopDeploy(
              stopBody(
                id,
                stopPhrase(status),
                // The override is sent only by the Force stop button, which
                // is there only while a client is connected.
                force ? overridePhrase(status) : "",
                overridePhrase(status),
              ),
            );
    } finally {
      busy.current = false;
      setPending(null);
    }
    if (answer.ok) {
      ids.release();
      const read =
        action === "deploy"
          ? deployResult(answer.data)
          : stopResult(answer.data);
      // The write went through; only its answer is not understood, so the
      // state read below is what to go by (not "Deploy and Stop are off").
      setResult(
        read ?? {
          tone: "warning",
          lines: [{ key: "marvel0.deploy.accepted_unread" }],
        },
      );
    } else {
      // A refusal is final for its request id. With no answer at all it is not
      // known whether the request arrived: the id is kept, so a press again
      // repeats that request, which is never carried out twice.
      if (answer.status !== 0) ids.release();
      setProblem({ action, failure: answer });
    }
    poll.refresh();
  }

  // A client is connected (the last read of the port): the plain Stop is off
  // and Force stop is offered. A client that connects after the last read is
  // refused by the server (`client_connected`, shown on the card); the next read
  // of the port then offers Force stop.
  const route = stopRoute(control, false);
  const clientsNow = route === "window";
  // One press acts only on what the card would still offer: a state that went
  // stale, or an unreadable one, switches the buttons off.
  const deployReady = !deployOff && !!model && !!status;
  const stopReady = current && control.show && !control.operation && !!status;
  // How long a stop may take: the unit's own timeout and 30 s more.
  const stopWaitS = site ? (site.unit.stopTimeoutS ?? 0) + 30 : null;

  const edge = EDGE[state];
  return (
    <>
      <Card
        padding="compact"
        id={nodeAnchor("policy")}
        tabIndex={-1}
        aria-label={t("marvel0.deploy.title")}
        className={`rg-card rg-action rg-card--${edge}`}
        data-testid="marvel0-deploy"
        data-state={poll.loaded ? state : undefined}
        title={t("marvel0.deploy.title")}
        description={t("marvel0.deploy.scope")}
        actions={
          status ? (
            <Badge tone={STATE_TONE[state]} icon={STATE_ICON[state]}>
              {t(STATE_KEY[state])}
            </Badge>
          ) : null
        }
      >
        {status?.estop.keepHand && (
          <div data-testid="marvel0-deploy-keep-hand">
            <Note tone="warning" role="alert">
              {sayText(
                {
                  key: "marvel0.deploy.keep_hand",
                  params: { state: { key: STATE_KEY[state] } },
                },
                t,
              )}
            </Note>
          </div>
        )}
        {!poll.loaded && (
          <p role="status" className="rg-muted">
            {t("marvel0.deploy.reading")}
          </p>
        )}
        {poll.loaded && !poll.current && (
          <div className="rg-unreadable">
            {!(poll.problem && isFormat(poll.problem)) && (
              <Note tone="warning" role="status">
                {t("marvel0.deploy.unreadable")}
              </Note>
            )}
            {poll.problem && (
              <ReadNote
                problem={poll.problem}
                formatKey="marvel0.deploy.format"
              />
            )}
          </div>
        )}
        {status && <StatusBlock status={status} current={poll.current} />}
        {result && (
          <div data-testid="marvel0-deploy-result" className="rg-result">
            <Note tone={result.tone} role="status">
              {result.lines.map((line, index) => (
                <p key={index}>{sayText(line, t)}</p>
              ))}
              <Button size="sm" variant="ghost" onClick={() => setResult(null)}>
                {t("Close")}
              </Button>
            </Note>
          </div>
        )}
        {problem && (
          <Refusal
            testId="marvel0-deploy-problem"
            title={
              problem.action === "deploy"
                ? "marvel0.deploy.refused.deploy"
                : "marvel0.deploy.refused.stop"
            }
            failure={problem.failure}
            context={{ write: true, site }}
            worded={
              problem.action === "stop"
                ? sayStopRefusal(problem.failure, { write: true, site })
                : undefined
            }
          />
        )}

        {form && catalog.models && site ? (
          <div className="rg-form">
            {models.length === 0 ? (
              <p className="rg-bad">{t("marvel0.deploy.form.no_models")}</p>
            ) : (
              <>
                <Field label={t("marvel0.deploy.form.model")}>
                  <Select
                    {...{ [MODEL_CONTROL]: "true" }}
                    value={modelId}
                    disabled={held}
                    onChange={(event) =>
                      edit({
                        modelId: event.target.value,
                        scale: "",
                      })
                    }
                  >
                    {models.map((entry) => (
                      <option key={entry.id} value={entry.id}>
                        {modelOptionText(entry, t)}
                      </option>
                    ))}
                  </Select>
                </Field>
                {model && <ModelFacts model={model} />}
                {held && (
                  <p className="rg-muted" data-testid="marvel0-deploy-held">
                    {t("marvel0.deploy.form.held")}
                  </p>
                )}
                <Field
                  label={t("marvel0.inference.label")}
                  hint={t("marvel0.inference.hint")}
                >
                  <Select
                    value={inferenceMode(form.inferenceMode, form.rtc)}
                    disabled={held}
                    onChange={(event) =>
                      edit({
                        inferenceMode: event.target.value as InferenceMode,
                        rtc: event.target.value === "rtc",
                      })
                    }
                  >
                    {(["plain", "rtc", "vlash"] as const).map((mode) => (
                      <option key={mode} value={mode}>
                        {t(modeLabel(mode))}
                      </option>
                    ))}
                  </Select>
                </Field>
                {form.inferenceMode === "vlash" && (
                  <Field
                    label={t("marvel0.inference.overlap")}
                    hint={t("marvel0.inference.overlap_hint")}
                    error={
                      !validOverlap(form.vlashOverlapSteps)
                        ? t("marvel0.inference.overlap_error")
                        : undefined
                    }
                  >
                    <Input
                      type="number"
                      min={1}
                      step={1}
                      value={form.vlashOverlapSteps ?? "2"}
                      disabled={held}
                      onChange={(event) =>
                        edit({ vlashOverlapSteps: event.target.value })
                      }
                    />
                  </Field>
                )}
                <Field label={t("marvel0.deploy.form.fraction")}>
                  <Select
                    value={form.fraction === null ? "" : String(form.fraction)}
                    onChange={(event) =>
                      edit({ fraction: Number(event.target.value) })
                    }
                  >
                    {site.gpu.presets.map((fraction) => (
                      <option key={fraction} value={String(fraction)}>
                        {fraction.toFixed(2)}
                      </option>
                    ))}
                  </Select>
                </Field>
                {rows.length > 0 && (
                  // What each VRAM fraction needs: folded (the Deploy button
                  // says when memory is short), open when the chosen fraction
                  // does not fit.
                  <details
                    className="rg-details rg-presets"
                    open={
                      rows.find((row) => row.fraction === form.fraction)
                        ?.enough === false
                        ? true
                        : undefined
                    }
                  >
                    <summary>{t("marvel0.deploy.presets.title")}</summary>
                    <ul
                      className="rg-notes"
                      data-testid="marvel0-deploy-presets"
                    >
                      {rows.map((row) => (
                        <li
                          key={row.fraction}
                          aria-current={
                            row.fraction === form.fraction ? "true" : undefined
                          }
                        >
                          <strong>{row.label}</strong>
                          {": "}
                          {sayText(row.say, t)}
                          {row.enough === false && row.liveNote && (
                            <> {t("marvel0.deploy.preset.live_note")}</>
                          )}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {model?.cfgCapable && (
                  <Field
                    label={t("marvel0.deploy.form.scale")}
                    hint={sayText(
                      {
                        key: "marvel0.deploy.form.scale_hint",
                        params: {
                          default: site.caps.cfgScale.default,
                          max: site.caps.cfgScale.max,
                        },
                      },
                      t,
                    )}
                    error={
                      scale?.error
                        ? sayText(
                            {
                              key: "marvel0.deploy.block.scale",
                              params: { max: site.caps.cfgScale.max },
                            },
                            t,
                          )
                        : undefined
                    }
                  >
                    <Input
                      value={form.scale}
                      inputMode="decimal"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder={String(site.caps.cfgScale.default)}
                      disabled={held}
                      onChange={(event) => edit({ scale: event.target.value })}
                    />
                  </Field>
                )}
              </>
            )}
            <div className="rg-actions-row">
              <Button
                variant="primary"
                loading={pending === "deploy"}
                disabled={deployOff}
                aria-describedby={deployLineId}
                onClick={() => {
                  if (deployReady) void send("deploy");
                }}
              >
                {t(
                  model && !model.verified
                    ? "marvel0.deploy.btn.deploy_unverified"
                    : "marvel0.deploy.btn.deploy",
                )}
              </Button>
              {control.show && (
                <>
                  {/* Ends a process the client depends on: outlined in the
                      danger colour; only HOLD is a solid danger button. With a
                      client connected the plain Stop is off. */}
                  <Button
                    variant="secondary"
                    className="rg-btn--danger-outline"
                    loading={pending === "stop" && !clientsNow}
                    disabled={stopOff || clientsNow}
                    aria-describedby={stopLineId}
                    onClick={() => {
                      if (stopReady && !clientsNow) void send("stop");
                    }}
                  >
                    {t("marvel0.deploy.btn.stop")}
                  </Button>
                  {clientsNow && (
                    <Button
                      variant="secondary"
                      className="rg-btn--danger-outline"
                      loading={pending === "stop"}
                      disabled={stopOff}
                      data-testid="marvel0-deploy-force-stop"
                      aria-describedby={stopLineId}
                      onClick={() => {
                        if (stopReady) void send("stop", true);
                      }}
                    >
                      {t("marvel0.deploy.btn.force_stop")}
                    </Button>
                  )}
                  <span
                    id={stopLineId}
                    className="rg-muted"
                    data-testid="marvel0-deploy-stop-line"
                    data-route={route}
                  >
                    {clientsNow
                      ? t("marvel0.deploy.stop_line.client")
                      : sayText(
                          {
                            key: "marvel0.deploy.stop_line.direct",
                            params: { s: stopWaitS ?? 0 },
                          },
                          t,
                        )}
                  </span>
                </>
              )}
              {block && (
                <span className="rg-muted" role="status">
                  <WordedText worded={block} />
                </span>
              )}
            </div>
            {model && status && (
              <div
                className="rg-presswarn"
                id={deployLineId}
                data-testid="marvel0-deploy-press"
              >
                <p
                  className="rg-muted"
                  data-testid="marvel0-deploy-press-model"
                >
                  {sayText(
                    {
                      key: "marvel0.deploy.press.model",
                      params: { model: { raw: model.id } },
                    },
                    t,
                  )}
                </p>
                <p className="rg-warn">{t("marvel0.deploy.dialog.hand")}</p>
                <p className="rg-muted">
                  {t("marvel0.deploy.dialog.deploy_intro")}
                </p>
                {!model.verified && (
                  <p
                    className="rg-warn"
                    data-testid="marvel0-deploy-unverified"
                  >
                    {t("marvel0.deploy.model.unverified_hint")}{" "}
                    {t("marvel0.deploy.model.unverified_press").replace(
                      "{button}",
                      t("marvel0.deploy.btn.deploy_unverified"),
                    )}
                  </p>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="rg-actions-row">
            <Button variant="primary" disabled>
              {t("marvel0.deploy.btn.deploy")}
            </Button>
          </div>
        )}

        {catalog.models && catalog.models.skipped.length > 0 && (
          <details className="rg-details">
            <summary>
              {sayText(
                {
                  key: "marvel0.deploy.skipped.title",
                  params: { n: catalog.models.skipped.length },
                },
                t,
              )}
            </summary>
            <ul className="rg-notes">
              {catalog.models.skipped.map((entry) => (
                <li key={entry.id}>
                  <code lang="en">{entry.id}</code>
                  {": "}
                  <WordedText worded={skippedSay(entry.reason)} />
                </li>
              ))}
            </ul>
          </details>
        )}
        {catalog.models && catalog.models.problems.length > 0 && (
          <ul className="rg-notes">
            {catalog.models.problems.map((entry) => (
              <li key={entry}>
                <WordedText worded={problemSay(entry)} />
              </li>
            ))}
          </ul>
        )}

        {status && <ChecksBlock status={status} />}
        {status && status.notes.length > 0 && (
          <ul className="rg-notes">
            {status.notes.map((note) => (
              <li key={note.code}>
                <WordedText worded={noteSay(note)} />
              </li>
            ))}
          </ul>
        )}
        {status?.deploy && (
          <LogBlock
            poll={poll}
            open={state === "failed" || state === "dead"}
            onOpen={onLogOpen}
          />
        )}
      </Card>
    </>
  );
}
