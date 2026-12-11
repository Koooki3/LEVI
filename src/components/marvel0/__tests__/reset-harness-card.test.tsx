import {
  click,
  fire,
  render,
  setupDom,
  waitFor,
} from "@/components/ds/__tests__/dom";
import { describe, expect, test } from "bun:test";
import { LocaleProvider } from "@/components/levi-locale";
import en from "@/i18n/en.json";
import zh from "@/i18n/zh.json";
import { ResetHarnessCard } from "../reset-harness-card";
import { parseResetHarnessRun } from "../reset-harness-doc";
import wire from "./reset-harness-wire.samples.json";
import {
  completedReset,
  fakeResetApi,
  queuedReset,
  resetCatalog,
} from "./reset-harness-fixtures";

setupDom();
const get = (host: HTMLElement, id: string) =>
  host.querySelector(`[data-testid="reset-harness-${id}"]`);
async function open(f = fakeResetApi()) {
  const view = await render(<ResetHarnessCard api={f.api} pollMs={25} />);
  await waitFor(() => !get(view.host, "start")?.hasAttribute("disabled"));
  return { ...view, ...f };
}

describe("offline rehearsal inside autonomy", () => {
  test("shows final release from an actual worker result separately from earlier holding", async () => {
    const run = parseResetHarnessRun(wire.success)!;
    const f = await open(fakeResetApi([run]));
    await waitFor(() => get(f.host, "events"));
    expect(get(f.host, "holding")?.textContent).toBe(
      en["resetHarness.holding.pass"],
    );
    expect(get(f.host, "final")?.textContent).toBe(
      en["resetHarness.final.pass"],
    );
    expect(get(f.host, "reason")?.textContent).toBe(
      en["resetHarness.reason.offline_contract_verified"],
    );
    expect(get(f.host, "holding")?.closest("details")).toBeNull();
    expect(get(f.host, "handoff")?.closest("details")).toBeNull();
    expect(get(f.host, "first-receipt")?.textContent).toBe(
      en["resetHarness.firstReceiptUnavailable"],
    );
    expect(get(f.host, "first-receipt")?.closest("details")).toBeNull();
    expect(get(f.host, "final")?.closest("details")).toBeNull();
    expect(f.host.textContent).toContain("synthetic_final_reset_verified");
    expect(f.host.textContent).toContain('"released": true');
    expect(f.host.textContent).toContain('"object_at_target": true');
    expect(get(f.host, "events")?.querySelectorAll("li")).toHaveLength(
      run.events.length,
    );
  });
  test("its actions are in view from the start, with no toggle in front of them; it reads the offline catalog and writes nothing before a click", async () => {
    const f = fakeResetApi();
    const { host } = await render(<ResetHarnessCard api={f.api} pollMs={25} />);
    expect(get(host, "toggle")).toBeNull();
    expect(host.querySelector("details")).toBeNull();
    expect(host.querySelector("[aria-expanded]")).toBeNull();
    expect(get(host, "title")?.textContent).toBe(en["resetHarness.title"]);
    expect(get(host, "start")).not.toBeNull();
    expect(host.textContent).toContain(en["resetHarness.boundary"]);
    await waitFor(() => f.state.reads.length > 0);
    expect(f.state.writes).toEqual([]);
  });
  test("starts only after a click and shows no invented completed steps", async () => {
    const f = await open();
    expect(f.state.writes).toEqual([]);
    await click(get(f.host, "start"));
    await waitFor(() => get(f.host, "run"));
    expect(f.state.writes).toHaveLength(1);
    expect(f.state.writes[0]).toMatchObject({
      kind: "start",
      body: { scenario_id: "normal_random", seed: 0 },
    });
    expect(f.host.textContent).toContain(en["resetHarness.noEvents"]);
    expect(f.host.textContent).not.toContain(
      en["resetHarness.status.succeeded"],
    );
    expect(get(f.host, "holding")?.textContent).toBe(
      en["resetHarness.holding.unknown"],
    );
    expect(get(f.host, "final")?.textContent).toBe(
      en["resetHarness.final.unknown"],
    );
    expect(get(f.host, "events")).toBeNull();
  });
  test("stops only the selected offline job", async () => {
    const f = await open(fakeResetApi([queuedReset()]));
    await waitFor(() => get(f.host, "stop"));
    await click(get(f.host, "stop"));
    await waitFor(() => !get(f.host, "stop"));
    expect(f.state.writes).toHaveLength(1);
    expect(f.state.writes[0]).toMatchObject({
      kind: "stop",
      id: "offline-run-1",
    });
    expect(f.host.textContent).toContain(en["resetHarness.status.stopped"]);
  });
  test("shows recorded target, pre-handoff holding, final release and unavailable token source", async () => {
    const f = await open(fakeResetApi([completedReset()]));
    await waitFor(() => get(f.host, "events"));
    expect(get(f.host, "events")?.querySelectorAll("li")).toHaveLength(9);
    const diagnostics = get(f.host, "diagnostics");
    const eventDetails = get(f.host, "event-details");
    expect(diagnostics?.tagName).toBe("DETAILS");
    expect(diagnostics?.hasAttribute("open")).toBe(false);
    expect(eventDetails?.hasAttribute("open")).toBe(false);
    expect<Element | null | undefined>(
      get(f.host, "events")?.closest("details"),
    ).toBe(eventDetails);
    await click(diagnostics!.querySelector("summary"));
    expect(diagnostics?.hasAttribute("open")).toBe(true);
    expect(diagnostics?.textContent).toContain("0.4200, -0.2100, 0.1000");
    expect(f.host.textContent).toContain(en["resetHarness.holding"]);
    expect(get(f.host, "final")?.textContent).toBe(
      en["resetHarness.final.pass"],
    );
    expect(diagnostics?.textContent).toContain(
      en["resetHarness.tokensUnknown"],
    );
    expect(f.host.textContent).toContain(en["resetHarness.physicalDenied"]);
    expect(f.state.writes).toHaveLength(0);
  });
  test("switches history without retaining the previous run's success evidence", async () => {
    const f = await open(fakeResetApi([completedReset(), queuedReset()]));
    await waitFor(() => get(f.host, "events"));
    const select = get(f.host, "history") as HTMLSelectElement;
    select.value = "offline-run-1";
    await fire(select, new Event("change", { bubbles: true }));
    await waitFor(
      () =>
        get(f.host, "holding")?.textContent ===
        en["resetHarness.holding.unknown"],
    );
    expect(get(f.host, "events")).toBeNull();
    expect(get(f.host, "handoff")?.textContent).toBe(
      en["resetHarness.handoffPending"],
    );
    expect(get(f.host, "first-receipt")).toBeNull();
  });
  test("shows a blocked handoff separately from earlier holding and missing final observations", async () => {
    const run = completedReset();
    run.status = "blocked";
    run.stage = "handoff";
    run.events = run.events.slice(0, 5);
    run.stage_seq = run.events.length;
    run.events[4] = {
      ...run.events[4],
      status: "blocked",
      reason: "task_policy_mismatch",
    };
    run.handoff = {
      ...run.handoff,
      eligible: false,
      reason: "task_policy_mismatch",
    };
    run.final_observation = null;
    const { host } = await open(fakeResetApi([run]));
    await waitFor(() => get(host, "run"));
    expect(get(host, "stage")?.textContent).toBe(
      en["resetHarness.stage.handoff"],
    );
    expect(get(host, "reason")?.textContent).toBe(
      en["resetHarness.reason.task_policy_mismatch"],
    );
    expect(get(host, "holding")?.textContent).toBe(
      en["resetHarness.holding.pass"],
    );
    expect(get(host, "handoff")?.textContent).toBe(
      en["resetHarness.handoffBlocked"],
    );
    expect(get(host, "first-receipt")).toBeNull();
    expect(get(host, "final")?.textContent).toBe(
      en["resetHarness.final.unknown"],
    );
    expect(get(host, "stop")).toBeNull();
  });
  test("marks a stale result and recovers it with a read-only refresh", async () => {
    const f = fakeResetApi([queuedReset()]);
    const read = f.api.run;
    const { host } = await render(
      <ResetHarnessCard api={f.api} pollMs={60000} />,
    );
    const snapshotShown = () =>
      host.textContent?.includes(en["resetHarness.snapshot"]);
    await waitFor(
      () => f.state.reads.includes("offline-run-1") && !snapshotShown(),
    );
    f.api.run = async () => ({ ok: true, status: 200, data: null });
    await click(get(host, "refresh-result"));
    await waitFor(snapshotShown);
    expect(get(host, "holding")?.textContent).toBe(
      en["resetHarness.holding.unknown"],
    );
    f.api.run = read;
    await click(get(host, "refresh-result"));
    await waitFor(() => !snapshotShown());
    expect(f.state.writes).toEqual([]);
  });
  test("shows loading separately from empty history", async () => {
    const f = fakeResetApi();
    let resolveCatalog!: (
      value: Awaited<ReturnType<typeof f.api.catalog>>,
    ) => void;
    f.api.catalog = () =>
      new Promise((resolve) => {
        resolveCatalog = resolve;
      });
    const { host } = await render(<ResetHarnessCard api={f.api} />);
    expect(host.textContent).toContain(en["resetHarness.loading"]);
    expect(get(host, "start")?.hasAttribute("disabled")).toBe(true);
    expect(host.textContent).not.toContain(en["resetHarness.noRuns"]);
    resolveCatalog({ ok: true, status: 200, data: resetCatalog() });
    await waitFor(() => host.textContent?.includes(en["resetHarness.noRuns"]));
    expect(get(host, "start")?.hasAttribute("disabled")).toBe(false);
  });
  test("rejects a mixed physical response without enabling a start or showing success", async () => {
    const f = fakeResetApi();
    f.api.catalog = async () => ({
      ok: true,
      status: 200,
      data: { ...resetCatalog([completedReset()]), physical_execution: true },
    });
    const { host } = await render(<ResetHarnessCard api={f.api} pollMs={25} />);
    await waitFor(() =>
      host.textContent?.includes(en["resetHarness.catalogUnavailable"]),
    );
    expect(get(host, "start")?.hasAttribute("disabled")).toBe(true);
    expect(get(host, "run")).toBeNull();
    expect(host.textContent).not.toContain(en["resetHarness.noRuns"]);
    expect(f.state.writes).toHaveLength(0);
  });
  test("retains the start request ID after an unanswered write", async () => {
    const f = fakeResetApi();
    const original = f.api.start;
    const ids: string[] = [];
    f.api.start = async (body) => {
      ids.push(body.request_id);
      if (ids.length === 1)
        return {
          ok: false,
          status: 0,
          code: "network",
          message: "unanswered",
          extra: {},
          field: null,
          fields: [],
        };
      return original(body);
    };
    const { host } = await open(f);
    await click(get(host, "start"));
    await waitFor(() =>
      get(host, "start")?.textContent?.includes(en["resetHarness.retryStart"]),
    );
    expect(ids).toHaveLength(1);
    await click(get(host, "start"));
    await waitFor(() => get(host, "run"));
    expect(ids).toHaveLength(2);
    expect(ids[0]).toBe(ids[1]);
  });
  test("renders diagnostic failure stages and lists damaged records without hiding good ones", async () => {
    const run = queuedReset();
    run.status = "failed";
    run.stage = "worker_lost";
    run.stage_seq = 1;
    run.events = [
      {
        seq: 1,
        stage: "worker_lost",
        status: "failed",
        reason: "worker_lost",
        elapsed_ms: 1,
        evidence: {},
      },
    ];
    const f = fakeResetApi([run]);
    f.api.catalog = async () => ({
      ok: true,
      status: 200,
      data: {
        ...resetCatalog([run]),
        issues: [{ run_id: "bad-record", code: "invalid_json" }],
      },
    });
    const { host } = await open(f);
    await waitFor(() => get(host, "events"));
    expect(host.textContent).toContain("worker_lost");
    expect(host.textContent).toContain("bad-record: invalid_json");
    expect(host.textContent).toContain(en["resetHarness.catalogIssues"]);
  });
  test("renders the same separation and evidence labels in Chinese", async () => {
    localStorage.setItem("levi-language", "zh");
    const f = fakeResetApi([completedReset()]);
    const { host } = await render(
      <LocaleProvider>
        <ResetHarnessCard api={f.api} pollMs={25} />
      </LocaleProvider>,
    );
    await waitFor(() => get(host, "events"));
    expect(host.textContent).toContain(zh["resetHarness.boundary"]);
    expect(get(host, "first-receipt")?.textContent).toBe(
      zh["resetHarness.firstReceiptUnavailable"],
    );
    expect(host.textContent).toContain(zh["resetHarness.final"]);
    expect(host.textContent).not.toContain("resetHarness.");
    localStorage.clear();
  });
});
