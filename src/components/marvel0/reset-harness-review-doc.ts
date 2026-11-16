// Closed report data only: no URLs, HTML, executable payloads or live controls.
export interface ResetHarnessReview {
  schema: "levi.reset_harness.review.v1";
  review_id: string;
  execution_mode: "offline";
  physical_execution: false;
  created_at: string;
  recorded: {
    source: "recorded_data";
    frames: number;
    episodes: {
      episode_id: string;
      frames: number;
      clock_gaps: {
        after_frame: number;
        before_frame: number;
        delta_ms: number;
        source: string;
      }[];
      breakpoints: {
        frame: number;
        stage: string;
        reason: string;
        source: string;
      }[];
      unknown: string[];
      source_hashes: { name: string; sha256: string }[];
    }[];
    unknown: string[];
  };
  contract: {
    source: "production_injected_io" | "fixture";
    status: "pass" | "fail" | "unknown";
    production_contract_used: boolean;
    checks: {
      id: string;
      status: "pass" | "fail" | "unknown";
      source: string;
      reason: string;
    }[];
  };
  policy_calls: { count: number; total_elapsed_ms: number; source: string };
  limits: string[];
}
export interface ResetHarnessReviews {
  schema: "levi.reset_harness.reviews.v1";
  reviews: ResetHarnessReview[];
  issues: { review_id: string; code: string }[];
}
const object = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v);
const exact = (v: Record<string, unknown>, keys: string) => {
  const allowed = keys.split(" ");
  return (
    Object.keys(v).length === allowed.length && allowed.every((k) => k in v)
  );
};
const text = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.length <= 1000;
const count = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const duration = (v: unknown): v is number =>
  typeof v === "number" &&
  Number.isFinite(v) &&
  v >= 0 &&
  v <= Number.MAX_SAFE_INTEGER;
const id = (v: unknown): v is string =>
  typeof v === "string" &&
  v.length > 0 &&
  v.length <= 80 &&
  !/[^A-Za-z0-9_-]/.test(v);
const status = (v: unknown) => v === "pass" || v === "fail" || v === "unknown";
const list = (
  v: unknown,
  check: (v: unknown) => boolean,
  max = 1000,
): v is unknown[] => Array.isArray(v) && v.length <= max && v.every(check);
const unique = (values: unknown[], key: string) =>
  new Set(values.map((v) => (v as Record<string, unknown>)[key])).size ===
  values.length;

export function parseResetHarnessReview(v: unknown): ResetHarnessReview | null {
  if (
    !object(v) ||
    !exact(
      v,
      "schema review_id execution_mode physical_execution created_at recorded contract policy_calls limits",
    ) ||
    v.schema !== "levi.reset_harness.review.v1" ||
    !id(v.review_id) ||
    v.execution_mode !== "offline" ||
    v.physical_execution !== false ||
    !text(v.created_at) ||
    !/T.*(?:Z|\+00:00)$/.test(v.created_at) ||
    !Number.isFinite(Date.parse(v.created_at))
  )
    return null;
  const r = v.recorded,
    c = v.contract,
    p = v.policy_calls;
  if (
    !object(r) ||
    !exact(r, "source frames episodes unknown") ||
    r.source !== "recorded_data" ||
    !count(r.frames) ||
    !list(r.unknown, text) ||
    !list(
      r.episodes,
      (e) => {
        if (
          !object(e) ||
          !exact(
            e,
            "episode_id frames clock_gaps breakpoints unknown source_hashes",
          ) ||
          !text(e.episode_id) ||
          !count(e.frames) ||
          e.frames < 1 ||
          !list(e.unknown, text)
        )
          return false;
        const frames = e.frames;
        return (
          list(
            e.clock_gaps,
            (g) =>
              object(g) &&
              exact(g, "after_frame before_frame delta_ms source") &&
              count(g.after_frame) &&
              count(g.before_frame) &&
              g.after_frame >= 1 &&
              g.after_frame < g.before_frame &&
              g.before_frame <= frames &&
              duration(g.delta_ms) &&
              text(g.source),
          ) &&
          list(
            e.breakpoints,
            (b) =>
              object(b) &&
              exact(b, "frame stage reason source") &&
              count(b.frame) &&
              b.frame >= 1 &&
              b.frame <= frames &&
              text(b.stage) &&
              text(b.reason) &&
              text(b.source),
          ) &&
          list(
            e.source_hashes,
            (h) =>
              object(h) &&
              exact(h, "name sha256") &&
              text(h.name) &&
              typeof h.sha256 === "string" &&
              h.sha256.length === 64 &&
              /^[0-9a-f]{64}$/.test(h.sha256),
            100,
          ) &&
          e.source_hashes.length > 0 &&
          unique(e.source_hashes, "name")
        );
      },
      100,
    ) ||
    !unique(r.episodes, "episode_id")
  )
    return null;
  if (
    (r.episodes as { frames: number }[]).reduce((n, e) => n + e.frames, 0) !==
    r.frames
  )
    return null;
  if (
    !object(c) ||
    !exact(c, "source status production_contract_used checks") ||
    (c.source !== "production_injected_io" && c.source !== "fixture") ||
    !status(c.status) ||
    typeof c.production_contract_used !== "boolean" ||
    c.production_contract_used !== (c.source === "production_injected_io") ||
    !list(
      c.checks,
      (k) =>
        object(k) &&
        exact(k, "id status source reason") &&
        text(k.id) &&
        status(k.status) &&
        text(k.source) &&
        text(k.reason),
    ) ||
    !unique(c.checks, "id")
  )
    return null;
  if (
    c.status === "pass" &&
    (!c.production_contract_used ||
      c.checks.length === 0 ||
      c.checks.some((k) => (k as { status: string }).status !== "pass"))
  )
    return null;
  if (
    !object(p) ||
    !exact(p, "count total_elapsed_ms source") ||
    !count(p.count) ||
    !duration(p.total_elapsed_ms) ||
    !text(p.source) ||
    !list(v.limits, text) ||
    v.limits.length === 0
  )
    return null;
  return v as unknown as ResetHarnessReview;
}

export function parseResetHarnessReviews(
  v: unknown,
): ResetHarnessReviews | null {
  if (
    !object(v) ||
    !exact(v, "schema reviews issues") ||
    v.schema !== "levi.reset_harness.reviews.v1" ||
    !list(v.reviews, (r) => parseResetHarnessReview(r) !== null, 100) ||
    !unique(v.reviews, "review_id") ||
    !list(
      v.issues,
      (i) =>
        object(i) &&
        exact(i, "review_id code") &&
        id(i.review_id) &&
        text(i.code),
      100,
    )
  )
    return null;
  return v as unknown as ResetHarnessReviews;
}
