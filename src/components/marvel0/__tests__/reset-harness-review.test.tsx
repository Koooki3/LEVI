import { fire, render, setupDom, waitFor } from "@/components/ds/__tests__/dom";
import { describe, expect, test } from "bun:test";
import { LocaleProvider } from "@/components/levi-locale";
import en from "@/i18n/en.json";
import zh from "@/i18n/zh.json";
import { ResetHarnessCard } from "../reset-harness-card";
import { ResetHarnessReview } from "../reset-harness-review";
import {
  createResetHarnessReviewApi,
  type ResetHarnessReviewApi,
} from "../reset-harness-review-api";
import {
  parseResetHarnessReview,
  parseResetHarnessReviews,
} from "../reset-harness-review-doc";
import { fakeResetApi } from "./reset-harness-fixtures";
import sample from "./reset-harness-review.sample.json";

setupDom();
const bundle = (reviews: unknown[] = [sample]) => ({
  schema: "levi.reset_harness.reviews.v1",
  reviews,
  issues: [],
});
function fakeReview(reviews: unknown[] = [sample]) {
  const reads: string[] = [];
  const api: ResetHarnessReviewApi = {
    catalog: async () => {
      reads.push("catalog");
      return { ok: true, status: 200, data: bundle(reviews) };
    },
    review: async (id) => {
      reads.push(id);
      return {
        ok: true,
        status: 200,
        data: reviews.find((r) => (r as typeof sample).review_id === id),
      };
    },
  };
  return { reads, api };
}

describe("bounded offline review documents", () => {
  test("accepts a saved producer summary and preserves unknown physical evidence", () => {
    expect(parseResetHarnessReview(sample)?.recorded.frames).toBe(400);
    expect(
      parseResetHarnessReviews(bundle())?.reviews[0].recorded.unknown,
    ).toContain("physical_outcome_unknown");
  });
  test("rejects physical, nonfinite, inconsistent and open-ended documents", () => {
    const changes: ((d: typeof sample) => void)[] = [
      (d) => {
        Object.assign(d, { physical_execution: true });
      },
      (d) => {
        Object.assign(d, { html: "<button>run</button>" });
      },
      (d) => {
        d.recorded.frames = 399;
      },
      (d) => {
        d.policy_calls.total_elapsed_ms = Infinity;
      },
      (d) => {
        d.recorded.episodes[0].breakpoints[0].frame = 401;
      },
      (d) => {
        d.contract.production_contract_used = false;
      },
      (d) => {
        d.contract.source = "fixture";
        d.contract.production_contract_used = false;
      },
      (d) => {
        d.contract.checks[0].status = "unknown";
      },
    ];
    for (const change of changes) {
      const data = structuredClone(sample);
      change(data);
      expect(parseResetHarnessReview(data)).toBeNull();
    }
    expect(parseResetHarnessReviews(bundle([sample, sample]))).toBeNull();
  });
  test("review client exposes GET routes only, encodes IDs and sends no file path", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    const api = createResetHarnessReviewApi({
      fetchFn: async (url, init) => {
        calls.push({ url, init });
        return new Response("{}");
      },
    });
    await api.catalog();
    await api.review("../../outside");
    expect(Object.keys(api).sort()).toEqual(["catalog", "review"]);
    expect(calls.map((c) => c.url)).toEqual([
      "/api/levi/marvel0/reset-harness/reviews",
      "/api/levi/marvel0/reset-harness/reviews/..%2F..%2Foutside",
    ]);
    expect(
      calls.every(
        (c) =>
          (c.init?.method ?? "GET") === "GET" &&
          c.init?.body === undefined &&
          c.init?.cache === "no-store",
      ),
    ).toBe(true);
  });
});

describe("recorded and production review inside the offline card", () => {
  test("the always-shown card only reads reviews; viewing never executes anything", async () => {
    const f = fakeReview();
    const fake = fakeResetApi();
    const { host } = await render(
      <ResetHarnessCard api={fake.api} reviewApi={f.api} />,
    );
    await waitFor(() =>
      host.querySelector('[data-testid="reset-review-report"]'),
    );
    expect(f.reads).toEqual(["catalog"]);
    expect(fake.state.writes).toEqual([]);
    expect(host.textContent).toContain("400");
    expect(host.textContent).toContain("holding_evidence_missing");
    expect(host.textContent).toContain("independent_holding_evidence_missing");
    expect(host.textContent).toContain(en["resetReview.boundary"]);
    expect(host.textContent).toContain(en["resetReview.status.pass"]);
    expect(host.textContent).toContain(en["resetReview.offline"]);
  });
  test("switching to unknown fixture does not retain a production pass", async () => {
    const fixture = structuredClone(sample);
    fixture.review_id = "fixture-unknown";
    fixture.contract.source = "fixture";
    fixture.contract.production_contract_used = false;
    fixture.contract.status = "unknown";
    fixture.contract.checks[0].status = "unknown";
    const { host } = await render(
      <ResetHarnessReview api={fakeReview([sample, fixture]).api} />,
    );
    await waitFor(() =>
      host.querySelector('[data-testid="reset-review-select"]'),
    );
    const select = host.querySelector(
      '[data-testid="reset-review-select"]',
    ) as HTMLSelectElement;
    select.value = fixture.review_id;
    await fire(select, new Event("change", { bubbles: true }));
    await waitFor(() => host.textContent?.includes(en["resetReview.fixture"]));
    expect(host.textContent).not.toContain(en["resetReview.status.pass"]);
    expect(host.textContent).toContain(en["resetReview.status.unknown"]);
  });
  test("renders producer text as plain text and rejects unsupported physical claims", async () => {
    const text = structuredClone(sample);
    text.limits = ['<img src="invalid" onerror="runRobot()">'];
    const view = await render(
      <ResetHarnessReview api={fakeReview([text]).api} />,
    );
    await waitFor(() =>
      view.host.querySelector('[data-testid="reset-review-report"]'),
    );
    expect(view.host.querySelector("img")).toBeNull();
    expect(view.host.textContent).toContain(text.limits[0]);
    await view.rerender(<></>);
    const bad = { ...sample, physical_execution: true };
    const { host } = await render(
      <ResetHarnessReview api={fakeReview([bad]).api} />,
    );
    await waitFor(() =>
      host.textContent?.includes(en["resetReview.unavailable"]),
    );
    expect(
      host.querySelector('[data-testid="reset-review-report"]'),
    ).toBeNull();
  });
  test("shows review labels and boundaries in Chinese", async () => {
    localStorage.setItem("levi-language", "zh");
    const { host } = await render(
      <LocaleProvider>
        <ResetHarnessReview api={fakeReview().api} />
      </LocaleProvider>,
    );
    await waitFor(() =>
      host.querySelector('[data-testid="reset-review-report"]'),
    );
    expect(host.textContent).toContain(zh["resetReview.title"]);
    expect(host.textContent).toContain(zh["resetReview.boundary"]);
    expect(host.textContent).not.toContain("resetReview.");
    localStorage.clear();
  });
});
