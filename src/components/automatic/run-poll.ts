"use client";
// Polling for the run window and the run list. Read-only GETs: 2 s while a run
// goes on, far less in a hidden tab (and an immediate refresh when it comes
// back), doubling after a failure. Nothing is polled once the page is closed.
import { useCallback, useEffect, useRef, useState } from "react";
import { AutomaticApiError, automaticApi } from "./api";
import { nextPollDelay } from "./run-logic";
import type {
  MetricsReport,
  RolloutsResponse,
  RunEvent,
  RunSnapshot,
  RunSummary,
  SubtasksResponse,
} from "./types";

export interface Polled<T> {
  data: T | null;
  /** The last error text, "" when the last request worked. */
  error: string;
  /** HTTP status of the last failed request (0: no answer). */
  status: number;
  failures: number;
  lastOk: number | null;
  refresh: () => void;
}

function usePolled<T>(
  load: (signal: AbortSignal) => Promise<T>,
  stateOf: (value: T | null) => string | undefined,
  key: string,
): Polled<T> {
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [failures, setFailures] = useState(0);
  const [status, setStatus] = useState(0);
  const [lastOk, setLastOk] = useState<number | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;
  const stateRef = useRef(stateOf);
  stateRef.current = stateOf;
  const refresh = useCallback(() => setRevision((n) => n + 1), []);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    let failed = 0;
    let latest: T | null = null;
    const hidden = () => document.visibilityState === "hidden";
    const schedule = () => {
      if (stopped) return;
      timer = setTimeout(
        () => void tick(),
        nextPollDelay({
          hidden: hidden(),
          state: stateRef.current(latest),
          failures: failed,
        }),
      );
    };
    async function tick() {
      if (stopped) return;
      controller = new AbortController();
      try {
        const value = await loadRef.current(controller.signal);
        if (stopped) return;
        latest = value;
        failed = 0;
        setData(value);
        setError("");
        setStatus(0);
        setFailures(0);
        setLastOk(Date.now());
      } catch (caught) {
        if (stopped || (caught as Error)?.name === "AbortError") return;
        failed += 1;
        setError(caught instanceof Error ? caught.message : String(caught));
        setStatus(caught instanceof AutomaticApiError ? caught.status : 0);
        setFailures(failed);
      }
      schedule();
    }
    const onVisible = () => {
      if (stopped || hidden()) return;
      clearTimeout(timer);
      controller?.abort();
      void tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      controller?.abort();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [key, revision]);

  return { data, error, status, failures, lastOk, refresh };
}

export function useRunList(): Polled<RunSummary[]> {
  return usePolled<RunSummary[]>(
    async (signal) => (await automaticApi.runs(signal)).runs,
    () => undefined,
    "runs",
  );
}

export function useRunSnapshot(runId: string): Polled<RunSnapshot> {
  return usePolled<RunSnapshot>(
    (signal) => automaticApi.snapshot(runId, signal),
    (value) => value?.state,
    `run:${runId}`,
  );
}

const MAX_EVENTS = 400;

/**
 * The event tail. When the journal grows (`seq` moves) the events after the
 * cursor are appended. When `visibility` changes (a person's label showed an
 * ending that was hidden; the journal need not move) the window on screen is
 * read again from its first event and replaced, not appended to. An older
 * server sends no `visibility`: then only `seq` drives it. `loaded` turns true
 * after the first fetch worked (before it, an empty list means nothing);
 * `error` is the last failure, kept until a fetch works, and `retry` fetches
 * again from the last cursor.
 */
export function useRunEvents(
  runId: string,
  seq: number | undefined,
  visibility?: string,
) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const cursor = useRef(0);
  const shown = useRef<RunEvent[]>([]);
  // The visibility the list on screen was read under.
  const readUnder = useRef<string | undefined>(undefined);
  useEffect(() => {
    cursor.current = 0;
    shown.current = [];
    readUnder.current = undefined;
    setEvents([]);
    setLoaded(false);
    setError("");
  }, [runId]);
  useEffect(() => {
    if (seq === undefined) return;
    let stopped = false;
    const controller = new AbortController();
    const show = (list: RunEvent[]) => {
      shown.current = list;
      setEvents(list);
    };
    const again = cursor.current > 0 && visibility !== readUnder.current;
    (async () => {
      try {
        let after = again
          ? Math.max((shown.current[0]?.seq ?? 1) - 1, 0)
          : cursor.current;
        const fresh: RunEvent[] = [];
        for (let page = 0; page < 20 && !stopped; page++) {
          const got = await automaticApi.events(
            runId,
            after,
            controller.signal,
          );
          if (stopped) return;
          after = Math.max(after, got.next);
          if (again) {
            fresh.push(...got.events);
          } else {
            // Appended page by page: the cursor moves with what is shown.
            if (got.events.length)
              show([...shown.current, ...got.events].slice(-MAX_EVENTS));
            cursor.current = Math.max(cursor.current, after);
          }
          if (got.events.length < 200) break;
        }
        if (stopped) return;
        if (again) {
          show(fresh.slice(-MAX_EVENTS));
          cursor.current = Math.max(cursor.current, after);
        }
        readUnder.current = visibility;
        setLoaded(true);
        setError("");
      } catch (caught) {
        if (stopped || (caught as Error)?.name === "AbortError") return;
        // The next change of `seq` or `visibility`, or the retry button,
        // tries again.
        setError(caught instanceof Error ? caught.message : String(caught));
      }
    })();
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [runId, seq, visibility, revision]);
  const retry = useCallback(() => setRevision((n) => n + 1), []);
  return { events, loaded, error, retry };
}

/** A subtask-loop run's notes and plan files, fetched again when the run's
 * `seq` moves. `enabled` false (any other reset mode) fetches nothing. */
export function useRunSubtasks(
  runId: string,
  seq: number | undefined,
  enabled: boolean,
) {
  const [data, setData] = useState<SubtasksResponse | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (seq === undefined || !enabled) return;
    let stopped = false;
    const controller = new AbortController();
    automaticApi
      .subtasks(runId, controller.signal)
      .then((value) => {
        if (stopped) return;
        setData(value);
        setError("");
      })
      .catch((caught) => {
        if (stopped || caught?.name === "AbortError") return;
        setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [runId, seq, enabled]);
  return { data, error };
}

/** The rollout sets, fetched once `enabled` (the view is open) and again
 * when the run's `seq` moved, coalescing changes until `ROLLOUTS_REFRESH_MS`
 * has passed since the last request (and any in-flight request finished): the
 * manifest is rebuilt from every demo's metadata, so it is not re-read on
 * every journal line. */
export const ROLLOUTS_REFRESH_MS = 15_000;
export function useRunRollouts(
  runId: string,
  seq: number | undefined,
  enabled: boolean,
) {
  const [data, setData] = useState<RolloutsResponse | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const update = useRef<
    ((seq: number | undefined, enabled: boolean) => void) | null
  >(null);
  useEffect(() => {
    let stopped = false;
    let active = false;
    let wanted: number | undefined;
    let last: { at: number; seq: number | undefined } | null = null;
    let retry = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let request: AbortController | null = null;
    setData(null);
    setError("");
    setLoading(false);

    function schedule() {
      clearTimeout(timer);
      // Never replace an in-flight request on a seq change. Its completion
      // schedules the latest pending seq, even if the run has stopped moving.
      if (
        stopped ||
        !active ||
        request ||
        (last && last.seq === wanted && !retry)
      )
        return;
      const delay = last ? last.at + ROLLOUTS_REFRESH_MS - Date.now() : 0;
      if (delay > 0) {
        timer = setTimeout(schedule, delay);
        return;
      }
      retry = false;
      const requestedSeq = wanted;
      last = { at: Date.now(), seq: requestedSeq };
      const controller = new AbortController();
      request = controller;
      setLoading(true);
      automaticApi
        .rollouts(runId, controller.signal)
        .then((value) => {
          if (stopped || request !== controller) return;
          setData(value);
          setError("");
        })
        .catch((caught) => {
          if (stopped || request !== controller) return;
          // Keep the request's timestamp for throttling pending changes.
          // A failed seq can be retried on the next open or seq change.
          if (caught?.name !== "AbortError")
            setError(caught instanceof Error ? caught.message : String(caught));
          retry = true;
        })
        .finally(() => {
          if (stopped || request !== controller) return;
          request = null;
          setLoading(false);
          if (wanted !== requestedSeq) schedule();
        });
    }
    update.current = (seq, enabled) => {
      wanted = seq;
      active = enabled;
      if (!enabled) {
        clearTimeout(timer);
        const cancelled = request;
        request = null;
        cancelled?.abort();
        if (cancelled) retry = true;
        setLoading(false);
        return;
      }
      schedule();
    };
    return () => {
      stopped = true;
      clearTimeout(timer);
      request?.abort();
      update.current = null;
    };
  }, [runId]);
  useEffect(() => {
    update.current?.(seq, enabled);
  }, [runId, seq, enabled]);
  return { data, error, loading };
}

/**
 * The metrics report, fetched again when `revision` changes: the journal,
 * the labels or the manifest moved (see `displayRevisions`). A label alone
 * does not move the journal `seq`, so `seq` is not enough here.
 */
export function useRunMetrics(runId: string, revision: string | undefined) {
  const [report, setReport] = useState<MetricsReport | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (revision === undefined) return;
    let stopped = false;
    const controller = new AbortController();
    automaticApi
      .metrics(runId, controller.signal)
      .then((value) => {
        if (stopped) return;
        setReport(value);
        setError("");
      })
      .catch((caught) => {
        if (stopped || caught?.name === "AbortError") return;
        setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [runId, revision]);
  return { report, error };
}
