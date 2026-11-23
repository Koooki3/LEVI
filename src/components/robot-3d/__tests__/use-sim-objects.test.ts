import { setupDom } from "@/components/ds/__tests__/dom";
import { afterEach, beforeEach, describe, expect, mock, test } from "bun:test";
import { clearSimObjectsCache, loadSimObjects } from "../use-sim-objects";

setupDom();

// The side file is kept like meta/levi_replay.json (use-replay-declarations):
// a clean answer (the file, or a 404) for a few minutes, a failed or slow
// request not at all.
const URL = "/api/levi/files/sim/meta/levi_sim_objects/episode_000000.json";
const FILE = { schema: "levi.sim_objects.v1", timestamp: [0], objects: {} };
const realFetch = globalThis.fetch;
let calls = 0;
function answer(make: () => Promise<Response>) {
  calls = 0;
  globalThis.fetch = mock(() => {
    calls++;
    return make();
  }) as unknown as typeof fetch;
}
const json = (body: unknown, status = 200) =>
  Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
beforeEach(() => clearSimObjectsCache());
afterEach(() => {
  globalThis.fetch = realFetch;
});

describe("loadSimObjects", () => {
  test("the file is read once and kept", async () => {
    answer(() => json(FILE));
    expect(await loadSimObjects(URL)).toEqual(FILE);
    await loadSimObjects(URL);
    expect(calls).toBe(1);
  });

  test("a 404 is kept: the episode has no side file", async () => {
    answer(() => json({ detail: "Asset not found" }, 404));
    expect(await loadSimObjects(URL)).toBeNull();
    await loadSimObjects(URL);
    expect(calls).toBe(1);
  });

  test("a network or server error is asked again", async () => {
    answer(() => Promise.reject(new TypeError("network down")));
    expect(await loadSimObjects(URL)).toBeNull();
    answer(() => json({ detail: "boom" }, 500));
    expect(await loadSimObjects(URL)).toBeNull();
    expect(await loadSimObjects(URL)).toBeNull();
    expect(calls).toBe(2);
  });
});
