"use client";
import "@/components/pages-ui/pages.css";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { T, useLocale } from "@/components/levi-locale";
import { leviApi } from "@/components/levi-api";
import { useConfirmAction } from "@/components/shell/confirm";
import { ConversionWizard } from "@/components/conversion/conversion-wizard";
import { FormatsTable } from "@/components/conversion/formats-table";
import { JobProgress } from "@/components/conversion/job-progress";
import type { Job } from "@/components/conversion/types";
import { DatasetFormatBadge } from "@/components/dataset-format";
import {
  ArrowRight,
  ArrowUpRight,
  Database,
  FolderInput,
  History,
  Lock,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  Badge,
  Button,
  EmptyState,
  Icon,
  Skeleton,
  Tooltip,
} from "@/components/ds";
import {
  EmptyLine,
  Note,
  RequestProblem,
} from "@/components/pages-ui/feedback";
import { useColon, useServerText } from "@/components/pages-ui/messages";
import type {
  CatalogEntry,
  LinkedWorkspace,
} from "@/types/dataset-format.types";
import { LINKED_REASON } from "@/utils/linkedDataset";
/**
 * A raw `fetch` resolves for a 4xx/5xx too: turn one into the error
 * `action()` reports, with the server's own reason when it gave one.
 */
async function ensureOk(response: Response): Promise<Response> {
  if (response.ok) return response;
  const data = await response
    .json()
    .catch(() => ({ detail: `HTTP ${response.status}` }));
  throw new Error(
    typeof data?.detail === "string"
      ? data.detail
      : data?.detail
        ? JSON.stringify(data.detail)
        : `HTTP ${response.status}`,
  );
}
type Local = CatalogEntry;
type SyncChange = {
  time: number;
  kind: "added" | "removed" | "updated" | "rebuilding" | "failed" | "skipped";
  name: string;
  detail: string;
};
type SyncStatus = {
  enabled: boolean;
  running: boolean;
  interval_seconds: number;
  last_scan: number | null;
  last_error: string | null;
  pending: string[];
  changes: SyncChange[];
};
type Catalog = {
  local: Local[];
  workspace: string;
  conversion_available: boolean;
  stages: string[];
  /** The live evaluation workspaces whose datasets are listed read-only. */
  linked?: LinkedWorkspace[];
};
const JOB_TONE: Record<string, "success" | "warning" | "danger" | "info"> = {
  succeeded: "success",
  running: "info",
  queued: "info",
  failed: "danger",
  cancelled: "warning",
  interrupted: "warning",
};
/** Position of a task status in JOB_TONE's order; unknown ones last. */
function statusRank(status: string): number {
  const order = Object.keys(JOB_TONE);
  const i = order.indexOf(status);
  return i < 0 ? order.length : i;
}

export default function Workbench() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [path, setPath] = useState("");
  const [source, setSource] = useState("");
  // "Convert in the Workbench" links from the viewer pass ?source=<path>.
  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("source");
    if (wanted) setSource(wanted);
  }, []);
  const [stage, setStage] = useState("summary");
  const [fps, setFps] = useState(10);
  const [sourceFps, setSourceFps] = useState(30);
  const [output, setOutput] = useState("");
  const [options, setOptions] = useState("{}");
  const [plan, setPlan] = useState<Job | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState("");
  // What the failed action was trying to do (the error box's title).
  const [errorWhat, setErrorWhat] = useState("The request did not complete");
  // The last read of the page's state failed (null: the answer is unknown).
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const { t } = useLocale();
  const serverText = useServerText();
  const colon = useColon();
  const confirm = useConfirmAction();
  const [sync, setSync] = useState<SyncStatus | null>(null);
  const [filter, setFilter] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [showAllJobs, setShowAllJobs] = useState(false);
  const refresh = useCallback(async () => {
    const [c, j, st] = await Promise.all([
      leviApi<Catalog>("catalog"),
      leviApi<Job[]>("jobs"),
      leviApi<SyncStatus>("sync").catch(() => null),
    ]);
    setCatalog(c);
    setJobs(j);
    setSync(st);
    setLoadError("");
  }, []);
  const reload = useCallback(
    () =>
      refresh().catch((e) =>
        setLoadError(e instanceof Error ? e.message : String(e)),
      ),
    [refresh],
  );
  // Poll every second while anything runs (live progress), else every 4 s.
  const active = jobs.some(
    (j) => j.status === "running" || j.status === "queued",
  );
  // One read at a time, and none while the tab is hidden: a slow service
  // must not collect a queue of overlapping reads (1 per second while a job
  // runs), and a background tab need not poll at all.
  const reading = useRef(false);
  const poll = useCallback(async () => {
    if (reading.current) return;
    reading.current = true;
    try {
      await reload();
    } finally {
      reading.current = false;
    }
  }, [reload]);
  useEffect(() => {
    void poll();
  }, [poll]);
  useEffect(() => {
    const timer = setInterval(
      () => {
        if (document.visibilityState !== "hidden") void poll();
      },
      active ? 1000 : 4000,
    );
    // Coming back to the tab shows the current state at once.
    const onVisible = () => {
      if (document.visibilityState === "visible") void poll();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [poll, active]);
  const loading = catalog === null && !loadError;
  // What the page shows as the service's state is only as fresh as the last
  // read: after a failed read it is unknown, not what it was before.
  const known = catalog !== null && !loadError;
  const syncNow = known ? sync : null;
  const canPlan = known && !!catalog?.conversion_available;
  /** The advanced options box is JSON; say so when it is not. */
  function parseOptions(text: string): unknown {
    try {
      return JSON.parse(text);
    } catch {
      throw new Error(t("The conversion options are not valid JSON."));
    }
  }
  async function action(
    fn: () => Promise<unknown>,
    what = "The request did not complete",
  ) {
    setError("");
    setErrorWhat(what);
    setBusy(true);
    try {
      await fn();
      // The action worked; a failed re-read is the load error's to report
      // (it says the page cannot read the state), not this action's.
      void reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  // The list: a person's own datasets first, the read-only live ones after;
  // one page of rows unless a filter is typed or "show all" is pressed.
  const DATASET_PAGE = 12;
  const everyDataset = catalog?.local ?? [];
  // The filter box exists only for a longer list; with it gone a stale filter
  // must not keep hiding rows.
  const filterOn = everyDataset.length > DATASET_PAGE / 2;
  const query = filterOn ? filter.trim().toLowerCase() : "";
  const matching = [...everyDataset]
    .sort((a, b) => Number(!!a.linked) - Number(!!b.linked))
    .filter(
      (d) =>
        !query ||
        `${d.name} ${d.linked ? d.linked.workspace : d.path}`
          .toLowerCase()
          .includes(query),
    );
  const shownDatasets =
    query || showAll ? matching : matching.slice(0, DATASET_PAGE);
  const linkedCount = everyDataset.filter((d) => d.linked).length;
  // Task history: the newest page of tasks, with the totals by outcome. A job
  // id starts with its start time, so the list is newest first whatever the
  // outcome: a failure sits among the successes by time instead of above all
  // of them.
  const JOB_PAGE = 8;
  const history = jobs
    .filter((j) => j.status !== "planned")
    .sort((a, b) => b.id.localeCompare(a.id, undefined, { numeric: true }));
  // A task that needs a look (failed, interrupted, still running) is always
  // on the first page; the newest finished ones fill the rest of it.
  const attention = history.filter((j) => j.status !== "succeeded");
  const room = Math.max(0, JOB_PAGE - attention.length);
  const onFirstPage = new Set([
    ...attention,
    ...history.filter((j) => j.status === "succeeded").slice(0, room),
  ]);
  const firstPage = history.filter((j) => onFirstPage.has(j));
  const shownJobs = showAllJobs ? history : firstPage;
  const jobTotals = history.reduce<Record<string, number>>((m, j) => {
    m[j.status] = (m[j.status] ?? 0) + 1;
    return m;
  }, {});
  return (
    <main className="ds-root ds-page pg-workbench">
      <h1>
        <T>From raw capture to reviewed data.</T>
      </h1>
      <p>
        <T>
          Register local datasets, inspect conversion plans, and follow every
          task through its logs. New outputs preserve the original capture.
        </T>
      </p>
      {loadError && (
        <RequestProblem
          action="The page could not read LEVI's state"
          message={loadError}
          live={false}
          onRetry={() => void reload()}
        />
      )}
      {error && <RequestProblem action={errorWhat} message={error} />}
      <div className="pg-pool-strip">
        <span>
          <strong>
            <T>Training pool</T>
          </strong>
          {colon}
          <T>
            Every dataset on this machine by task: compose tasks in order,
            preview, export for π0.5 or RECAP and send it to a training machine.
          </T>
        </span>
        <Link
          className="ds-btn ds-btn--secondary ds-btn--sm ds-focus"
          href="/pool"
        >
          <T>Open the training pool</T>
          <Icon icon={ArrowRight} />
        </Link>
      </div>
      <section className="pg-box">
        <h2>
          <T>Local datasets</T>
        </h2>
        {everyDataset.length > 0 && (
          <p className="pg-count">
            {t("workbench.datasets.counts")
              .replace("{own}", String(everyDataset.length - linkedCount))
              .replace("{linked}", String(linkedCount))}
          </p>
        )}
        <form
          className="pg-row"
          onSubmit={(e) => {
            e.preventDefault();
            void action(async () => {
              await leviApi("catalog", { path });
              setPath("");
            }, "The dataset was not registered");
          }}
        >
          <input
            className="ds-input ds-focus grow"
            aria-label={t("Dataset directory")}
            placeholder={t("workbench.register.placeholder")}
            value={path}
            required
            onChange={(e) => setPath(e.target.value)}
          />
          <Button type="submit" icon={FolderInput} disabled={busy}>
            <T>Register & browse</T>
          </Button>
        </form>
        <p className="pg-mt-3 pg-small">
          <T>LeRobot dataset (meta/info.json) or raw capture directory</T>
          {" · "}
          <T>Workspace</T>
          {colon}
          <code>{catalog?.workspace || "…"}</code>
        </p>
        <div className="pg-sync-bar">
          <Badge
            tone={
              !syncNow
                ? "neutral"
                : syncNow.last_error
                  ? "danger"
                  : syncNow.running
                    ? "success"
                    : "warning"
            }
          >
            {t(
              !syncNow
                ? "Auto-sync: cannot tell right now"
                : !syncNow.enabled
                  ? "Auto-sync off"
                  : syncNow.running
                    ? "Auto-sync on"
                    : "Auto-sync paused",
            )}
          </Badge>
          <span>
            <T>
              New, changed and removed datasets in the workspace are picked up
              automatically.
            </T>
          </span>
          {syncNow?.last_scan && (
            <span className="tabular">
              {t("Last checked")}{" "}
              {new Date(syncNow.last_scan * 1000).toLocaleTimeString()}
            </span>
          )}
          {syncNow && syncNow.pending.length > 0 && (
            <span>
              {syncNow.pending.length} {t("waiting for copying to finish")}
            </span>
          )}
          <Button
            size="sm"
            icon={RefreshCw}
            disabled={busy || !known}
            aria-describedby={known ? undefined : "wb-sync-why"}
            onClick={() =>
              void action(() => leviApi("sync", {}), "The sync did not run")
            }
          >
            <T>Sync now</T>
          </Button>
          {!known && (
            <span id="wb-sync-why" className="pg-small">
              {t("Sync is off until the page can read LEVI's state.")}
            </span>
          )}
        </div>
        {syncNow?.last_error && (
          <RequestProblem
            action="Auto-sync stopped on an error"
            message={syncNow.last_error}
            fix={t("Press Sync now to try again.")}
          />
        )}
        {syncNow && syncNow.changes.length > 0 && (
          <details className="pg-sync-changes">
            <summary className="">
              <T>Recent workspace changes</T> ({syncNow.changes.length})
            </summary>
            <ul>
              {syncNow.changes.slice(0, 15).map((c) => (
                <li key={`${c.time}-${c.name}-${c.kind}`}>
                  <span className="tabular">
                    {new Date(c.time * 1000).toLocaleTimeString()}
                  </span>{" "}
                  <strong>{t(`sync.${c.kind}`)}</strong> {c.name}
                  {c.detail ? ` — ${serverText(c.detail)}` : ""}
                </li>
              ))}
            </ul>
          </details>
        )}
        {known &&
          (catalog?.linked ?? []).map((link) => (
            <Note key={`${link.kind}:${link.workspace}`}>
              {t(
                "Datasets of the live evaluation workspace {workspace} ({count}) are listed below, read-only. They are not copied, and the live service does not need to be running to view them.",
              )
                .replace("{workspace}", link.workspace)
                .replace("{count}", String(link.datasets))}
            </Note>
          ))}
        {loading && (
          <div className="pg-gap-top pg-loading-stack" aria-busy="true">
            <span className="sr-only" role="status">
              {t("Loading…")}
            </span>
            <Skeleton height={56} radius="md" />
            <Skeleton height={56} radius="md" />
            <Skeleton height={56} radius="md" />
          </div>
        )}
        {filterOn && (
          <div className="pg-row pg-gap-top">
            <input
              className="ds-input ds-focus grow"
              type="search"
              aria-label={t("workbench.datasets.filter")}
              placeholder={t("workbench.datasets.filter")}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
        )}
        {catalog && matching.length !== 0 && (
          <div className="ds-table-wrap pg-gap-top">
            <table className="ds-table ds-table--compact pg-datasets">
              <thead>
                <tr>
                  <th>
                    <T>Dataset</T>
                  </th>
                  <th>
                    <T>Format & version</T>
                  </th>
                  <th>
                    <T>Episodes</T>
                  </th>
                  <th>
                    <span className="sr-only">
                      <T>Actions</T>
                    </span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shownDatasets.map((d) => (
                  <tr key={d.id}>
                    <td>
                      {d.kind !== "raw" || d.view_status === "ready" ? (
                        <Link href={`/${d.id}`}>
                          <T>{d.name}</T>
                          <Icon icon={ArrowUpRight} />
                        </Link>
                      ) : (
                        <span>{d.name}</span>
                      )}
                      {d.view_status === "failed" && d.view_error && (
                        <p className="pg-small pg-fix">
                          {serverText(d.view_error)}
                        </p>
                      )}
                      {d.linked ? (
                        <p className="pg-small pg-break">
                          <Badge tone="info" icon={Lock}>
                            {t("Live evaluation · read-only")}
                          </Badge>{" "}
                          {t(
                            "From the live evaluation workspace {workspace}",
                          ).replace("{workspace}", d.linked.workspace)}
                        </p>
                      ) : (
                        <p className="pg-small pg-break">
                          <T>{d.path}</T>
                        </p>
                      )}
                    </td>
                    <td className="pg-format-cell">
                      <DatasetFormatBadge format={d.format} />
                    </td>
                    <td className="ds-num" data-label={t("Episodes")}>
                      {d.format?.episodes ?? d.info?.total_episodes ?? "—"}
                    </td>
                    <td>
                      <div className="pg-row-actions">
                        <Button
                          size="sm"
                          disabled={!!d.linked}
                          aria-label={`${t("Use as input")}: ${d.name}`}
                          aria-describedby={
                            d.linked ? `wb-linked-why-${d.name}` : undefined
                          }
                          onClick={() => setSource(d.path)}
                        >
                          <T>Use as input</T>
                        </Button>
                        {d.linked ? (
                          <>
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={Trash2}
                              disabled
                              aria-label={`${t("Unregister")}: ${d.name}`}
                              aria-describedby={`wb-linked-why-${d.name}`}
                            >
                              <T>Unregister</T>
                            </Button>
                            <span
                              id={`wb-linked-why-${d.name}`}
                              className="sr-only"
                            >
                              {t(LINKED_REASON)}
                            </span>
                          </>
                        ) : (
                          <Tooltip
                            content={t(
                              "Remove from the list. Files, annotations and review flags are kept.",
                            )}
                          >
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={Trash2}
                              aria-label={`${t("Unregister")}: ${d.name}`}
                              onClick={async () => {
                                if (
                                  await confirm({
                                    title: t(
                                      "Remove {name} from the list?",
                                    ).replace("{name}", d.name),
                                    description: t(
                                      "Remove this dataset from the list? Its files, annotations and review flags stay on disk. If it is still in the workspace, auto-sync will add it back.",
                                    ),
                                    confirmLabel: t("Unregister"),
                                  })
                                )
                                  void action(
                                    async () =>
                                      ensureOk(
                                        await fetch(
                                          `/api/levi/catalog/${encodeURIComponent(d.name)}`,
                                          { method: "DELETE" },
                                        ),
                                      ),
                                    "The dataset was not removed from the list",
                                  );
                              }}
                            >
                              <T>Unregister</T>
                            </Button>
                          </Tooltip>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {catalog && matching.length === 0 && everyDataset.length > 0 && (
          <p className="pg-small pg-mt-3" role="status">
            {t("workbench.datasets.none").replace("{query}", filter.trim())}
          </p>
        )}
        {!query && matching.length > DATASET_PAGE && (
          <div className="pg-row pg-mt-3">
            <Button size="sm" onClick={() => setShowAll((v) => !v)}>
              {showAll
                ? t("workbench.datasets.fewer")
                : t("workbench.datasets.all").replace(
                    "{count}",
                    String(matching.length),
                  )}
            </Button>
            <span className="pg-small" role="status">
              {t("workbench.datasets.showing")
                .replace("{shown}", String(shownDatasets.length))
                .replace("{total}", String(matching.length))}
            </span>
          </div>
        )}
        {catalog && catalog.local.length === 0 && (
          <EmptyState
            icon={Database}
            title={t("No local datasets registered yet.")}
            description={t(
              "Enter a LeRobot dataset or a raw capture folder above and press Register & browse.",
            )}
          />
        )}
      </section>
      <section className="pg-box">
        <div className="pg-row pg-between">
          <h2>
            <T>Conversion pipeline</T>
          </h2>
          <Badge
            tone={
              !known || !catalog
                ? "neutral"
                : catalog.conversion_available
                  ? "success"
                  : "warning"
            }
          >
            <T>
              {!known || !catalog
                ? "Cannot tell right now"
                : catalog.conversion_available
                  ? "Built in"
                  : "Install ffmpeg"}
            </T>
          </Badge>
        </div>
        <p>
          <T>
            Inspect an input to see which requirements it meets and which
            exports it supports, then choose an export and run it. Sources are
            never modified.
          </T>
        </p>
        <FormatsTable />
        <ConversionWizard
          jobs={jobs}
          refresh={refresh}
          available={known && catalog ? !!catalog.conversion_available : null}
          source={source}
          onSourceChange={setSource}
        />
      </section>
      <section className="pg-box">
        <details>
          <summary className="">
            <T>Single stages (advanced)</T>
          </summary>
          <p>
            <T>
              Run one stage at a time. Review diagnostics and logs before
              continuing. Timestamp and task fixes create a full copy first.
            </T>
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void action(
                async () =>
                  setPlan(
                    await leviApi<Job>("jobs/plan", {
                      source,
                      stage,
                      fps,
                      source_fps: sourceFps,
                      options: parseOptions(options),
                      ...(output.trim() ? { output: output.trim() } : {}),
                    }),
                  ),
                "The command could not be previewed",
              );
            }}
          >
            <label className="pg-block pg-mt-5 pg-small">
              <T>Input directory</T>
              <input
                className="ds-input ds-focus pg-full pg-mt-2"
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                  setPlan(null);
                }}
                required
                placeholder={t(
                  "Raw capture or previous stage output directory",
                )}
              />
            </label>
            <label className="pg-block pg-mt-4 pg-small">
              <T>Output directory (optional)</T>
              <input
                className="ds-input ds-focus pg-full pg-mt-2"
                value={output}
                onChange={(e) => {
                  setOutput(e.target.value);
                  setPlan(null);
                }}
                placeholder={t(
                  "Leave blank to auto-name by job ID under LEVI_WORKSPACE",
                )}
              />
            </label>
            <div className="pg-row pg-mt-4">
              <select
                aria-label={t("Conversion stage")}
                className="ds-input ds-focus grow"
                value={stage}
                onChange={(e) => {
                  setStage(e.target.value);
                  setPlan(null);
                }}
              >
                {(catalog?.stages || ["stage-preview"])
                  .filter((s) => s !== "pipeline" && s !== "inspect")
                  .map((s) => (
                    <option key={s} value={s}>
                      {t(s)}
                    </option>
                  ))}
              </select>
              {["images", "pipeline", "fps"].includes(stage) && (
                <label className="pg-small">
                  <T>Source FPS</T>{" "}
                  <input
                    className="ds-input ds-focus pg-w-num"
                    type="number"
                    min="1"
                    max="240"
                    value={sourceFps}
                    onChange={(e) => {
                      setSourceFps(Number(e.target.value));
                      setPlan(null);
                    }}
                  />
                </label>
              )}
              <label className="pg-small">
                <T>FPS </T>
                <input
                  className="ds-input ds-focus pg-w-num"
                  type="number"
                  min="1"
                  max="240"
                  value={fps}
                  onChange={(e) => {
                    setFps(Number(e.target.value));
                    setPlan(null);
                  }}
                />
              </label>
              <Button
                type="submit"
                disabled={busy || !canPlan}
                aria-describedby={canPlan ? undefined : "wb-plan-why"}
              >
                <T>Preview command</T>
              </Button>
            </div>
            {!canPlan && (
              <p id="wb-plan-why" className="pg-small pg-mt-2">
                {t(
                  known
                    ? "Previewing a command needs ffmpeg, which was not found."
                    : "Previewing is off until the page can read LEVI's state.",
                )}
              </p>
            )}
            <details className="pg-mt-5">
              <summary className="">
                <T>Advanced conversion options</T>
              </summary>
              <p className="pg-my-3 pg-small">
                <T>
                  JSON options: camera mapping, task mapping, excluded demo
                  paths, orientation, action mode and quality thresholds.
                </T>{" "}
                <Link href="/guide">
                  <T>Guide</T>
                  <Icon icon={ArrowUpRight} />
                </Link>
              </p>
              <textarea
                aria-label={t("Conversion options JSON")}
                className="ds-input ds-focus pg-full pg-mono pg-small"
                rows={8}
                value={options}
                onChange={(e) => {
                  setOptions(e.target.value);
                  setPlan(null);
                }}
              />
            </details>
          </form>
          {plan && (
            <div className="pg-mt-6">
              <h3>
                <T>Review this plan</T>
              </h3>
              <pre>{plan.argv.map((arg) => JSON.stringify(arg)).join(" ")}</pre>
              <p className="pg-my-3">
                <T>New output</T>: <T>{plan.output}</T>
              </p>
              <Button
                icon={Play}
                disabled={busy}
                onClick={() =>
                  void action(async () => {
                    await leviApi(`jobs/${plan.id}/run`, {});
                    setPlan(null);
                  }, "The plan did not start")
                }
              >
                <T>Run this plan</T>
              </Button>
            </div>
          )}
        </details>
      </section>
      <section className="pg-box">
        <h2>
          <T>Task history & logs</T>
        </h2>
        {jobs.every((j) => j.status === "planned") && (
          <EmptyLine icon={History}>
            {t("No conversion has run yet. Runs and their logs appear here.")}
          </EmptyLine>
        )}
        {history.length > 0 && (
          <p className="pg-count" role="status">
            {t("workbench.history.totals")
              .replace("{total}", String(history.length))
              .replace(
                "{outcomes}",
                // A fixed order (JOB_TONE's), so the line does not reshuffle
                // as tasks finish.
                Object.entries(jobTotals)
                  .sort(([a], [b]) => statusRank(a) - statusRank(b))
                  .map(([status, n]) => `${n} ${t(status)}`)
                  .join(" · "),
              )}
          </p>
        )}
        {shownJobs.map((j) => (
          <details key={j.id} className="pg-history-item">
            <summary>
              <Badge tone={JOB_TONE[j.status] ?? "neutral"} className="pg-mr-3">
                <T>{j.status}</T>
              </Badge>
              <T>{j.stage}</T>
              <code className="pg-ml-3 pg-small">
                <T>{j.id}</T>
              </code>
            </summary>
            <JobProgress job={j} />
            {j.error && (
              <RequestProblem
                action="The conversion did not finish"
                message={j.error}
                fix={t("Open the log below for the step that failed.")}
              />
            )}
            <details>
              <summary className="pg-small">
                <T>Log</T>
              </summary>
              <pre>{j.log || t("Waiting for logs…")}</pre>
            </details>
            {j.exit_code !== undefined && (
              <p>
                <T>Exit code</T>: {j.exit_code}
              </p>
            )}
            {j.result && (
              <details>
                <summary>
                  <T>Structured report</T>
                </summary>
                <pre>{JSON.stringify(j.result, null, 2)}</pre>
              </details>
            )}
            <div className="pg-row pg-mt-4">
              <Button
                disabled={j.status !== "succeeded" || !j.output_exists}
                onClick={() => {
                  setSource(j.output);
                  setPlan(null);
                }}
              >
                <T>Use output as next input</T>
              </Button>
              {j.dataset && (
                <Link
                  className="ds-btn ds-btn--secondary ds-focus"
                  href={`/${j.dataset}`}
                >
                  <T>Review converted dataset</T>
                  <Icon icon={ArrowUpRight} />
                </Link>
              )}
            </div>
          </details>
        ))}
        {firstPage.length < history.length && (
          <div className="pg-row pg-mt-3">
            <Button size="sm" onClick={() => setShowAllJobs((v) => !v)}>
              {showAllJobs
                ? t("workbench.datasets.fewer")
                : t("workbench.history.all").replace(
                    "{count}",
                    String(history.length),
                  )}
            </Button>
          </div>
        )}
      </section>
      <p>
        <T>
          Review flags are saved per dataset. Export a review manifest from the
          viewer to hand off excluded episode IDs and notes.
        </T>
      </p>
    </main>
  );
}
