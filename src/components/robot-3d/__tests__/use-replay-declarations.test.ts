import { setupDom } from "@/components/ds/__tests__/dom";
import { afterEach, beforeEach, describe, expect, mock, test } from "bun:test";
import {
  clearReplayMetaCache,
  loadReplayMeta,
} from "../use-replay-declarations";

setupDom();

// What the panel asks for, and when it asks again: a clean answer (the file,
// or a 404: the dataset has none) is kept for a few minutes; a failed or slow
// request declares nothing now and is asked again on the next mount.
const RECORD = {
  schema: "levi.replay.v1",
  ee_frames: {},
  safety: [],
  episodes: {},
  gripper: {
    features: ["observation.state"],
    name: "gripper",
    meaning: "command",
    open: 1,
    closed: 0,
  },
};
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
beforeEach(() => clearReplayMetaCache());
afterEach(() => {
  globalThis.fetch = realFetch;
});

describe("loadReplayMeta: what is kept", () => {
  test("the file is read once and kept", async () => {
    answer(() => json(RECORD));
    const first = await loadReplayMeta("local/plates", "v2.1");
    expect(first!.gripperCommandKeys).toEqual(["observation.state | gripper"]);
    await loadReplayMeta("local/plates", "v2.1");
    expect(calls).toBe(1);
  });

  test("a 404 is a clean answer (no file: nothing declared) and is kept", async () => {
    answer(() => json({ detail: "Asset not found" }, 404));
    expect(await loadReplayMeta("local/plates", "v2.1")).toBeNull();
    expect(await loadReplayMeta("local/plates", "v2.1")).toBeNull();
    expect(calls).toBe(1);
  });

  test("a network error or a timeout declares nothing now and is asked again", async () => {
    answer(() => Promise.reject(new TypeError("network down")));
    expect(await loadReplayMeta("local/plates", "v2.1")).toBeNull();
    answer(() => json(RECORD));
    const again = await loadReplayMeta("local/plates", "v2.1");
    expect(calls).toBe(1); // the second answer was fetched, not taken from the cache
    expect(again).not.toBeNull();
  });

  test("a server error is not kept either", async () => {
    answer(() => json({ detail: "boom" }, 500));
    expect(await loadReplayMeta("local/plates", "v2.1")).toBeNull();
    await loadReplayMeta("local/plates", "v2.1");
    expect(calls).toBe(2);
  });
});
