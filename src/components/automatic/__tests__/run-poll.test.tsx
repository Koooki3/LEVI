// The run window's display versions (L2-AERI-RUN-REVISIONS): a label is
// written beside the journal, so the journal sequence does not move when a
// person adds or corrects one. The metrics follow the journal, the labels
// and the manifest; the event list appends from its cursor when the journal
// grows and reads its window again when what is hidden changes.
import {
  flush,
  render,
  setupDom,
  waitFor,
} from "@/components/ds/__tests__/dom";
import { afterEach, describe, expect, test } from "bun:test";
import { mockFetch } from "./fixtures";
import { useRunEvents, useRunMetrics } from "../run-poll";
import type { RunEvent } from "../types";

setupDom();

let restore = () => {};
afterEach(() => restore());

function Probe(props: {
  seq?: number;
  visibility?: string;
  metricsKey?: string;
}) {
  const { events } = useRunEvents("run-1", props.seq, props.visibility);
  const metrics = useRunMetrics("run-1", props.metricsKey);
  return (
    <div>
      <ul>
        {events.map((e) => (
          <li key={e.seq} data-reason={e.reason ?? ""}>
            {e.seq}
          </li>
        ))}
      </ul>
      <p data-testid="metrics">{String(metrics.report?.state ?? "")}</p>
    </div>
  );
}

const event = (seq: number, reason: string | null): RunEvent => ({
  seq,
  at: seq * 1000,
  kind: "committed",
  from: "FORWARD_ACTIVE",
  to: "FORWARD_JUDGING",
  reason,
});

function routes(state: { metrics: string; reason: string }) {
  return mockFetch({
    "GET runs/run-1/metrics": () => ({ state: state.metrics }),
    "GET runs/run-1/events?after=0&limit=200": () => ({
      events: [event(1, null), event(2, state.reason)],
      next: 2,
    }),
    "GET runs/run-1/events?after=2&limit=200": () => ({
      events: [event(3, "operator_stop")],
      next: 3,
    }),
  });
}

const count = (calls: { path: string }[], path: string) =>
  calls.filter((c) => c.path === path).length;
const METRICS = "runs/run-1/metrics";
const FROM_START = "runs/run-1/events?after=0&limit=200";
const FROM_TWO = "runs/run-1/events?after=2&limit=200";

describe("metrics follow the labels, not only the journal", () => {
  test("a label added at the same sequence asks for the metrics again", async () => {
    const state = { metrics: "WAIT_HUMAN", reason: "hidden_until_labelled" };
    const m = routes(state);
    restore = m.restore;
    const view = await render(<Probe seq={41} metricsKey="41:l1:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 1);
    state.metrics = "labelled";
    await view.rerender(<Probe seq={41} metricsKey="41:l2:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 2);
    await waitFor(
      () =>
        view.host.querySelector("[data-testid=metrics]")?.textContent ===
        "labelled",
    );
  });

  test("a corrected label asks again; an unchanged version does not", async () => {
    const state = { metrics: "a", reason: "hidden_until_labelled" };
    const m = routes(state);
    restore = m.restore;
    const view = await render(<Probe seq={41} metricsKey="41:l1:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 1);
    await view.rerender(<Probe seq={41} metricsKey="41:l2:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 2);
    await view.rerender(<Probe seq={41} metricsKey="41:l3:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 3);
    // The same versions again: no new request.
    await view.rerender(<Probe seq={41} metricsKey="41:l3:m1" />);
    await flush(30);
    expect(count(m.calls, METRICS)).toBe(3);
  });

  test("a rewritten manifest asks again", async () => {
    const m = routes({ metrics: "a", reason: "x" });
    restore = m.restore;
    const view = await render(<Probe seq={41} metricsKey="41:l1:m1" />);
    await waitFor(() => count(m.calls, METRICS) === 1);
    await view.rerender(<Probe seq={41} metricsKey="41:l1:m2" />);
    await waitFor(() => count(m.calls, METRICS) === 2);
  });
});

describe("the event list", () => {
  test("a new visibility reads the shown window again and replaces it", async () => {
    const state = { metrics: "a", reason: "hidden_until_labelled" };
    const m = routes(state);
    restore = m.restore;
    const view = await render(<Probe seq={41} visibility="v1" />);
    await waitFor(() => view.host.querySelectorAll("li").length === 2);
    expect(
      view.host.querySelector("li:nth-child(2)")!.getAttribute("data-reason"),
    ).toBe("hidden_until_labelled");
    // The person labels: same sequence, the hidden ending is now shown.
    state.reason = "goal_verified";
    await view.rerender(<Probe seq={41} visibility="v2" />);
    await waitFor(() => count(m.calls, FROM_START) === 2);
    await waitFor(
      () =>
        view.host
          .querySelector("li:nth-child(2)")
          ?.getAttribute("data-reason") === "goal_verified",
    );
    // Replaced, not appended: still the same two events, once each.
    expect(
      Array.from(view.host.querySelectorAll("li")).map((li) => li.textContent),
    ).toEqual(["1", "2"]);
    expect(count(m.calls, FROM_TWO)).toBe(0);
  });

  test("a growing journal appends from the cursor and reads nothing twice", async () => {
    const m = routes({ metrics: "a", reason: "x" });
    restore = m.restore;
    const view = await render(<Probe seq={41} visibility="v1" />);
    await waitFor(() => view.host.querySelectorAll("li").length === 2);
    await view.rerender(<Probe seq={42} visibility="v1" />);
    await waitFor(() => view.host.querySelectorAll("li").length === 3);
    expect(count(m.calls, FROM_TWO)).toBe(1);
    expect(count(m.calls, FROM_START)).toBe(1);
  });

  test("an older server without a visibility version keeps appending only", async () => {
    const m = routes({ metrics: "a", reason: "x" });
    restore = m.restore;
    const view = await render(<Probe seq={41} />);
    await waitFor(() => view.host.querySelectorAll("li").length === 2);
    await view.rerender(<Probe seq={42} />);
    await waitFor(() => view.host.querySelectorAll("li").length === 3);
    expect(count(m.calls, FROM_START)).toBe(1);
  });
});
