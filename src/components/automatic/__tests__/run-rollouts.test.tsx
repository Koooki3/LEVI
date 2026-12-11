import { render, setupDom } from "@/components/ds/__tests__/dom";
import { afterEach, beforeEach, expect, spyOn, test } from "bun:test";
import { act, StrictMode } from "react";
import { automaticApi } from "../api";
import { ROLLOUTS_REFRESH_MS, useRunRollouts } from "../run-poll";
import type { RolloutsResponse } from "../types";

setupDom();

function Probe({
  runId = "run-a",
  seq = 1,
  enabled = true,
}: {
  runId?: string;
  seq?: number;
  enabled?: boolean;
}) {
  const state = useRunRollouts(runId, seq, enabled);
  return <output>{JSON.stringify(state)}</output>;
}

function response(runId = "run-a"): RolloutsResponse {
  return {
    schema: "levi.aeri.rollouts.v1",
    run_id: runId,
    task: "test",
    mode: "external",
    reset_mode: "subtask_loop",
    generated_from: { journal_sha256: "fixture", events: 1 },
    rollouts: [],
    unmatched_demos: [],
    problems: [],
  };
}

let now: number;
let nextId: number;
const timers = new Map<number, { at: number; callback: () => void }>();
const pending: Array<{
  runId: string;
  signal: AbortSignal;
  resolve: (value: RolloutsResponse) => void;
  reject: (error: Error) => void;
}> = [];
let restore = () => {};

beforeEach(() => {
  now = 100_000;
  nextId = 1;
  timers.clear();
  pending.length = 0;
  const date = spyOn(Date, "now").mockImplementation(() => now);
  const timeout = spyOn(globalThis, "setTimeout").mockImplementation(((
    callback: () => void,
    delay = 0,
  ) => {
    const id = nextId++;
    timers.set(id, { at: now + delay, callback });
    return id;
  }) as typeof setTimeout);
  const clear = spyOn(globalThis, "clearTimeout").mockImplementation((id) => {
    timers.delete(Number(id));
  });
  // Intentionally ignore abort: late completions must still be fenced out.
  const api = spyOn(automaticApi, "rollouts").mockImplementation(
    (runId, signal) =>
      new Promise((resolve, reject) => {
        pending.push({ runId, signal: signal!, resolve, reject });
      }),
  );
  restore = () => {
    api.mockRestore();
    clear.mockRestore();
    timeout.mockRestore();
    date.mockRestore();
  };
});
afterEach(() => restore());

async function advance(ms: number) {
  await act(async () => {
    now += ms;
    for (;;) {
      const due = [...timers.entries()].find(([, timer]) => timer.at <= now);
      if (!due) break;
      timers.delete(due[0]);
      due[1].callback();
    }
  });
}

async function finish(index: number, value = response()) {
  await act(async () => pending[index].resolve(value));
}

function state(host: HTMLElement) {
  return JSON.parse(host.textContent!);
}

test("coalesces seq changes and refreshes at the deadline even when seq then stays still", async () => {
  const view = await render(<Probe />);
  await finish(0);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await advance(5_000);
  await view.rerender(<Probe seq={3} />);
  await advance(ROLLOUTS_REFRESH_MS - 7_001);
  expect(pending).toHaveLength(1);
  await advance(1);
  expect(pending).toHaveLength(2);
  await finish(1);
  await advance(ROLLOUTS_REFRESH_MS * 2);
  expect(pending).toHaveLength(2);
  expect(state(view.host).loading).toBe(false);
});

test("slow requests finish without cancellation before the latest seq is fetched", async () => {
  const view = await render(<Probe />);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await advance(ROLLOUTS_REFRESH_MS * 2);
  await view.rerender(<Probe seq={3} />);
  expect(pending).toHaveLength(1);
  expect(pending[0].signal.aborted).toBe(false);
  await finish(0);
  expect(pending).toHaveLength(2);
  expect(state(view.host).data.run_id).toBe("run-a");
  await finish(1);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(2);
});

test("completion inside the window retains the remaining throttle delay", async () => {
  const view = await render(<Probe />);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await finish(0);
  await advance(ROLLOUTS_REFRESH_MS - 2_001);
  expect(pending).toHaveLength(1);
  await advance(1);
  expect(pending).toHaveLength(2);
});

test("disable cancels pending timers and reopening respects the existing deadline", async () => {
  const view = await render(<Probe />);
  await finish(0);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await view.rerender(<Probe seq={2} enabled={false} />);
  expect(timers.size).toBe(0);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await advance(ROLLOUTS_REFRESH_MS - 4_001);
  expect(pending).toHaveLength(1);
  await advance(1);
  expect(pending).toHaveLength(2);
});

test("disable aborts an active request and rejects its late response after reopening", async () => {
  const view = await render(<Probe />);
  await view.rerender(<Probe enabled={false} />);
  expect(pending[0].signal.aborted).toBe(true);
  expect(state(view.host).loading).toBe(false);
  await view.rerender(<Probe />);
  expect(pending).toHaveLength(1);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(2);
  await finish(0, response("stale"));
  expect(state(view.host).data).toBeNull();
  expect(state(view.host).loading).toBe(true);
  await finish(1);
  expect(state(view.host).data.run_id).toBe("run-a");
});

test("run switches clear old data, timers and requests; late failures cannot affect the new run", async () => {
  const view = await render(<Probe />);
  await finish(0);
  await view.rerender(<Probe seq={2} />);
  await view.rerender(<Probe runId="run-b" />);
  expect(timers.size).toBe(0);
  expect(state(view.host).data).toBeNull();
  expect(pending[1].runId).toBe("run-b");
  await view.rerender(<Probe runId="run-c" />);
  expect(pending[1].signal.aborted).toBe(true);
  await act(async () => pending[1].reject(new Error("old run failed")));
  expect(state(view.host).error).toBe("");
  expect(state(view.host).loading).toBe(true);
  await finish(2, response("run-c"));
  expect(state(view.host).data.run_id).toBe("run-c");
});

test("unmount cancels both delayed work and requests", async () => {
  const view = await render(<Probe />);
  await finish(0);
  await view.rerender(<Probe seq={2} />);
  await view.rerender(<></>);
  expect(timers.size).toBe(0);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(1);
  await view.rerender(<Probe />);
  await view.rerender(<></>);
  expect(pending[1].signal.aborted).toBe(true);
  await finish(1);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(2);
});

test("a failed request still services pending changes at the throttle deadline", async () => {
  const view = await render(<Probe />);
  await advance(2_000);
  await view.rerender(<Probe seq={2} />);
  await act(async () => pending[0].reject(new Error("offline")));
  expect(state(view.host).error).toBe("offline");
  await advance(ROLLOUTS_REFRESH_MS - 2_001);
  expect(pending).toHaveLength(1);
  await advance(1);
  expect(pending).toHaveLength(2);
  await finish(1);
  expect(state(view.host).error).toBe("");
});

test("StrictMode cleanup fences late responses from the replaced setup", async () => {
  const view = await render(
    <StrictMode>
      <Probe />
    </StrictMode>,
  );
  expect(pending).toHaveLength(2);
  expect(pending[0].signal.aborted).toBe(true);
  expect(pending[1].signal.aborted).toBe(false);
  await finish(0, response("stale-strict-setup"));
  expect(state(view.host).data).toBeNull();
  expect(state(view.host).loading).toBe(true);
  expect(state(view.host).error).toBe("");
  await finish(1);
  expect(state(view.host).data.run_id).toBe("run-a");
  expect(state(view.host).loading).toBe(false);
  await advance(2_000);
  await view.rerender(
    <StrictMode>
      <Probe seq={2} />
    </StrictMode>,
  );
  await advance(ROLLOUTS_REFRESH_MS - 2_001);
  expect(pending).toHaveLength(2);
  await advance(1);
  expect(pending).toHaveLength(3);
  await finish(2);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(3);
});

// No default seq: this probe must pass undefined through to the hook.
function ExplicitSeqProbe({ seq }: { seq: number | undefined }) {
  const state = useRunRollouts("run-a", seq, true);
  return <output>{JSON.stringify(state)}</output>;
}

test("undefined seq loads once and a later numeric seq gets a trailing refresh", async () => {
  const view = await render(<ExplicitSeqProbe seq={undefined} />);
  expect(pending).toHaveLength(1);
  await finish(0);
  await view.rerender(<ExplicitSeqProbe seq={undefined} />);
  expect(pending).toHaveLength(1);
  await advance(2_000);
  await view.rerender(<ExplicitSeqProbe seq={0} />);
  await advance(ROLLOUTS_REFRESH_MS - 2_001);
  expect(pending).toHaveLength(1);
  await advance(1);
  expect(pending).toHaveLength(2);
  await finish(1);
  expect(state(view.host).loading).toBe(false);
  await advance(ROLLOUTS_REFRESH_MS);
  expect(pending).toHaveLength(2);
});
