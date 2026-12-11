import { act } from "react";
import { afterEach, describe, expect, test } from "bun:test";
import {
  click,
  press,
  setupDom,
  unmountAll,
  waitFor,
} from "@/components/ds/__tests__/dom";
import en from "@/i18n/en.json";
import { doubleClick, textFields, tick } from "./actions-helpers";
import { stateHintKey } from "../autonomy-logic";
import type { StopPhase } from "../autonomy-doc";
import {
  $,
  dialog,
  keyButton,
  openStep,
  serve,
  shownKeys,
  text,
  wait,
} from "./autonomy-helpers";
import {
  RUN_ANSWERS,
  RUN_REFUSALS,
  RUN_VIEWS,
  callsOf,
  keyOf,
  noAnswer,
  readyDoc,
  refusal,
  runDoc,
} from "./autonomy-fixtures";

setupDom();
afterEach(() => {
  try {
    localStorage.clear();
  } catch {
    // no storage in this DOM
  }
});

const E = en as Record<string, string>;

/** What each state shows as keys, by hand from the design's key table. */
const KEYS_OF: Record<string, string[]> = {
  idle: [],
  launching: [],
  await_phrase: ["execute"],
  await_phrase_variant: ["execute", "execute_variant"],
  services: [],
  // the three homing keys are one button (`macro_home`, autonomy-macro-run.test.tsx)
  await_home_o: ["macro_home", "quit"],
  await_home_p: ["macro_home", "quit"],
  await_home_h: ["macro_home", "quit"],
  // inventory_yes is one button with the release (`macro_inventory`)
  await_inventory: ["macro_inventory", "inventory_no", "quit"],
  await_release: ["release_round", "quit"],
  forward_running: ["verdict_success", "verdict_failure", "verdict_discard"],
  closing: [],
  reverse_running: [],
  await_resume: ["resume_ask", "quit"],
  await_resume_confirm: ["resume_confirm", "resume_cancel", "quit"],
  await_assist: [
    "assist_x_pos",
    "assist_x_neg",
    "assist_y_pos",
    "assist_y_neg",
    "assist_z_pos",
    "assist_z_neg",
    "assist_close",
    "assist_lift",
    "assist_open",
    "assist_handback",
    "assist_abort",
  ],
  busy: [],
  stopping: [],
  stalled: [],
  fault_locked: [],
  orphaned: [],
  unknown: [],
  ended: [],
};
const CASES = RUN_VIEWS.map((name) => [name, runDoc(name).state.id as string]);

describe("every state of the backend's samples", () => {
  // One test per sample: the card names the state, says what D waits for and
  // offers exactly the keys of that state.
  for (const [name, id] of CASES)
    test(`${name}: the state in words, what D waits for, the keys of that state`, async () => {
      const doc = runDoc(name);
      const { host } = await openStep({
        run: doc,
        ready: readyDoc("prepared_ready"),
      });
      if (id === "idle") {
        expect($(host, "marvel0-autonomy-run")).toBeNull();
        return;
      }
      const card = $(host, "marvel0-autonomy-run")!;
      expect(card.getAttribute("data-state")).toBe(id);
      expect(text($(host, "marvel0-autonomy-state"))).toBe(
        E[`marvel0.autonomy.state.${id}`],
      );
      // The sentence of a state that follows a Stop is by what D has said back.
      expect(text($(host, "marvel0-autonomy-hint"))).toBe(
        E[
          stateHintKey(
            id as never,
            doc.stop.phase as StopPhase,
            doc.state.reason as string,
            doc.stop.allowed as boolean,
          )
        ],
      );
      // A refused key of the state is shown as well, with its reason.
      // (a takeover whose screen drifted is `unknown` with the abort alone)
      const expected = (
        name === "unknown_assist_drift" ? ["assist_abort"] : KEYS_OF[id]
      ).filter((key) =>
        doc.keys.some(
          (k: { id: string }) =>
            k.id === key ||
            (key === "macro_home" && k.id.startsWith("home_")) ||
            (key === "macro_inventory" && k.id === "inventory_yes"),
        ),
      );
      const shown = shownKeys(host).filter(Boolean) as string[];
      expect([...shown].sort()).toEqual([...expected].sort());
    });

  test("a key the state does not have is not a button at all: nothing is shown disabled for the sake of looking complete", async () => {
    const { host } = await openStep({ run: runDoc("await_release") });
    for (const id of [
      "inventory_yes",
      "macro_inventory",
      "home_o",
      "verdict_success",
      "resume_ask",
      "execute",
    ])
      expect(keyButton(host, id)).toBeNull();
  });

  test("every key button carries its byte as a badge and its label as text, not only as a title", async () => {
    const { host } = await openStep({ run: runDoc("await_inventory") });
    // the one button of the inventory + release sequence shows both keys
    const yes = keyButton(host, "macro_inventory")!;
    expect(yes.querySelector("kbd")!.textContent).toBe("y Enter");
    expect(text(yes)).toContain(E["marvel0.autonomy.macro.inventory.label"]);
    expect(yes.getAttribute("title")).toBeNull();
    expect(keyButton(host, "quit")!.querySelector("kbd")!.textContent).toBe(
      "q",
    );
    expect(
      keyButton(host, "inventory_no")!.querySelector("kbd")!.textContent,
    ).toBe("n");
  });

  test("no key of the terminal is a keyboard shortcut of the page", async () => {
    const { host, state } = await openStep({ run: runDoc("await_inventory") });
    for (const key of [
      "y",
      "n",
      "q",
      "Enter",
      "s",
      "f",
      "d",
      "o",
      "p",
      "h",
      "Escape",
      "c",
    ]) {
      await press(document.body, key);
      await press(host, key);
      await act(async () => {
        window.dispatchEvent(
          new KeyboardEvent("keydown", { key, bubbles: true }),
        );
        document.dispatchEvent(
          new KeyboardEvent("keyup", { key, bubbles: true }),
        );
      });
    }
    await tick(3, 10);
    expect(callsOf(state, "key")).toEqual([]);
    expect(callsOf(state, "stop")).toEqual([]);
    expect(document.querySelectorAll("[accesskey]")).toHaveLength(0);
  });
});

describe("a level A key is one click", () => {
  test("n sends one key request with exactly the closed body of the route, and nothing else", async () => {
    const { host, state } = await openStep({ run: runDoc("await_inventory") });
    await doubleClick(keyButton(host, "inventory_no"));
    await tick(3, 10);
    const sent = callsOf(state, "key");
    expect(sent).toHaveLength(1);
    const doc = runDoc("await_inventory");
    expect(sent[0]).toEqual({
      request_id: expect.stringMatching(/^[A-Za-z0-9._:-]{8,80}$/),
      action: "inventory_no",
      seen: {
        run_id: doc.run_id,
        state_seq: doc.state.seq,
        prompt_id: doc.state.prompt.id,
      },
      token: keyOf(doc, "inventory_no")!.token,
      tab_id: expect.any(String),
    });
    expect(Object.keys(sent[0]).sort()).toEqual([
      "action",
      "request_id",
      "seen",
      "tab_id",
      "token",
    ]);
    expect(state.order.filter((op) => op !== "presence")).toEqual(["key"]);
  });

  test("after the click the key is shown as sent, not resent, and every other key of the prompt is off; the page does not move the state on by itself", async () => {
    const { host, state } = await openStep({ run: runDoc("await_inventory") });
    await click(keyButton(host, "quit"));
    await tick(3, 10);
    expect(keyButton(host, "quit")!.disabled).toBe(true);
    expect(
      text(
        $(host, "marvel0-autonomy-keys")!.querySelector(
          '[data-action="quit"]',
        )!,
      ),
    ).toContain(E["marvel0.autonomy.lock.sent"]);
    for (const id of ["macro_inventory", "inventory_no"]) {
      expect(keyButton(host, id)!.disabled).toBe(true);
      expect(text(keyButton(host, id)!.closest(".rg-akey"))).toContain(
        E["marvel0.autonomy.err.key_sent"],
      );
    }
    // Still the same state: nothing was moved on by the page.
    expect($(host, "marvel0-autonomy-run")!.getAttribute("data-state")).toBe(
      "await_inventory",
    );
    expect(callsOf(state, "key")).toHaveLength(1);
  });

  test("the next prompt unlocks the keys of the next prompt", async () => {
    const f = await openStep({ run: runDoc("await_inventory") });
    await click(keyButton(f.host, "inventory_no"));
    await serve(f, runDoc("await_release"));
    expect(keyButton(f.host, "release_round")).not.toBeNull();
    expect(text(keyButton(f.host, "quit")!.closest(".rg-akey"))).not.toContain(
      E["marvel0.autonomy.lock.sent"],
    );
    expect(keyButton(f.host, "quit")!.disabled).toBe(false);
  });

  test("a key not seen taken after the time is said so, and is not sent again", async () => {
    const f = await openStep({
      run: runDoc("await_inventory"),
      limits: { sentUnseenMs: 150 },
    });
    await click(keyButton(f.host, "quit"));
    await wait(250);
    expect(text(keyButton(f.host, "quit")!.closest(".rg-akey"))).toContain(
      E["marvel0.autonomy.lock.unseen"],
    );
    expect(keyButton(f.host, "quit")!.disabled).toBe(true);
    expect(callsOf(f.state, "key")).toHaveLength(1);
  });

  test("a refusal is shown in words and the keys come back from the next read: a stale page sends nothing and locks nothing", async () => {
    const f = await openStep({ run: runDoc("await_inventory") });
    f.state.answer = (call) =>
      call.op === "key"
        ? refusal(409, "stale_page", {}, "English words")
        : { ok: true, status: 202, data: {} };
    await click(keyButton(f.host, "quit"));
    await tick(3, 10);
    expect(text($(f.host, "marvel0-autonomy-refused"))).toContain(
      E["marvel0.autonomy.err.stale_page"],
    );
    expect(keyButton(f.host, "quit")!.disabled).toBe(false);
  });

  test("a key answers a prompt: with no prompt in the document the key is off, with the page's own reason, and nothing can be sent", async () => {
    const f = await openStep({
      run: runDoc("await_inventory", (doc) => (doc.state.prompt = null)),
    });
    expect(keyButton(f.host, "quit")!.disabled).toBe(true);
    expect(text(keyButton(f.host, "quit")!.closest(".rg-akey"))).toContain(
      E["marvel0.autonomy.local.prompt_mismatch"],
    );
    await click(keyButton(f.host, "quit"));
    await tick(3, 10);
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("a request with no answer may have arrived: it says so and is not sent again", async () => {
    const f = await openStep({ run: runDoc("await_inventory") });
    f.state.answer = (call) =>
      call.op === "key" ? noAnswer() : { ok: true, status: 202, data: {} };
    await click(keyButton(f.host, "quit"));
    await tick(3, 10);
    expect(keyButton(f.host, "quit")!.disabled).toBe(true);
    expect(text(keyButton(f.host, "quit")!.closest(".rg-akey"))).toContain(
      E["marvel0.autonomy.lock.unseen"],
    );
    await click(keyButton(f.host, "quit"));
    expect(callsOf(f.state, "key")).toHaveLength(1);
  });
});

describe("the backend's own answers and refusals", () => {
  test("a key accepted the way the backend answers it: the page keeps the key as sent", async () => {
    const f = await openStep({ run: runDoc("await_inventory") });
    f.state.answer = (call) =>
      call.op === "key"
        ? { ok: true, status: 202, data: RUN_ANSWERS.key }
        : { ok: true, status: 202, data: {} };
    await click(keyButton(f.host, "quit"));
    await tick(3, 10);
    expect(text(keyButton(f.host, "quit")!.closest(".rg-akey"))).toContain(
      E["marvel0.autonomy.lock.sent"],
    );
    expect($(f.host, "marvel0-autonomy-refused") === null).toBe(true);
  });

  // Every refusal the backend can give to a key, one test each: it is shown in
  // the page's words (never the server's English), and what the backend locked
  // for the prompt is shown locked at once.
  for (const [code, entry] of Object.entries(RUN_REFUSALS))
    test(`the refusal ${code} of a key is in the page's words`, async () => {
      const f = await openStep({ run: runDoc("await_inventory") });
      f.state.answer = (call) =>
        call.op === "key"
          ? refusal(entry.status, code, entry.detail, "SERVER ENGLISH")
          : { ok: true, status: 202, data: {} };
      await click(keyButton(f.host, "quit"));
      await tick(3, 10);
      const block = $(f.host, "marvel0-autonomy-refused");
      expect(block !== null).toBe(true);
      expect(block!.textContent).not.toContain("SERVER ENGLISH");
      expect(block!.querySelector("[lang=en]") === null).toBe(true);
    });
});

describe("a level B key is one press after its delay", () => {
  // The verdict keys are the level B keys that carry a line of their own under
  // the button (the release of a round and the inventory are worded beside
  // theirs, one click each: see autonomy-review2).
  const verdict = () => runDoc("forward_running");

  test("the key is on after the delay, the line under it says what the press does, and nothing is sent until it is pressed: no window, no tick box", async () => {
    const f = await openStep({ run: verdict() });
    await wait(200);
    const line = $(f.host, "marvel0-autonomy-press-verdict_success")!;
    expect(text(line)).toContain(E["marvel0.autonomy.hazard.verdict"]);
    expect(dialog()).toBeNull();
    expect(f.host.querySelectorAll("input[type=checkbox]")).toHaveLength(0);
    expect(
      textFields($(f.host, "marvel0-autonomy-keys") as HTMLElement),
    ).toHaveLength(0);
    expect(document.activeElement).not.toBe(
      keyButton(f.host, "verdict_success"),
    );
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("the key is off with the time left under it until the delay after it appeared has passed; then one press sends it, and two clicks send one key", async () => {
    const f = await openStep({
      run: verdict(),
      limits: { armDelayMs: 400 },
    });
    const note = () =>
      text(keyButton(f.host, "verdict_success")!.closest(".rg-akey"));
    expect(keyButton(f.host, "verdict_success")!.disabled).toBe(true);
    expect(note()).toMatch(/Available in 0\.\d s/);
    // A click on a key that is not on does nothing at all.
    await click(keyButton(f.host, "verdict_success"));
    expect(callsOf(f.state, "key")).toEqual([]);
    await waitFor(() => !keyButton(f.host, "verdict_success")!.disabled, {
      label: "the delay to pass",
    });
    expect(note()).not.toMatch(/Available in/);
    await doubleClick(keyButton(f.host, "verdict_success")!);
    await tick(3, 10);
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(1);
    const doc = verdict();
    expect(sent[0]).toMatchObject({
      action: "verdict_success",
      token: keyOf(doc, "verdict_success")!.token,
      seen: {
        run_id: doc.run_id,
        state_seq: doc.state.seq,
        prompt_id: doc.state.prompt.id,
      },
    });
    expect(sent[0]).not.toHaveProperty("confirm");
    expect(sent[0]).not.toHaveProperty("attest");
    expect(dialog()).toBeNull();
  });

  test("the real delay is 1.5 s: the key is off when it appears and on after it", async () => {
    const f = await openStep({
      run: runDoc("await_release"),
      limits: { armDelayMs: 1500, docStaleMs: 60_000 },
    });
    const key = () => keyButton(f.host, "release_round")!;
    expect(key().disabled).toBe(true);
    expect(text(key().closest(".rg-akey"))).toMatch(/Available in 1\.[0-5] s/);
    await wait(1000);
    expect(key().disabled).toBe(true);
    await waitFor(() => !key().disabled, {
      timeoutMs: 1500,
      label: "1.5 s to pass",
    });
  });

  test("3 s after a key, the next level B key waits again (the gap), a level A key does not", async () => {
    const f = await openStep({
      run: runDoc("await_inventory"),
      limits: { armDelayMs: 50, keyGapMs: 700, sentUnseenMs: 5000 },
    });
    await waitFor(() => !keyButton(f.host, "inventory_no")!.disabled, {
      label: "the first delay",
    });
    await click(keyButton(f.host, "inventory_no"));
    await tick(3, 10);
    expect(callsOf(f.state, "key")).toHaveLength(1);
    // The backend moves on to the next prompt at once; its level B key is new
    // and sits behind both the 50 ms delay and the gap after the last key.
    await serve(f, runDoc("await_release"));
    await wait(150);
    expect(keyButton(f.host, "release_round")!.disabled).toBe(true);
    expect(
      text(keyButton(f.host, "release_round")!.closest(".rg-akey")),
    ).toMatch(/Available in/);
    // The quit key of the same prompt was never held back.
    expect(keyButton(f.host, "quit")!.disabled).toBe(false);
    await waitFor(() => !keyButton(f.host, "release_round")!.disabled, {
      label: "the gap to pass",
    });
  });

  test("a prompt that moved on takes the key with it: nothing is sent for the old one", async () => {
    const f = await openStep({ run: verdict() });
    await wait(200);
    await serve(
      f,
      runDoc("forward_running", (doc) => {
        doc.state.seq += 1;
        doc.state.prompt.id = "round:99999";
      }),
    );
    expect(callsOf(f.state, "key")).toEqual([]);
    // The press after the move goes with the new prompt, never the old one.
    await waitFor(() => !keyButton(f.host, "verdict_success")!.disabled, {
      label: "the key of the new prompt",
    });
    await click(keyButton(f.host, "verdict_success"));
    await tick(3, 10);
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(1);
    expect((sent[0].seen as { prompt_id: string }).prompt_id).toBe(
      "round:99999",
    );
  });

  test("a key that is gone from the document is not there to press", async () => {
    const f = await openStep({ run: verdict() });
    await wait(200);
    await serve(
      f,
      runDoc(
        "forward_running",
        (doc) =>
          (doc.keys = doc.keys.filter(
            (k: { id: string }) => k.id !== "verdict_success",
          )),
      ),
    );
    expect(keyButton(f.host, "verdict_success")).toBeNull();
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("a key cannot be sent after the read went stale", async () => {
    const f = await openStep({
      run: verdict(),
      limits: { docStaleMs: 300 },
    });
    await waitFor(() => !keyButton(f.host, "verdict_success")!.disabled, {
      label: "the key to be on",
    });
    f.state.run = null; // the reads fail from now on
    await wait(600);
    // The card no longer offers keys it cannot vouch for: gone or off.
    const stale = keyButton(f.host, "verdict_success");
    expect(stale === null || stale.disabled).toBe(true);
    if (stale) await click(stale);
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("a refusal is shown beside the keys in words", async () => {
    const f = await openStep({ run: verdict() });
    f.state.answer = (call) =>
      call.op === "key"
        ? refusal(429, "key_too_soon")
        : { ok: true, status: 202, data: {} };
    // The clock refreshes asynchronously; elapsed wall time alone does not
    // prove that React has enabled the key.
    await waitFor(() => !keyButton(f.host, "verdict_success")!.disabled, {
      label: "the verdict key to be armed",
    });
    await click(keyButton(f.host, "verdict_success"));
    await waitFor(
      () =>
        text($(f.host, "marvel0-autonomy-refused")).includes(
          E["marvel0.autonomy.err.key_too_soon"],
        ),
      { label: "the key refusal in words" },
    );
  });

  test("the verdict keys sit in the second column and say that the arm moves; the label is the person's", async () => {
    const f = await openStep({ run: runDoc("forward_running") });
    const keys = $(f.host, "marvel0-autonomy-keys")!;
    expect(keys.querySelector('[data-slot="first"]')).toBeNull();
    const second = keys.querySelector('[data-slot="second"]')!;
    expect(second.querySelectorAll("button")).toHaveLength(3);
    expect(text(second)).toContain(E["marvel0.autonomy.keys.second"]);
    expect(text($(f.host, "marvel0-autonomy-moves-verdict_success"))).toBe(
      E["marvel0.autonomy.motion.arm_moves"],
    );
    await wait(200);
    expect(text($(f.host, "marvel0-autonomy-press-verdict_discard"))).toContain(
      E["marvel0.autonomy.hazard.discard"],
    );
  });

  test("after a verdict the three keys are off with the backend's reason", async () => {
    const { host } = await openStep({
      run: runDoc("forward_running_verdict_used"),
    });
    for (const id of [
      "verdict_success",
      "verdict_failure",
      "verdict_discard",
    ]) {
      expect(keyButton(host, id)!.disabled).toBe(true);
      expect(text(keyButton(host, id)!.closest(".rg-akey"))).toContain(
        E["marvel0.autonomy.err.verdict_once"],
      );
    }
  });

  test("the progress of the forward subtask and of the rounds, from the journal", async () => {
    const { host } = await openStep({ run: runDoc("forward_running") });
    expect($(host, "marvel0-autonomy-progress")).toBeNull();
    expect(text($(host, "marvel0-autonomy-overview-round"))).toBe("1 / 5");
    expect(text($(host, "marvel0-autonomy-overview-step"))).toBe("66 / 200");
    expect(text($(host, "marvel0-autonomy-overview-released"))).toBe("1");
    expect(text($(host, "marvel0-autonomy-overview-discarded"))).toBe("0");
  });
});

describe("what the card says when it can only watch", () => {
  test("a run another core owns: its own sentence, Stop off with the backend's reason, no key", async () => {
    const { host } = await openStep({ run: runDoc("unknown_other_core") });
    expect(text($(host, "marvel0-autonomy-hint"))).toBe(
      E["marvel0.autonomy.hint.unknown_other_core"],
    );
    expect(
      ($(host, "marvel0-autonomy-stop") as HTMLButtonElement).disabled,
    ).toBe(true);
    // The reason in the Stop frame's own words: the start refusal's sentence
    // of the same code ("another terminal drives this run name") is not it.
    expect(text($(host, "marvel0-autonomy-stop-caption"))).toBe(
      `${E["marvel0.autonomy.stop.off"]} ${E["marvel0.autonomy.stop.why.driven_elsewhere"]}`,
    );
    expect(host.querySelectorAll("div.rg-akey")).toHaveLength(0);
  });
});

test("a third page opened while two are still mounted is refused, naming unmountAll", async () => {
  await openStep({ run: runDoc("idle") });
  await openStep({ run: runDoc("idle") });
  await expect(openStep({ run: runDoc("idle") })).rejects.toThrow("unmountAll");
});

describe("the edge of the card follows what can be trusted", () => {
  const edge = async (
    name: string,
    change?: (doc: ReturnType<typeof runDoc>) => void,
  ) => {
    // one page at a time (see unmountAll): five pages polling at once outran
    // the test limit on CI (run 48838396444)
    await unmountAll();
    const { host } = await openStep({ run: runDoc(name, change) });
    return $(host, "marvel0-autonomy-run")!.className;
  };

  test("a Stop D has not acknowledged is red: the arm may still be moving, and a green edge would say the opposite", async () => {
    for (const phase of ["sent", "unconfirmed", "retried"])
      expect([
        phase,
        await edge("stopping", (doc) => (doc.stop.phase = phase)),
      ]).toEqual([phase, expect.stringContaining("rg-card--red")]);
    expect(await edge("stopping_unconfirmed")).toContain("rg-card--red");
    expect(await edge("orphaned")).toContain("rg-card--red");
  });

  test("an acknowledged Stop is not green either (it is wrapping up), and a run that goes well is", async () => {
    const acked = await edge("stopping");
    expect(acked).not.toContain("rg-card--red");
    expect(acked).not.toContain("rg-card--ok");
    expect(await edge("stopping_acked_elsewhere")).not.toContain("rg-card--ok");
    expect(await edge("forward_running")).toContain("rg-card--ok");
    expect(await edge("stalled")).toContain("rg-card--red");
  });
});
