"use client";
import { useState } from "react";
import { Badge, Button, Field, Select } from "@/components/ds";
import { useLocale } from "@/components/levi-locale";
import { Note } from "@/components/pages-ui/feedback";
import {
  resetHarnessReviewApi,
  type ResetHarnessReviewApi,
} from "./reset-harness-review-api";
import {
  parseResetHarnessReviews,
  type ResetHarnessReview,
} from "./reset-harness-review-doc";
import { usePolled } from "./use-polled";

const statusKeys = {
  pass: "resetReview.status.pass",
  fail: "resetReview.status.fail",
  unknown: "resetReview.status.unknown",
};

function Report({ review }: { review: ResetHarnessReview }) {
  const { t } = useLocale();
  const { recorded, contract, policy_calls } = review;
  const status = (value: ResetHarnessReview["contract"]["status"]) =>
    t(statusKeys[value]);
  return (
    <article
      className="rg-reset__run"
      data-testid="reset-review-report"
      style={{ minWidth: 0, overflowWrap: "anywhere" }}
    >
      <div className="rg-reset__actions">
        <Badge tone="neutral">{t("resetReview.offline")}</Badge>
        <Badge tone="info">{status(contract.status)}</Badge>
      </div>
      <p>
        <code>{review.review_id}</code> ·{" "}
        <time dateTime={review.created_at}>{review.created_at}</time>
      </p>
      <dl className="rg-reset__facts">
        <div>
          <dt>{t("resetReview.frames")}</dt>
          <dd>
            {recorded.frames} · {recorded.episodes.length}{" "}
            {t("resetReview.episodes")}
          </dd>
        </div>
        <div>
          <dt>{t("resetReview.contract")}</dt>
          <dd>
            {t(
              contract.production_contract_used
                ? "resetReview.production"
                : "resetReview.fixture",
            )}{" "}
            · <code>{contract.source}</code>
          </dd>
        </div>
        <div>
          <dt>{t("resetReview.calls")}</dt>
          <dd>
            {policy_calls.count} · {policy_calls.total_elapsed_ms.toFixed(2)} ms
            · <code>{policy_calls.source}</code>
          </dd>
        </div>
      </dl>
      <section aria-label={t("resetReview.recorded")}>
        <h4>{t("resetReview.recorded")}</h4>
        <p>
          {t("resetHarness.source")}: <code>{recorded.source}</code>
        </p>
        {recorded.unknown.length > 0 && (
          <Note tone="warning">
            <strong>{t("resetReview.unknown")}</strong>
            <ul>
              {recorded.unknown.map((value, index) => (
                <li key={index}>
                  <code>{value}</code>
                </li>
              ))}
            </ul>
          </Note>
        )}
        {recorded.episodes.map((episode) => (
          <details key={episode.episode_id} className="rg-reset__evidence">
            <summary>
              <code>{episode.episode_id}</code> · {episode.frames}{" "}
              {t("resetReview.frames")} · {episode.breakpoints.length}{" "}
              {t("resetReview.breakpoints")} · {episode.clock_gaps.length}{" "}
              {t("resetReview.gaps")}
            </summary>
            <h5>{t("resetReview.breakpoints")}</h5>
            {episode.breakpoints.length === 0 ? (
              <p>{t("resetReview.noEntries")}</p>
            ) : (
              <ul>
                {episode.breakpoints.map((point, index) => (
                  <li key={index}>
                    {t("resetReview.frame")} {point.frame} ·{" "}
                    <code>
                      {point.stage}: {point.reason}
                    </code>{" "}
                    · {t("resetHarness.source")}: <code>{point.source}</code>
                  </li>
                ))}
              </ul>
            )}
            <h5>{t("resetReview.gaps")}</h5>
            {episode.clock_gaps.length === 0 ? (
              <p>{t("resetReview.noEntries")}</p>
            ) : (
              <ul>
                {episode.clock_gaps.map((gap, index) => (
                  <li key={index}>
                    {gap.after_frame} → {gap.before_frame} ·{" "}
                    {gap.delta_ms.toFixed(2)} ms · {t("resetHarness.source")}:{" "}
                    <code>{gap.source}</code>
                  </li>
                ))}
              </ul>
            )}
            <h5>{t("resetReview.unknown")}</h5>
            {episode.unknown.length === 0 ? (
              <p>{t("resetReview.noEntries")}</p>
            ) : (
              <ul>
                {episode.unknown.map((value, index) => (
                  <li key={index}>
                    <code>{value}</code>
                  </li>
                ))}
              </ul>
            )}
            <h5>{t("resetReview.hashes")}</h5>
            <ul>
              {episode.source_hashes.map((item) => (
                <li key={item.name}>
                  <code>
                    {item.name}: {item.sha256}
                  </code>
                </li>
              ))}
            </ul>
          </details>
        ))}
      </section>
      <section aria-label={t("resetReview.contract")}>
        <h4>{t("resetReview.contract")}</h4>
        <p>{t("resetReview.contractHint")}</p>
        <ul>
          {contract.checks.map((check) => (
            <li key={check.id}>
              <strong>{status(check.status)}</strong> ·{" "}
              <code>
                {check.id}: {check.reason}
              </code>{" "}
              · {t("resetHarness.source")}: <code>{check.source}</code>
            </li>
          ))}
        </ul>
      </section>
      <Note tone="warning">
        <strong>{t("resetReview.limits")}</strong>
        <ul>
          {review.limits.map((limit, index) => (
            <li key={index}>{limit}</li>
          ))}
        </ul>
      </Note>
    </article>
  );
}

/** Mounted only while the existing offline card is expanded; reads saved JSON. */
export function ResetHarnessReview({
  api = resetHarnessReviewApi,
}: {
  api?: ResetHarnessReviewApi;
}) {
  const { t } = useLocale();
  const [selected, setSelected] = useState("");
  const catalog = usePolled({
    read: (signal) => api.catalog(signal),
    parse: parseResetHarnessReviews,
    pollMs: 60000,
    freshMs: 120000,
  });
  const reports = catalog.value?.reviews ?? [];
  const id = reports.some((r) => r.review_id === selected)
    ? selected
    : reports[0]?.review_id;
  const report = reports.find((r) => r.review_id === id);
  return (
    <section
      className="rg-reset__run"
      aria-label={t("resetReview.title")}
      data-testid="reset-review"
      style={{ minWidth: 0 }}
    >
      <h3>{t("resetReview.title")}</h3>
      <Note>{t("resetReview.boundary")}</Note>
      <Button onClick={() => void catalog.refresh()}>
        {t("resetReview.refresh")}
      </Button>
      {!catalog.loaded && <p role="status">{t("resetHarness.loading")}</p>}
      {catalog.problem && (
        <Note tone="warning" role="status">
          {t("resetReview.unavailable")}
        </Note>
      )}
      {!catalog.current && report && (
        <Note tone="warning">{t("resetHarness.snapshot")}</Note>
      )}
      {(catalog.value?.issues.length ?? 0) > 0 && (
        <Note tone="warning">
          <p>{t("resetReview.issues")}</p>
          <ul>
            {catalog.value!.issues.map((issue) => (
              <li key={issue.review_id}>
                <code>
                  {issue.review_id}: {issue.code}
                </code>
              </li>
            ))}
          </ul>
        </Note>
      )}
      {catalog.loaded && catalog.current && reports.length === 0 && (
        <p>{t("resetReview.empty")}</p>
      )}
      {reports.length > 0 && (
        <Field label={t("resetReview.select")}>
          <Select
            value={id ?? ""}
            onChange={(event) => setSelected(event.target.value)}
            data-testid="reset-review-select"
          >
            {reports.map((r) => (
              <option key={r.review_id} value={r.review_id}>
                {r.review_id} · {r.recorded.frames} {t("resetReview.frames")}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {report && <Report key={report.review_id} review={report} />}
    </section>
  );
}
