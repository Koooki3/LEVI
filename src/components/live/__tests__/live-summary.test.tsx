import { render, setupDom } from "../../ds/__tests__/dom";
import { describe, expect, test } from "bun:test";
import { LiveSummaryBar, liveSummary } from "../live-summary";
import type { DatasetRow, LiveSession } from "../types";

setupDom();

const row = (
  done: number,
  episodes: number,
  last_error?: string,
  last_processed_at?: number,
) =>
  ({
    episodes,
    pending: 0,
    annotating: 0,
    done,
    failed: 0,
    last_error,
    last_processed_at,
  }) as DatasetRow;

describe("live summary row", () => {
  test("counts sessions in progress and waiting, labelled of mirrored, the latest error", () => {
    const sessions = [
      { state: "running" },
      { state: "finished" },
      { state: "homing" },
      { state: "waiting_reset" },
      { state: "running", crashed: true },
    ] as LiveSession[];
    const summary = liveSummary(
      sessions,
      { a: row(3, 5), b: row(2, 2, "vLLM down", 100) },
      null,
    );
    expect(summary).toEqual({
      inProgress: 2,
      waiting: 1,
      sessions: 5,
      labelled: 5,
      mirrored: 7,
      lastError: "vLLM down",
      lastErrorAt: 100,
    });
    expect(liveSummary([], {}, { last_error: "core error" }).lastError).toBe(
      "core error",
    );
    expect(liveSummary([], {}, undefined).lastError).toBe("");
  });

  test("the most recent error is the newest by time, not the first dataset", () => {
    const rows = {
      first: row(1, 1, "old failure", 100),
      second: row(1, 1, "new failure", 300),
      third: row(1, 1, "middle failure", 200),
    };
    expect(liveSummary([], rows, null).lastError).toBe("new failure");
    // An error event of the service newer than every dataset wins.
    const service = {
      last_error: "gate stuck",
      events: [
        { time: 50, level: "error", text: "gate stuck since start" },
        { time: 400, level: "error", text: "vLLM did not start" },
        { time: 500, level: "info", text: "an info line is not an error" },
      ],
    };
    const summary = liveSummary([], rows, service);
    expect(summary.lastError).toBe("vLLM did not start");
    expect(summary.lastErrorAt).toBe(400);
    // An error without a time loses to one with a time.
    expect(
      liveSummary(
        [],
        { a: row(1, 1, "no time"), b: row(1, 1, "timed", 5) },
        null,
      ).lastError,
    ).toBe("timed");
  });

  const figures = {
    inProgress: 1,
    waiting: 1,
    sessions: 2,
    labelled: 41,
    mirrored: 50,
    lastError: "",
    lastErrorAt: null,
  };
  test("renders the figures and the arm's state with words, not colour alone", async () => {
    const { host } = await render(
      <LiveSummaryBar summary={figures} fr3="offline" />,
    );
    const text = host.textContent!;
    expect(text).toContain("Sessions in progress");
    expect(text).toContain("1 / 2");
    expect(text).toContain("waiting 1");
    expect(text).toContain("41 / 50");
    expect(text).toContain("Monitor offline");
    expect(text).toContain("none");
    expect(host.querySelector(".ds-breathe")).not.toBeNull();
  });

  test("a last-known red light stays red and says it is the last known state", async () => {
    const { host } = await render(
      <LiveSummaryBar summary={figures} fr3="red" fr3LastKnown />,
    );
    const arm = Array.from(host.querySelectorAll("div")).find((d) =>
      d.textContent?.startsWith("FR3 robot arm"),
    )!;
    expect(arm.textContent).toContain("Red light");
    expect(arm.textContent).toContain("last known");
    expect(arm.getAttribute("data-tone")).toBe("danger");
  });

  test("a stopped service does not make the session count stale", async () => {
    const { host } = await render(
      <LiveSummaryBar summary={figures} fr3="ok" stale />,
    );
    // The figures of the service are last known; the sessions are read from
    // the client's files, so the dot still breathes.
    expect(host.querySelector(".ds-breathe")).not.toBeNull();
    expect(host.textContent).toContain("last known");
    const stale = await render(
      <LiveSummaryBar summary={figures} fr3="ok" sessionsStale />,
    );
    expect(stale.host.querySelector(".ds-breathe")).toBeNull();
  });

  test("a stale summary stops breathing and says the figures are last known", async () => {
    const { host } = await render(
      <LiveSummaryBar summary={figures} fr3={null} stale sessionsStale />,
    );
    expect(host.querySelector(".ds-breathe")).toBeNull();
    expect(host.textContent).toContain("last known");
    expect(host.textContent).toContain("Unknown");
  });

  test("reports active faulted sessions instead of 'none' when faultCount > 0", async () => {
    const { host } = await render(
      <LiveSummaryBar summary={figures} fr3="ok" faultCount={3} />,
    );
    const err = host.querySelector(".pg-live-summary__error")!;
    expect(err.getAttribute("data-tone")).toBe("danger");
    expect(err.textContent).toContain("3 faulted sessions");
    expect(err.textContent).not.toContain("none");
  });
});
