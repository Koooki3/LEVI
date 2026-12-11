"use client";
// The window of one run: the 15-state graph, the current episode and counters,
// what the run needs from a person, the subtask-loop view (reset mode
// `subtask_loop`, read-only), its rollout sets (forward / reverse set per
// round, every attempt with its videos; read-only), the event timeline, the
// metrics and a stop button. Everything on it comes from the run's own files
// through the read-only API; the only writes are a person's (stop, label,
// resume, scene answer), each behind its own control.
import Link from "next/link";
import { useRef, useState } from "react";
import { ArrowLeft, CircleAlert, OctagonX } from "lucide-react";
import { Badge, Button, Progress, useConfirm } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { automaticApi, newRequestId } from "./api";
import { errorText } from "./launch-panel";
import { PendingCard } from "./pending-card";
import { PollFreshness } from "./poll-freshness";
import { RequirementsCard } from "./requirements-card";
import { RolloutSetsSection } from "./rollout-sets";
import {
  currentEpisodeText,
  displayRevisions,
  isBlind,
  stepProgressText,
  mergeCard,
  progressKey,
  resultDone,
  resultKey,
} from "./run-logic";
import { ModeChips, Note, StateGraph, stateName } from "./run-parts";
import {
  useRunEvents,
  useRunMetrics,
  useRunSnapshot,
  useRunSubtasks,
} from "./run-poll";
import { RunMetrics } from "./run-metrics";
import { RunTimeline } from "./run-timeline";
import { SceneCheck } from "./scene-check";
import { hiddenEpisodesOf, isSubtaskLoop } from "./subtask-logic";
import { SubtaskLoopView } from "./subtask-loop";
import type { PendingCard as PendingCardData } from "./types";

export function RunWindow({ runId }: { runId: string }) {
  const { t } = useLocale();
  const poll = useRunSnapshot(runId);
  const snapshot = poll.data;
  // A label does not move the journal seq: the metrics and the event list
  // follow the snapshot's display versions. Controls keep the journal seq.
  const shown = displayRevisions(snapshot);
  const eventLog = useRunEvents(runId, shown.journalSeq, shown.visibility);
  const metrics = useRunMetrics(runId, shown.metricsKey);
  const subtaskLoop = isSubtaskLoop(snapshot?.reset_mode);
  const subtasks = useRunSubtasks(runId, snapshot?.seq, subtaskLoop);
  const { confirm, dialog } = useConfirm();
  const [posted, setPosted] = useState<PendingCardData | null>(null);
  const [stopping, setStopping] = useState(false);
  const [notice, setNotice] = useState("");
  const stopId = useRef("");
  const busy = useRef(false);

  const card = mergeCard(snapshot?.pending_card ?? null, posted);
  const blind = isBlind(card);
  // A resume window that is open keeps its card even when the run moved on
  // and the poll no longer returns one: the window says so itself.
  const lastCard = useRef<PendingCardData | null>(null);
  const [resumeOpen, setResumeOpen] = useState(false);
  if (card) lastCard.current = card;
  const shownCard = card ?? (resumeOpen ? lastCard.current : null);

  const stop = async () => {
    if (!snapshot || busy.current) return;
    const ok = await confirm({
      title: t("automatic.run.stop.title"),
      description: t("automatic.run.stop.detail"),
      confirmLabel: t("automatic.run.stop.button"),
      tone: "danger",
    });
    if (!ok || busy.current) return;
    busy.current = true;
    setStopping(true);
    setNotice("");
    // One command id per stop attempt: a lost answer is retried as the same
    // command, a refused one starts afresh.
    if (!stopId.current) stopId.current = newRequestId();
    try {
      const got = await automaticApi.stop(runId, stopId.current);
      if (got.result === "refused") stopId.current = "";
      const key = resultKey(resultDone(got) ? null : got);
      setNotice(t(key ?? "automatic.run.stop.sent"));
      if (resultDone(got)) stopId.current = "";
      poll.refresh();
    } catch (caught) {
      setNotice(errorText(caught, t, STOP_ERRORS));
    } finally {
      busy.current = false;
      setStopping(false);
    }
  };

  // The run has not written its first file yet (404): it is starting.
  const starting = !snapshot && poll.status === 404;
  const finished = snapshot?.state === "COMPLETED";
  const failing = poll.failures > 0;
  // The runner process is gone but the journal still ends in an active state:
  // that state is the last one written, not a live one.
  const runnerLost = !!snapshot && !snapshot.runner.alive && !finished;
  const current = snapshot?.episodes.current;
  const episodeNow = currentEpisodeText(
    current,
    card?.last_episode?.episode_id ?? null,
  );

  return (
    <main className="ds-root ds-page pg-workbench ar-page">
      <div className="ar-head">
        <div>
          <Link href="/automatic" className="ds-focus ar-link">
            <ArrowLeft width={16} height={16} aria-hidden="true" />
            {t("automatic.run.window.back")}
          </Link>
          <h1>{t("automatic.run.window.title")}</h1>
          <p className="ar-code">{runId}</p>
        </div>
        {snapshot && !finished && (
          <Button
            variant="danger"
            loading={stopping}
            disabled={!snapshot.runner.alive}
            aria-describedby={
              !snapshot.runner.alive ? "ar-stop-why" : undefined
            }
            onClick={() => void stop()}
          >
            {t("automatic.run.stop.button")}
          </Button>
        )}
      </div>
      {snapshot && !snapshot.runner.alive && !finished && (
        <p className="ar-muted" id="ar-stop-why">
          {t("automatic.run.stop.not_running")}
        </p>
      )}
      {runnerLost && (
        <Note
          tone="danger"
          role="status"
          icon={OctagonX}
          title={t("The runner has stopped")}
        >
          {t(
            "The state shown below is the last one the run wrote before it stopped, not a live one. Check the robot and the scene before you do anything else.",
          )}
        </Note>
      )}
      {notice && !finished && (
        <Note tone="info" role="status">
          {notice}
        </Note>
      )}
      {poll.failures > 0 && !starting && (
        <Note tone="warning" role="status" icon={CircleAlert}>
          {t("automatic.run.window.failed")} ({poll.error})
        </Note>
      )}
      {snapshot && !starting && (
        <PollFreshness
          lastOk={poll.lastOk}
          failures={poll.failures}
          error={poll.error}
        />
      )}
      {starting && (
        <Note tone="info" role="status">
          {t("automatic.run.window.starting")}
        </Note>
      )}
      {!snapshot && !starting && poll.failures === 0 && (
        <p className="ar-muted">{t("automatic.run.loading")}</p>
      )}

      {snapshot && (
        <>
          <section className="ar-section" aria-labelledby="ar-now-title">
            <h2 id="ar-now-title">{t("automatic.run.now.title")}</h2>
            <div className="ar-chips">
              <ModeChips
                execution={snapshot.execution_mode}
                reset={snapshot.reset_mode}
              />
              <Badge
                tone={
                  snapshot.state === "FAULT_LOCKED"
                    ? "danger"
                    : snapshot.state === "WAIT_HUMAN"
                      ? "warning"
                      : finished
                        ? "success"
                        : runnerLost
                          ? "neutral"
                          : "info"
                }
              >
                {stateName(snapshot.state, t)}
              </Badge>
              <Badge
                tone={
                  snapshot.runner.alive
                    ? failing
                      ? "neutral"
                      : "success"
                    : runnerLost
                      ? "danger"
                      : "neutral"
                }
              >
                {snapshot.runner.alive
                  ? failing
                    ? t("{state} (last known)").replace(
                        "{state}",
                        t("automatic.run.runner.alive"),
                      )
                    : t("automatic.run.runner.alive")
                  : t("automatic.run.runner.stopped")}
              </Badge>
            </div>
            <Progress
              value={snapshot.episodes.done}
              max={Math.max(snapshot.episodes.total, 1)}
              label={t(progressKey(snapshot.reset_mode))
                .replace("{done}", String(snapshot.episodes.done))
                .replace("{total}", String(snapshot.episodes.total))}
            />
            <dl className="ar-dl">
              {episodeNow && (
                <>
                  <dt>{t("automatic.run.now.episode")}</dt>
                  <dd>
                    {episodeNow}
                    {typeof current === "object" &&
                      current?.step != null &&
                      ` · ${t("automatic.run.now.step")} ${current.step}${
                        current.max_steps != null
                          ? ` / ${current.max_steps}`
                          : ""
                      }`}
                  </dd>
                </>
              )}
              {snapshot.progress && (
                <>
                  <dt>{t("automatic.run.now.step_label")}</dt>
                  <dd data-testid="step-progress">
                    {stepProgressText(snapshot.progress, t)}
                  </dd>
                </>
              )}
              <dt>{t("automatic.run.now.planned")}</dt>
              <dd>{snapshot.counters.planned_interventions}</dd>
              <dt>{t("automatic.run.now.unplanned")}</dt>
              <dd>{snapshot.counters.unplanned_interventions}</dd>
              <dt>{t("automatic.run.now.faults")}</dt>
              <dd>{snapshot.counters.faults}</dd>
            </dl>
          </section>

          <RequirementsCard
            className="ar-section"
            requirements={snapshot.requirements}
          />

          {snapshot.scene_question && (
            <SceneCheck
              runId={runId}
              question={snapshot.scene_question}
              onAnswered={poll.refresh}
              terminalOnly={snapshot.scene_answer_terminal_only === true}
            />
          )}
          {shownCard && (
            <PendingCard
              runId={runId}
              card={shownCard}
              gone={!card}
              onResumeOpenChange={setResumeOpen}
              challenge={snapshot.challenge}
              terminalOnly={snapshot.resume_terminal_only === true}
              onLabelled={setPosted}
              onChanged={poll.refresh}
            />
          )}

          {subtaskLoop && (
            <SubtaskLoopView
              runId={runId}
              data={subtasks.data}
              error={subtasks.error}
              hiddenEpisodes={hiddenEpisodesOf(card)}
              progress={snapshot.subtask ?? null}
              provider={snapshot.subtask_provider ?? null}
              maxRetries={
                snapshot.requirements?.subtask_loop?.subtask_max_retries ?? null
              }
            />
          )}
          {subtaskLoop && (
            <RolloutSetsSection
              runId={runId}
              seq={snapshot.seq}
              hiddenEpisodes={hiddenEpisodesOf(card)}
            />
          )}

          <section className="ar-section" aria-labelledby="ar-graph-title">
            <h2 id="ar-graph-title">{t("automatic.run.graph")}</h2>
            {snapshot.reset_mode === "human_assisted" && (
              <p className="ar-muted">{t("automatic.run.graph.manual_note")}</p>
            )}
            {subtaskLoop && (
              <p className="ar-muted">
                {t("automatic.run.graph.subtask_note")}
              </p>
            )}
            <StateGraph
              state={snapshot.state}
              resetMode={snapshot.reset_mode}
            />
          </section>

          <section className="ar-section" aria-labelledby="ar-events-title">
            <h2 id="ar-events-title">{t("automatic.run.timeline.title")}</h2>
            <RunTimeline
              events={eventLog.events}
              blind={blind}
              loaded={eventLog.loaded}
              error={eventLog.error}
              onRetry={eventLog.retry}
            />
          </section>

          <section className="ar-section" aria-labelledby="ar-metrics-title">
            <h2 id="ar-metrics-title">{t("automatic.run.metrics.title")}</h2>
            {metrics.error && (
              <p className="ar-muted">
                {t("automatic.run.metrics.failed")} ({metrics.error})
              </p>
            )}
            {metrics.report && (
              <RunMetrics report={metrics.report} blind={blind} />
            )}
          </section>
        </>
      )}
      {dialog}
    </main>
  );
}

const STOP_ERRORS: Record<string, string> = {
  not_running: "automatic.run.result.not_running",
};
