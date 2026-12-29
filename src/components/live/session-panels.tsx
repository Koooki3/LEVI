"use client";
import Link from "next/link";
import { sessionHref, identityOf } from "./session-route";
import { resultIndexPath, resultMatches } from "./result-api";
import { useResults } from "./use-results";
import { ResultState } from "./session-results";
import type { ResultItem } from "./result-types";
import { useEffect, useState } from "react";
import { useLocale } from "@/components/levi-locale";
import { ago } from "@/components/pool/pool-progress";
import {
  clock,
  datasetOfSession,
  isLost,
  resetRemaining,
  shortDuration,
  sessionKeys,
  sortSessions,
  type FaultInfo,
} from "./live-logic";
import { Bot, OctagonAlert } from "lucide-react";
import { EmptyLine, Problem } from "@/components/pages-ui/feedback";
import {
  Badge,
  Button,
  ExpandableText,
  Icon,
  Progress,
  StatusDot,
  Tooltip,
  type Tone as DsTone,
} from "@/components/ds";
import type { Fr3Health, LiveSession } from "./types";
import { LiveRow, RowActions } from "./live-row";
import { LiveDeleteButton, ViewerAction } from "./management-actions";
import { sessionIsBusy } from "./live-filters";

export type Tone = "pass" | "warn" | "fail" | "";

const CHIP_TONE: Record<Tone, DsTone> = {
  pass: "success",
  warn: "warning",
  fail: "danger",
  "": "neutral",
};

/** A state as a badge (icon shape + colour + words). `live` marks a running
 * state with the breathing dot; `title` becomes a tooltip (hover and focus). */
export function Chip({
  tone = "",
  children,
  title,
  live = false,
}: {
  tone?: Tone;
  children: React.ReactNode;
  title?: string;
  live?: boolean;
}) {
  const chip = live ? (
    <StatusDot tone={CHIP_TONE[tone]} live>
      {children}
    </StatusDot>
  ) : (
    <Badge tone={CHIP_TONE[tone]}>{children}</Badge>
  );
  if (!title) return chip;
  return (
    <Tooltip content={title}>
      <span tabIndex={0} className="pg-badge-trigger">
        {chip}
      </span>
    </Tooltip>
  );
}

const SESSION_STATES: Record<string, [string, Tone]> = {
  standby: ["Standby", ""],
  homing: ["Returning home", ""],
  running: ["Running", "pass"],
  waiting_reset: ["Waiting for reset", ""],
  fault: ["Fault", "fail"],
  stopped: ["Stopped", "warn"],
  finished: ["Finished", "pass"],
  crashed: ["Crashed", "fail"],
};

export function SessionState({ state }: { state: string }) {
  const { t } = useLocale();
  const [label, tone] = SESSION_STATES[state] ?? [state, ""];
  return (
    <Chip tone={tone} live={state === "running"}>
      {t(label)}
    </Chip>
  );
}

/** The red banner: the user asked to see an FR3 fault at once. */
export function FaultBanner({
  fault,
  stale = false,
}: {
  fault: FaultInfo;
  /** The core is not answering: this is the last state it reported. */
  stale?: boolean;
}) {
  const { t } = useLocale();
  const faultKeys = sessionKeys(fault.sessions);
  if (!fault.active) return null;
  return (
    <section className="pg-live-banner" role="alert" aria-live="assertive">
      <strong>
        <Icon icon={OctagonAlert} size="md" />
        {fault.sessions.length > 0
          ? t("FR3 fault detected: the evaluation was interrupted")
          : t("FR3 red light")}
      </strong>
      <p>
        {fault.redLight
          ? t("The FR3 health monitor reports the red light.")
          : t("An evaluation session stopped because of a fault.")}{" "}
        {t(
          "The client does not move the robot after a fault. Clear the fault, then start the client again: it continues the run.",
        )}
      </p>
      {stale && (
        <p>
          <strong>
            {t("Last known state: the LEVI core is not answering.")}
          </strong>
        </p>
      )}
      {fault.sessions.length > 0 && fault.sessions.length <= 2 && (
        <p>
          {t("Session in fault")}:{" "}
          {fault.sessions.map((s, i) => (
            <span key={faultKeys[i]}>
              {i > 0 && ", "}
              <code>
                {s.group} / {s.task_folder}
              </code>
            </span>
          ))}
        </p>
      )}
      {fault.sessions.length > 2 && (
        <div className="pg-live-fault-summary">
          <p>
            {t("Session in fault")}:{" "}
            {fault.sessions.slice(0, 2).map((s, i) => (
              <span key={faultKeys[i]}>
                {i > 0 && ", "}
                <code>
                  {s.group} / {s.task_folder}
                </code>
              </span>
            ))}
          </p>
          <details className="pg-live-fault-more">
            <summary className="ds-focus">
              {t("Show all {n} faulted sessions").replace(
                "{n}",
                String(fault.sessions.length),
              )}
            </summary>
            <ul className="pg-live-fault-list">
              {fault.sessions.map((s, i) => (
                <li key={faultKeys[i]}>
                  <code>
                    {s.group} / {s.task_folder}
                  </code>
                </li>
              ))}
            </ul>
          </details>
        </div>
      )}
      {fault.reasons.length > 0 && (
        <ul className="pg-live-reasons">
          {fault.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  );
}

function outcomeLabel(outcome: string | null | undefined): string {
  switch (outcome) {
    case "unlabeled":
      return "Waiting for LEVI's verdict";
    case "aborted":
      return "Aborted";
    case "success":
      return "Success";
    case "failure":
      return "Failure";
    case "discarded":
      return "Discarded";
    default:
      return outcome || "—";
  }
}

/** Whether a dual-label session waits for the operator's label of the
 * episode just run (the client's reason "operator labelling episode N"),
 * not for Enter. */
export function operatorLabelling(session: LiveSession): boolean {
  return /^operator labelling\b/.test(session.reason ?? "");
}

/** The reset wait, counting down in the browser between polls. */
function ResetWait({ session }: { session: LiveSession }) {
  const { t } = useLocale();
  const [now, setNow] = useState(() => Date.now());
  const counting = session.state === "waiting_reset";
  useEffect(() => {
    if (!counting) return;
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") setNow(Date.now());
    }, 500);
    return () => clearInterval(timer);
  }, [counting]);
  const wait = session.reset_wait_s;
  const left = resetRemaining(session, now / 1000);
  // No countdown (a dual-label run): the operator labels the episode just
  // run, then starts the next one.
  if (wait == null && session.state === "waiting_reset")
    return (
      <>
        {operatorLabelling(session)
          ? t("the operator is labelling the episode")
          : t("the operator starts the next episode (Enter)")}
      </>
    );
  if (wait == null) return <>—</>;
  if (left == null) return <>{wait} s</>;
  if (left <= 0)
    return (
      <>
        {wait} s ·{" "}
        <span className="pg-live-bad">
          {t("the next episode should have started")}
        </span>
      </>
    );
  return (
    <>
      {wait} s · {t("next episode in")} <strong>{Math.ceil(left)} s</strong>
    </>
  );
}

export function SessionCard({
  session: s,
  open,
  onToggle,
  onChanged,
  detail = false,
  result,
}: {
  result?: ResultItem;
  session: LiveSession;
  detail?: boolean;
  open: boolean;
  onToggle: () => void;
  onChanged?: () => void;
}) {
  const { t } = useLocale();
  const ep = s.episode ?? {};
  const last = s.last_episode ?? {};
  const lost = isLost(s);
  const fault = s.state === "fault" || s.fault;
  const steps = ep.max_steps ? (ep.step ?? 0) / ep.max_steps : null;
  const inband = s.fr3 ?? {};
  const inbandProblems = [
    ...(inband.errors ?? []),
    ...(inband.reasons ?? []),
  ].slice(0, 4);
  const sessionTitle = `${s.group} / ${s.task_folder}`;
  // Expanded in the list: shown at once. On the session's own page: behind a
  // disclosure, below the progress.
  const metadata = (
    <dl className="pg-live-dl">
      <Field label={t("Run")}>
        {s.run_id ? <code>{s.run_id}</code> : t("manual session (no run)")}
      </Field>
      <Field label={t("Episode")}>
        {ep.no != null ? (
          <>
            {ep.no}
            {ep.target ? ` / ${ep.target}` : ""}
            {ep.counted != null && (
              <span className="pg-pool-muted">
                {" "}
                · {t("counted")} {ep.counted}
              </span>
            )}
          </>
        ) : (
          "—"
        )}
      </Field>
      <Field label={t("Steps")}>
        {ep.max_steps ? (
          <>
            <Progress
              className="pg-live-bar"
              value={Math.min(1, steps ?? 0) * 100}
              label={`${ep.step ?? 0} / ${ep.max_steps}`}
            />
          </>
        ) : (
          "—"
        )}
      </Field>
      <Field label={t("Policy")}>
        {s.policy?.config || s.policy?.checkpoint ? (
          <>
            <ExpandableText
              text={s.policy?.config || "—"}
              mono
              previewLength={48}
            />
            <br />
            <ExpandableText
              text={s.policy?.checkpoint || "—"}
              mono
              previewLength={48}
            />
          </>
        ) : (
          "—"
        )}
      </Field>
      <Field label={t("Most recent episode")}>
        {last.outcome || last.steps != null ? (
          <>
            {s.label_mode === "dual_label" &&
              (last.outcome === "success" || last.outcome === "failure") && (
                <>
                  <span className="pg-live-optag">
                    {t("Operator label")}
                  </span>{" "}
                </>
              )}
            {t(outcomeLabel(last.outcome))}
            {last.steps != null && ` · ${last.steps} ${t("steps")}`}
            {last.duration_s != null && ` · ${shortDuration(last.duration_s)}`}
            {last.ended_at != null && (
              <span className="pg-pool-muted"> · {clock(last.ended_at)}</span>
            )}
          </>
        ) : (
          "—"
        )}
      </Field>
      <Field label={t("Reset wait")}>
        <ResetWait session={s} />
      </Field>
      <Field label={t("Robot (client's view)")}>
        {inband.ok === false || inbandProblems.length > 0 ? (
          <span className="pg-live-bad">
            {inbandProblems.join("; ") || t("not OK")}
          </span>
        ) : inband.ok === true ? (
          <>
            {inband.robot_mode_name || t("OK")}
            {inband.source && (
              <span className="pg-pool-muted"> · {inband.source}</span>
            )}
          </>
        ) : (
          "—"
        )}
      </Field>
    </dl>
  );
  return (
    <LiveRow
      detail={detail}
      title={sessionTitle}
      subtitle={s.run_id || s.session_id || t("manual session (no run)")}
      icon={Bot}
      fault={!!fault}
      open={open}
      onToggle={onToggle}
      summary={
        <>
          <SessionState state={s.state} />
          {result && <ResultState item={result} />}
          {ep.no != null && (
            <span>
              {t("Episode")} {ep.no}
              {ep.target ? ` / ${ep.target}` : ""}
            </span>
          )}
          {s.label_mode === "dual_label" && (
            <Chip
              title={t(
                "Every episode gets the operator label (ground truth) and the agent label (automatic, unreviewed)",
              )}
            >
              {t("Dual labels")}
            </Chip>
          )}
          {lost && (
            <Chip tone="warn" title={t("No heartbeat from the client")}>
              {t("Lost contact")} · {ago(s.age_s, t)}
            </Chip>
          )}
        </>
      }
      actions={
        <RowActions
          name={sessionTitle}
          open={detail}
          primary={
            !detail && sessionHref(s) ? (
              <Link
                className="ds-btn ds-btn--secondary ds-btn--sm ds-focus"
                href={sessionHref(s)!}
                aria-label={`${t("Session details")}: ${sessionTitle}`}
              >
                {t("Session details")}
              </Link>
            ) : undefined
          }
        >
          {!detail && !sessionHref(s) && (
            <span className="pg-live-action-note">
              {t("This older session has no stable identifier.")}
            </span>
          )}
          {!detail && sessionHref(s) && (
            <Link
              className="ds-btn ds-btn--ghost ds-btn--sm ds-focus"
              href={`${sessionHref(s)}#session-statistics`}
            >
              {t("Performance statistics")}
            </Link>
          )}
          {!detail && sessionHref(s) && (
            <Link
              className="ds-btn ds-btn--ghost ds-btn--sm ds-focus"
              href={`${sessionHref(s)}#session-analysis`}
            >
              {t("Session analysis")}
            </Link>
          )}
          <ViewerAction
            url={s.viewer_url}
            status={s.view_status}
            updatedAt={s.updated_at}
            dataset={datasetOfSession(s)}
            onChanged={onChanged}
          />
          <LiveDeleteButton
            target={
              s.root && s.session_id
                ? {
                    kind: "session",
                    root: s.root,
                    group: s.group,
                    task_folder: s.task_folder,
                    session_id: s.session_id,
                    run_id: s.run_id,
                  }
                : null
            }
            title={`${sessionTitle} · ${s.run_id || s.session_id || ""}`}
            blocked={
              sessionIsBusy(s)
                ? t(
                    "A session that is in progress or waiting cannot be deleted.",
                  )
                : undefined
            }
            onChanged={onChanged}
          />
        </RowActions>
      }
    >
      {s.levi_enabled != null && (
        <div className="pg-live-chips">
          <Chip>
            {t(s.levi_enabled ? "LEVI labelling on" : "Manual labelling")}
          </Chip>
        </div>
      )}
      {s.prompt && (
        <div className="pg-live-prompt">
          <ExpandableText text={s.prompt} previewLength={56} />
        </div>
      )}
      {fault && (
        <Problem
          live={false}
          title={t("Fault")}
          why={s.reason || t("The session reports a fault.")}
        />
      )}
      {detail && (last.outcome || last.steps != null) && (
        <p className="pg-pool-muted">
          {t("Most recent episode")}: {t(outcomeLabel(last.outcome))}
          {last.steps != null && ` · ${last.steps} ${t("steps")}`}
        </p>
      )}
      {detail && ep.max_steps ? (
        <Progress
          className="pg-live-bar"
          value={Math.min(1, steps ?? 0) * 100}
          label={`${ep.step ?? 0} / ${ep.max_steps}`}
        />
      ) : null}
      {detail ? (
        <details className="pg-live-disclosure">
          <summary>{t("Session metadata and progress")}</summary>
          {metadata}
        </details>
      ) : (
        metadata
      )}
    </LiveRow>
  );
}

export function SessionsPanel({
  sessions,
  total = sessions.length,
  filterKey = "",
  resultTick = null,
  onChanged,
}: {
  sessions: LiveSession[];
  total?: number;
  /** Changes when the filters change: the list goes back to its first page,
   * while open rows stay open. */
  filterKey?: string;
  /** Changes when the result index should be read again (every 30 s on the
   * live page), so a result published while the page is open appears. */
  resultTick?: number | null;
  onChanged?: () => void;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(0);
  const [shownFilterKey, setShownFilterKey] = useState(filterKey);
  if (shownFilterKey !== filterKey) {
    setShownFilterKey(filterKey);
    setPage(0);
  }
  const resultRequest = useResults(resultIndexPath(), resultTick);
  // A refresh clears the request's data while it runs; the row badges keep the
  // last index until the new one arrives instead of flashing away.
  const [resultItems, setResultItems] = useState<ResultItem[]>([]);
  const fresh =
    resultRequest.data && "items" in resultRequest.data
      ? resultRequest.data.items
      : null;
  const resultFailed = !!resultRequest.error;
  useEffect(() => {
    if (fresh) setResultItems(fresh);
    else if (resultFailed) setResultItems([]);
  }, [fresh, resultFailed]);
  sessions = sortSessions(sessions);
  const pages = Math.ceil(sessions.length / 6);
  const current = Math.min(page, Math.max(0, pages - 1));
  const cardKeys = sessionKeys(sessions);
  return (
    <section className="pg-live-section" aria-labelledby="live-sessions">
      <h2 id="live-sessions">
        {t("Evaluation sessions")}{" "}
        <span className="pg-pool-muted">
          ({sessions.length} / {total})
        </span>
      </h2>
      {sessions.length === 0 ? (
        <EmptyLine icon={Bot}>
          {t(
            total > 0
              ? "No evaluation sessions match these filters."
              : "No evaluation session is reporting. The evaluation client writes one status file per model and task folder while it runs.",
          )}
        </EmptyLine>
      ) : (
        <div className="pg-live-cards">
          {sessions.slice(current * 6, current * 6 + 6).map((s, j) => {
            const i = current * 6 + j;
            return (
              <SessionCard
                key={cardKeys[i]}
                session={s}
                result={resultItems.find((item) => {
                  const identity = identityOf(s);
                  return identity && resultMatches(item, identity);
                })}
                open={open.has(cardKeys[i])}
                onToggle={() =>
                  setOpen((previous) => {
                    const next = new Set(previous);
                    if (next.has(cardKeys[i])) next.delete(cardKeys[i]);
                    else next.add(cardKeys[i]);
                    return next;
                  })
                }
                onChanged={onChanged}
              />
            );
          })}
        </div>
      )}
      {pages > 1 && (
        <nav
          className="pg-live-pagination"
          aria-label={t("Evaluation session pages")}
        >
          <Button
            size="sm"
            disabled={current === 0}
            onClick={() => setPage(current - 1)}
          >
            {t("Previous")}
          </Button>
          <span aria-live="polite">
            {t("Page {page} of {pages}")
              .replace("{page}", String(current + 1))
              .replace("{pages}", String(pages))}
          </span>
          <Button
            size="sm"
            disabled={current + 1 >= pages}
            onClick={() => setPage(current + 1)}
          >
            {t("Next")}
          </Button>
        </nav>
      )}
    </section>
  );
}

function YesNo({ value }: { value: boolean | null | undefined }) {
  const { t } = useLocale();
  if (value == null) return <>—</>;
  return value ? (
    <>{t("Yes")}</>
  ) : (
    <span className="pg-live-bad">{t("No")}</span>
  );
}

export function Fr3Panel({
  fr3,
  stale = false,
  staleWhy = "core",
}: {
  fr3: Fr3Health | null | undefined;
  /** What is shown is the last state read, not a current one. */
  stale?: boolean;
  /** Why it is not current: the core is not answering, or only the session
   * list is (and the service, the other source, is stopped). */
  staleWhy?: "core" | "sessions";
}) {
  const { t } = useLocale();
  const state = fr3?.state;
  const [label, tone, note]: [string, Tone, string] =
    state === "red"
      ? [
          "Red light",
          "fail",
          "The robot reports an error or a stopped controller.",
        ]
      : state === "ok"
        ? ["OK", "pass", "No error reported by the robot."]
        : state === "offline"
          ? [
              "Monitor offline",
              "warn",
              "The health monitor stopped updating. This is not a red light: the page cannot tell. The evaluation client still watches the robot on its own (see each session).",
            ]
          : [
              "Monitor not running",
              "warn",
              "There is no health file. Start the FR3 health monitor in the ROS terminal to see the robot's state here.",
            ];
  return (
    <section
      className={`pg-live-section${state === "red" ? " fault" : ""}`}
      aria-labelledby="live-fr3"
    >
      <h2 id="live-fr3">{t("FR3 robot arm")}</h2>
      <div className="pg-live-chips">
        {stale ? (
          // A red light stays red when it is the last thing known: it never
          // turns into "Unknown" because a read failed.
          state === "red" ? (
            <Chip tone="fail">{t("Last known: Red light")}</Chip>
          ) : (
            <Chip>{t("Unknown")}</Chip>
          )
        ) : (
          <Chip tone={tone}>{t(label)}</Chip>
        )}
        {fr3?.age_s != null && state !== "missing" && !stale && (
          <span className="pg-pool-muted">
            {t("Updated")} {ago(fr3.age_s, t)}
          </span>
        )}
      </div>
      <p className="pg-pool-hint">
        {stale
          ? t(
              staleWhy === "core"
                ? "This page cannot reach the LEVI core, so it cannot read the robot's state. Watch the robot itself."
                : "The session list is not answering, so this page cannot read the robot's state right now. Watch the robot itself.",
            )
          : t(note)}
      </p>
      {state && state !== "missing" && (!stale || state === "red") && (
        <dl className="pg-live-dl">
          <Field label={t("Robot mode")}>
            {fr3?.robot_mode_name || "—"}
            {fr3?.robot_mode != null && (
              <span className="pg-pool-muted"> ({fr3.robot_mode})</span>
            )}
          </Field>
          <Field label={t("Hardware active")}>
            <YesNo value={fr3?.hardware_active} />
          </Field>
          <Field label={t("Controller active")}>
            <YesNo value={fr3?.controller_active} />
          </Field>
          <Field label={t("Current errors")}>
            {fr3?.current_errors?.length ? (
              <span className="pg-live-bad">
                {fr3.current_errors.join(", ")}
              </span>
            ) : (
              t("none")
            )}
          </Field>
          {fr3?.last_motion_errors && fr3.last_motion_errors.length > 0 && (
            <Field label={t("Last motion errors")}>
              {fr3.last_motion_errors.join(", ")}
            </Field>
          )}
          {fr3?.command_success_rate != null && (
            <Field label={t("Command success rate")}>
              {(fr3.command_success_rate * 100).toFixed(0)}%
            </Field>
          )}
        </dl>
      )}
      {fr3?.reasons &&
        fr3.reasons.length > 0 &&
        (!stale || state === "red") && (
          <>
            <h3 className="pg-live-sub">{t("Reasons")}</h3>
            <ul className="pg-live-reasons">
              {fr3.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </>
        )}
    </section>
  );
}
