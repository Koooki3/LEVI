"use client";
// Step 5 of the marvel0 page: the autonomy system. The loop of AERI is a
// vision model that plans subtasks, the policy that executes them, a judge that
// decides whether each worked and a reverse loop that resets the scene; this
// step prepares a run, starts the terminal D that runs it inside this page and
// shows it, and lets a person press D's keys with a click. A click stands for
// the same key in the terminal; the terminal stays a valid way to run AERI.
//
// Nothing on this step starts until the control file says so
// (`[aeri] enabled = true`; a missing section is off, a malformed one is off
// with an error, never on). The switch is read when a run is prepared or
// started; turning it off while a D runs does not stop D: the keys that move the
// arm are refused from then on, and Stop and Force-end stay (the card says so).
// Only a person clicks: an agent never calls the
// write routes behind these buttons (in external mode it only answers the
// vision-model queue files). The first real use is staged, with the owner
// present and a hand on the physical e-stop.
//
// The step owns the polls and the actions; the cards are views of them. Stop
// has a dock (like the evaluation client's HOLD) for the person who has
// scrolled away from the card while D lives.
import { AUTONOMY_ANCHOR } from "./chain-logic";
import { goTo } from "./chain-strip";
import { useEffect, useMemo, useState } from "react";
import "./autonomy-styles.css";
import { ArrowDown, Square } from "lucide-react";
import { Badge, Button } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { Note } from "@/components/pages-ui/feedback";
import { WordedText } from "./action-parts";
import { autonomyApi, type AutonomyApi } from "./autonomy-api";
import { AutonomyRunCard, StopCaption } from "./autonomy-run-card";
import { PrepareCard } from "./autonomy-prepare";
import { StartSummary } from "./autonomy-summary";
import { AutonomyPlan, useRunFresh } from "./autonomy-overview";
import { ResetHarnessCard } from "./reset-harness-card";
import {
  LIMITS,
  STATE_TONE,
  hasRun,
  isLive,
  stateKey,
  stopControl,
  type AeriFact,
  type Limits,
} from "./autonomy-logic";
import { StepHeading } from "./marvel0-card";
import { sayFailure } from "./marvel0-failure";
import {
  newTabId,
  useAutonomyActions,
  useAutonomyReady,
  useAutonomyRun,
  usePresence,
} from "./use-autonomy";

/** Why hosting is off: the control file has no `[aeri]` section (the default),
 * has a malformed one (off, with its errors), or says `enabled = false`. */
const disabledKey = (state: string | undefined): string =>
  state === "missing"
    ? "marvel0.autonomy.disabled.missing"
    : state === "invalid"
      ? "marvel0.autonomy.disabled.invalid"
      : "marvel0.autonomy.disabled.off";

const CARD_STOP = '[data-testid="marvel0-autonomy-stop-frame"]';
/** About how high the dock is: the card's Stop only counts as on screen when
 * it is clear of the dock's place. */
const DOCK_PX = 96;

/** Whether the card's own Stop is in view. Nothing is watched, and no timer
 * runs, unless `active` (a D is alive: the dock exists only then). */
export function useCardStopOnScreen(active: boolean): boolean {
  const [onScreen, setOnScreen] = useState(false);
  useEffect(() => {
    if (!active) {
      setOnScreen(false);
      return;
    }
    let frame = 0;
    const look = () => {
      frame = 0;
      const el = document.querySelector(CARD_STOP);
      if (!el) return setOnScreen(false);
      const box = el.getBoundingClientRect();
      setOnScreen(box.bottom > 0 && box.top < window.innerHeight - DOCK_PX);
    };
    const queue = () => {
      if (!frame) frame = requestAnimationFrame(look);
    };
    look();
    window.addEventListener("scroll", queue, { passive: true });
    window.addEventListener("resize", queue);
    const timer = setInterval(look, 1000);
    return () => {
      if (frame) cancelAnimationFrame(frame);
      clearInterval(timer);
      window.removeEventListener("scroll", queue);
      window.removeEventListener("resize", queue);
    };
  }, [active]);
  return active && onScreen;
}

/** Stop in a bar pinned to the bottom of the window while D lives and the
 * card's own Stop is out of view. The same Stop (`actions.stop`), by the same
 * rule (the last good read says it is offered, however old that read is). */
function StopDock({
  poll,
  fresh,
  actions,
}: {
  poll: ReturnType<typeof useAutonomyRun>;
  fresh: boolean;
  actions: ReturnType<typeof useAutonomyActions>;
}) {
  const { t } = useLocale();
  const { mode, enabled } = stopControl(poll.lastSeen, actions.stopSent);
  const cardOnScreen = useCardStopOnScreen(mode !== "hidden");
  const run = poll.value;
  if (mode === "hidden" || cardOnScreen) return null;
  return (
    <section
      className="rg-dock"
      aria-label={t("marvel0.autonomy.dock.label")}
      data-testid="marvel0-autonomy-dock"
      data-mode={mode}
    >
      <div className="rg-dock__info">
        <div className="rg-dock__line">
          {run && (
            <Badge tone={fresh ? STATE_TONE[run.state.id] : "neutral"}>
              {t(stateKey(run.state.id))}
            </Badge>
          )}
          {!fresh && (
            <span className="rg-dock__stale">
              {t("marvel0.autonomy.run.stale")}
            </span>
          )}
        </div>
        {mode === "off" || mode === "unoffered" ? (
          // No Stop is offered: the dock says why, as the card does (the one
          // note a phone keeps: the dock's usual note is hidden there).
          <p className="rg-dock__note rg-dock__note--why">
            <StopCaption mode={mode} poll={poll} short />
          </p>
        ) : (
          <p className="rg-dock__note">{t("marvel0.autonomy.dock.note")}</p>
        )}
      </div>
      <Button
        variant="secondary"
        size="lg"
        icon={ArrowDown}
        className="rg-dock__hold"
        onClick={() => goTo(AUTONOMY_ANCHOR)}
        data-testid="marvel0-autonomy-dock-go"
      >
        {t("marvel0.autonomy.dock.go")}
      </Button>
      <Button
        variant="danger"
        size="lg"
        icon={Square}
        className="rg-dock__hold"
        disabled={!enabled}
        loading={actions.stopping}
        onClick={() => void actions.stop()}
        data-testid="marvel0-autonomy-dock-stop"
      >
        {t("marvel0.autonomy.stop.button")}
      </Button>
    </section>
  );
}

export function AutonomyStep({
  api = autonomyApi,
  evalLive = false,
  limits = LIMITS,
  onRun,
}: {
  api?: AutonomyApi;
  /** The hosted evaluation client is live (Step 4): only one of the two
   * sessions can be alive, so Start here is off meanwhile, and the readiness
   * document (a costly read) is not read again until the client ends. */
  evalLive?: boolean;
  limits?: Limits;
  /** Tells the page what the chain at its top needs to know of D: whether it
   * lives and in which state. Called when that changes, not on every read. */
  onRun?: (fact: AeriFact | null) => void;
}) {
  const { t } = useLocale();
  const [tabId] = useState(newTabId);
  const ready = useAutonomyReady(api, { limits, evalLive });
  // Hosting off, or a client live: nothing to see in D's document but a change.
  const run = useAutonomyRun(api, limits, { quiet: evalLive || ready.off });
  const actions = useAutonomyActions(api, run, ready, { tabId });
  const runView = run.value;
  const runLive = isLive(runView);
  // The primitives the chain reads: a new document with the same facts is not
  // a change, so the page is not rendered once a second for nothing.
  const alive = runView?.d.alive ?? null;
  const stateId = runView?.state.id ?? null;
  const current = useRunFresh(run.current, run.lastOk);
  // A D that was alive when its reads stopped is still a D the chain knows
  // (stale), not an idle one: the Stop dock keeps it from `lastSeen` too.
  const seenAlive = run.lastSeen?.alive === true;
  const fact = useMemo<AeriFact | null>(
    () =>
      alive === null || stateId === null
        ? seenAlive
          ? { alive: true, state: "unknown", current: false }
          : null
        : { alive, state: stateId, current },
    [alive, stateId, current, seenAlive],
  );
  useEffect(() => {
    onRun?.(fact);
  }, [fact, onRun]);
  usePresence(api, runLive, tabId, limits);
  // Off in the control file: the routes answer `aeri_disabled`, or the
  // document says `enabled: false`. A D that is still alive keeps its card.
  const coded = (problem: typeof ready.problem, code: string) =>
    problem !== null && !("format" in problem) && problem.code === code;
  const disabled =
    ready.value?.enabled === false ||
    runView?.enabled === false ||
    coded(ready.problem, "aeri_disabled") ||
    coded(run.problem, "aeri_disabled");
  // The site file has no `[aeri]` section, or a malformed one: nothing can be
  // prepared. Said apart from "off", which is the control file's switch.
  const siteState = ready.value?.site.state ?? "ok";
  const unconfigured = ready.value !== null && siteState !== "ok";
  const showRun = hasRun(runView) || (run.loaded && runView === null);
  const showRunCard =
    (showRun || (run.loaded && !current)) &&
    (!disabled || runLive || seenAlive);
  const showPrepare =
    current &&
    !runLive &&
    (stateId === "idle" || stateId === "ended") &&
    !disabled &&
    !unconfigured &&
    ready.loaded;
  const readProblem =
    ready.problem && !("format" in ready.problem) && !disabled
      ? ready.problem
      : null;
  const runCard = showRunCard ? (
    <AutonomyRunCard
      poll={run}
      fresh={current}
      actions={actions}
      limits={limits}
    />
  ) : null;
  const prepareCard = showPrepare ? (
    <PrepareCard poll={ready} actions={actions} />
  ) : null;
  return (
    <>
      <div className="rg-steps" data-testid="marvel0-autonomy">
        <section
          className="rg-section rg-step"
          aria-labelledby="marvel0-step-autonomy"
          data-testid="marvel0-step-autonomy"
        >
          <StepHeading n={5} id="marvel0-step-autonomy">
            {t("marvel0.autonomy.step")}
          </StepHeading>
          {showPrepare && (
            // Can a run start now, what stands in the way, and the next
            // action: the first thing under the heading, never folded.
            <StartSummary
              poll={ready}
              run={runView}
              actions={actions}
              evalLive={evalLive}
            />
          )}
          {disabled && (
            // Switched off before a start, nothing on this step acts. Switched
            // off while a D runs, the keys that move the arm are refused and
            // Stop and Force-end stay: that is a different sentence (review N3).
            <Note tone={runLive ? "warning" : "info"} role="status">
              <span
                data-testid="marvel0-autonomy-disabled"
                data-control={ready.value?.controlState}
                data-live={runLive || undefined}
              >
                {t(
                  runLive
                    ? "marvel0.autonomy.disabled.live"
                    : disabledKey(ready.value?.controlState),
                )}
              </span>
            </Note>
          )}
          {unconfigured && !disabled && (
            <Note
              tone={siteState === "invalid" ? "warning" : "info"}
              role="status"
            >
              <span
                data-testid="marvel0-autonomy-unconfigured"
                data-site={siteState}
              >
                {t(
                  siteState === "invalid"
                    ? "marvel0.autonomy.site_invalid"
                    : "marvel0.autonomy.unconfigured",
                )}
                {ready.value?.site.errors.map((error) => (
                  <code key={`${error.field}:${error.code}`} lang="en">
                    {" "}
                    {error.field ? `${error.field}: ` : ""}
                    {error.code}
                  </code>
                ))}
              </span>
            </Note>
          )}
          {readProblem && (
            <Note tone="warning" role="status">
              <span data-testid="marvel0-autonomy-read-problem">
                {t("marvel0.autonomy.ready.unreadable")}{" "}
                <WordedText worded={sayFailure(readProblem)} />
              </span>
            </Note>
          )}
          {ready.paused && ready.value && (
            <Note tone="info" role="status">
              <span data-testid="marvel0-autonomy-paused">
                {t("marvel0.autonomy.ready.paused")}
              </span>
            </Note>
          )}
          {(!ready.loaded || !run.loaded) && (
            <p role="status" aria-busy="true" className="rg-muted">
              {t("marvel0.act.reading")}
            </p>
          )}
          <Note tone="warning" className="rg-scope-note">
            <strong data-testid="marvel0-autonomy-honest">
              {t("marvel0.autonomy.honest")}
            </strong>
            <details className="rg-details">
              <summary>{t("marvel0.autonomy.controls.details")}</summary>
              <p>{t("marvel0.autonomy.controls.scope")}</p>
              <p>{t("marvel0.autonomy.keys.once")}</p>
            </details>
          </Note>
          <div
            className="rg-autonomy__cards"
            data-testid="marvel0-autonomy-cards"
          >
            {/* While terminal D lives its card comes first (Stop, the keys, the
                takeover); otherwise what a person does next, preparing a run,
                comes before the card of the one that ended. */}
            {runLive && runCard}
            {prepareCard}
            {!runLive && runCard}
            {!showRunCard && <AutonomyPlan />}
          </div>
          <ResetHarnessCard />
        </section>
      </div>
      {/* A child of the page, not of the step: a sticky bar is held inside its
          parent, and the step is out of view when the dock is needed. */}
      <StopDock poll={run} fresh={current} actions={actions} />
    </>
  );
}
