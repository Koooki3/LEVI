import { act } from "react";
import { afterEach, describe, expect, test } from "bun:test";
import {
  click,
  render,
  setupDom,
  waitFor,
} from "@/components/ds/__tests__/dom";
import en from "@/i18n/en.json";
import { button, doubleClick, textFields, tick } from "./actions-helpers";
import {
  $,
  dialog,
  keyButton,
  openStep,
  serve,
  text,
} from "./autonomy-helpers";
import {
  callsOf,
  fakeAutonomy,
  keyOf,
  ok,
  refusal,
  runDoc,
} from "./autonomy-fixtures";
import { runView, type KeyView } from "../autonomy-doc";
import { keyChecks, requiredAttest } from "../autonomy-logic";
import {
  useAutonomyActions,
  type AutonomyActions,
  type AutonomyRunPoll,
} from "../use-autonomy";
import { readyView } from "../autonomy-doc";
import type { Polled } from "../use-polled";
import { readyDoc } from "./autonomy-fixtures";

// The level C keys are one press each (owner decision 2026-11-11): no window,
// no tick boxes, nothing typed. The page sends the phrase of the document
// itself and the codes of every check D itself asks before it takes the phrase,
// then the two checks of the stack's windows (all of them, as the press
// states them in the line under the key; the plain start of execute is
// worded beside its button instead, L2-STEP5-SIMPLIFY-1117); the line names the key. A double
// click sends once, a document with no phrase gets nothing sent, and a key
// that the prompt no longer has is not there to press.

setupDom();
afterEach(() => {
  try {
    localStorage.clear();
  } catch {
    // no storage in this DOM
  }
});

const E = en as Record<string, string>;
const states = (host: ParentNode, id: string) =>
  text($(host, `marvel0-autonomy-press-${id}-states`));
async function waitOn(host: ParentNode, id: string) {
  await waitFor(() => !keyButton(host, id)!.disabled, {
    label: `key ${id} to be on`,
  });
}

describe("the key of execute", () => {
  test("one press: D's five checks and the stack's two are written beside the button, the codes of all seven are sent; nothing is ticked or typed", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    await waitOn(f.host, "execute");
    const beside = Array.from(
      f.host.querySelectorAll(
        '[data-testid="marvel0-autonomy-hazard-execute"]',
      ),
    ).map((node) => text(node));
    expect(beside).toEqual([
      E["marvel0.autonomy.hazard.execute"],
      E["marvel0.autonomy.execute.inline"],
    ]);
    expect(keyChecks("execute")).toHaveLength(7);
    expect(
      f.host.querySelectorAll("input[type=checkbox]:not([role=switch])"),
    ).toHaveLength(0);
    expect(
      textFields($(f.host, "marvel0-autonomy-keys") as HTMLElement),
    ).toHaveLength(0);
    expect(document.activeElement).not.toBe(keyButton(f.host, "execute"));
    expect(dialog()).toBeNull();
    // Nothing was sent by all of that.
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("the card quotes the line D is showing, so the person presses on that prompt", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    const quote = $(f.host, "marvel0-autonomy-prompt");
    expect(quote).not.toBeNull();
    expect(text(quote)).toBe(f.state.run!.state.prompt.line);
  });

  test("the phrase sent is the backend's own, word for word, whatever the run is called; a double click is one request", async () => {
    const phrase = "execute some-other-run-name-9";
    const f = await openStep({
      run: runDoc("await_phrase", (doc) => {
        keyOf(doc, "execute")!.phrase = phrase;
      }),
    });
    await waitOn(f.host, "execute");
    await doubleClick(keyButton(f.host, "execute")!);
    await tick(3, 10);
    expect(dialog()).toBeNull();
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(1);
    expect(sent[0].confirm).toBe(phrase);
    expect(sent[0].action).toBe("execute");
    // The closed body of the route: nothing typed, no byte, and the codes of
    // the seven checks (review N6: the server holds the same list).
    expect(Object.keys(sent[0]).sort()).toEqual([
      "action",
      "attest",
      "confirm",
      "request_id",
      "seen",
      "tab_id",
      "token",
    ]);
    expect(sent[0].attest).toEqual(requiredAttest("execute"));
    expect(sent[0].attest).toEqual([
      "scene",
      "limits",
      "checkpoints",
      "providers",
      "hardware",
      "hands_clear",
      "no_client",
    ]);
  });

  test("a document that names no phrase for the key gets nothing sent: the page never makes one up, and says it is the page's own mistake", async () => {
    const f = await openStep({
      run: runDoc("await_phrase", (doc) => {
        keyOf(doc, "execute")!.phrase = null;
      }),
    });
    await waitOn(f.host, "execute");
    await click(keyButton(f.host, "execute"));
    await tick(3, 10);
    expect(callsOf(f.state, "key")).toEqual([]);
    const refused = $(f.host, "marvel0-autonomy-refused");
    expect(refused?.getAttribute("data-code")).toBe("confirm_required");
    expect(refused?.getAttribute("data-internal")).toBe("true");
  });

  test("while the key is on its way it is off and a second press sends nothing", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    await waitOn(f.host, "execute");
    await click(keyButton(f.host, "execute"));
    await click(keyButton(f.host, "execute"));
    await tick(3, 10);
    expect(callsOf(f.state, "key")).toHaveLength(1);
  });
});

describe("the key of execute_variant", () => {
  test("its line states the four items of the policy switch check, D's five, and the stack's two", async () => {
    const f = await openStep({ run: runDoc("await_phrase_variant") });
    await waitOn(f.host, "execute_variant");
    const said = states(f.host, "execute_variant");
    expect(keyChecks("execute_variant")).toHaveLength(11);
    for (const code of [
      "switch_units",
      "switch_ports",
      "switch_gpu",
      "switch_home",
    ])
      expect(said).toContain(E[`marvel0.autonomy.dcheck.${code}`]);
  });

  test("the phrase sent is the long one of the document, once", async () => {
    const f = await openStep({ run: runDoc("await_phrase_variant") });
    await waitOn(f.host, "execute_variant");
    await doubleClick(keyButton(f.host, "execute_variant")!);
    await tick(3, 10);
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(1);
    expect(sent[0].confirm).toBe(
      f.state.run!.keys.find((k: { id: string }) => k.id === "execute_variant")
        .phrase,
    );
    expect(sent[0].confirm).toMatch(/ after policy switch check$/);
    // The eleven codes of the long variant, in the order of the line.
    expect(sent[0].attest).toEqual(requiredAttest("execute_variant"));
    expect((sent[0].attest as string[]).slice(0, 4)).toEqual([
      "switch_units",
      "switch_ports",
      "switch_gpu",
      "switch_home",
    ]);
  });
});

describe("the forced end", () => {
  test("its line states the stack's two checks and names the button; one press sends the document's phrase once", async () => {
    const f = await openStep({ run: runDoc("stalled") });
    const fold = $(f.host, "marvel0-autonomy-end")!;
    expect(text($(fold, "marvel0-autonomy-end-states"))).toBe(
      E["marvel0.ctl.press.states"]
        .replace("{button}", E["marvel0.autonomy.end.button"])
        .replace(
          "{checks}",
          keyChecks("end")
            .map((c) => E[c.label])
            .join("; "),
        ),
    );
    await doubleClick(button(fold, E["marvel0.autonomy.end.button"])!);
    await tick(3, 10);
    expect(callsOf(f.state, "end")).toEqual([
      {
        request_id: expect.any(String),
        confirm: f.state.run!.end.phrase,
        attest: ["hands_clear", "no_client"],
      },
    ]);
  });

  test("a refused end is shown beside the button", async () => {
    const f = await openStep({ run: runDoc("stalled") });
    f.state.answer = (call) =>
      call.op === "end"
        ? refusal(409, "end_not_allowed")
        : ok({ accepted: true }, 202);
    const fold = $(f.host, "marvel0-autonomy-end")!;
    await click(button(fold, E["marvel0.autonomy.end.button"])!);
    await tick(3, 10);
    expect($(fold, "marvel0-autonomy-end-refused")).not.toBeNull();
  });
});

describe("a key that the prompt no longer has is not there to press", () => {
  async function ready(f: Awaited<ReturnType<typeof openStep>>, id: string) {
    await waitOn(f.host, id);
    expect(keyButton(f.host, id)).not.toBeNull();
  }

  test("another state: the key is gone and nothing was sent", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    await ready(f, "execute");
    await serve(f, runDoc("services"));
    expect(keyButton(f.host, "execute")).toBeNull();
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("the same prompt printed again (a new prompt id, even with the same counter): the key waits its delay again, then a press goes with the new id", async () => {
    const f = await openStep({
      run: runDoc("await_phrase"),
      limits: { armDelayMs: 600 },
    });
    await ready(f, "execute");
    const again = structuredClone(f.state.run!);
    again.state.prompt.id = `${again.state.prompt.id}9`;
    f.state.run = again; // the counter is the same on purpose
    await tick(4, 30);
    // The window used to close on this; now the person must look at the new
    // printing, so the 1.5 s delay (here 0.6 s) starts over: the key is off.
    expect(keyButton(f.host, "execute")!.disabled).toBe(true);
    expect(text(keyButton(f.host, "execute")!.closest(".rg-akey"))).toMatch(
      /Available in/,
    );
    await click(keyButton(f.host, "execute"));
    expect(callsOf(f.state, "key")).toEqual([]);
    await waitOn(f.host, "execute");
    await click(keyButton(f.host, "execute"));
    await tick(3, 10);
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(1);
    expect((sent[0].seen as { prompt_id: string }).prompt_id).toBe(
      again.state.prompt.id,
    );
  });

  test("the same counter and id but a prompt of another kind: the key is gone", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    await ready(f, "execute");
    const other = structuredClone(f.state.run!);
    other.state.prompt.kind = "inventory";
    f.state.run = other;
    await tick(4, 30);
    expect(keyButton(f.host, "execute")?.disabled ?? true).toBe(true);
    await click(keyButton(f.host, "execute"));
    expect(callsOf(f.state, "key")).toEqual([]);
  });

  test("a key the document no longer offers: it is gone", async () => {
    const f = await openStep({ run: runDoc("await_phrase") });
    await ready(f, "execute");
    const gone = structuredClone(f.state.run!);
    gone.keys = [];
    gone.state.seq += 1;
    f.state.run = gone;
    await tick(4, 30);
    expect(keyButton(f.host, "execute")).toBeNull();
    expect(callsOf(f.state, "key")).toEqual([]);
  });
});

// The second layer, below the buttons and the window: what `pressKey` itself
// refuses, called with the views a window could be holding.
describe("pressKey on its own", () => {
  function harness() {
    const f = fakeAutonomy({});
    const ready = readyView(readyDoc("prepared_ready"), new Set())!;
    const seen: { actions: AutonomyActions | null } = { actions: null };
    const run = {
      loaded: true,
      value: null,
      current: true,
      problem: null,
      lastOk: Date.now(),
      refresh: async () => {},
      lastSeen: null,
    } as AutonomyRunPoll;
    const polled = {
      loaded: true,
      value: ready,
      current: true,
      problem: null,
      lastOk: Date.now(),
      refresh: async () => {},
    } as Polled<typeof ready>;
    function Probe() {
      seen.actions = useAutonomyActions(f.api, run, polled, {
        tabId: "tab-test-1",
      });
      return null;
    }
    return { f, seen, element: <Probe /> };
  }
  const known = new Set(Object.keys(en));
  const viewOf = (
    name: string,
    change?: (doc: ReturnType<typeof runDoc>) => void,
  ) => runView(runDoc(name, change), known)!;
  const keyIn = (view: ReturnType<typeof viewOf>, id: string): KeyView =>
    view.keys.find((k) => k.id === id)!;

  test("it sends a level C key with the document's phrase, and only that", async () => {
    const { f, seen, element } = harness();
    await render(element);
    const view = viewOf("await_phrase");
    const key = keyIn(view, "execute");
    await act(async () => {
      expect(await seen.actions!.pressKey(key, view, "execute zzz")).toBe(
        false,
      );
      expect(await seen.actions!.pressKey(key, view)).toBe(false);
      expect(await seen.actions!.pressKey(key, view, "")).toBe(false);
    });
    expect(callsOf(f.state, "key")).toEqual([]);
    expect(seen.actions!.refused?.failure.code).toBe("confirm_required");
    const ticks = requiredAttest("execute");
    await act(async () => {
      expect(await seen.actions!.pressKey(key, view, key.phrase!, ticks)).toBe(
        true,
      );
    });
    expect(callsOf(f.state, "key")).toHaveLength(1);
    expect(callsOf(f.state, "key")[0].confirm).toBe(key.phrase);
  });

  test("it sends a key that has ticks with all of their codes and nothing else (SAFETY N6)", async () => {
    const { f, seen, element } = harness();
    await render(element);
    const view = viewOf("await_phrase");
    const key = keyIn(view, "execute");
    const ticks = requiredAttest("execute");
    const wrong: Array<readonly string[] | undefined> = [
      undefined,
      [],
      ticks.slice(1), // one short
      ticks.slice(0, -1),
      [...ticks, "scene_ready"], // one too many
      [...ticks].reverse(), // the order is the window's
      ticks.map((code) => (code === "scene" ? "limits" : code)),
    ];
    for (const attest of wrong) {
      await act(async () => {
        expect(
          await seen.actions!.pressKey(key, view, key.phrase!, attest),
        ).toBe(false);
      });
      expect(seen.actions!.refused?.failure.code).toBe("attest_incomplete");
    }
    expect(callsOf(f.state, "key")).toEqual([]);
    // The release of a round: its one tick; a key with no ticks sends none.
    const release = viewOf("await_release");
    await act(async () => {
      expect(
        await seen.actions!.pressKey(keyIn(release, "release_round"), release),
      ).toBe(false);
    });
    expect(seen.actions!.refused?.failure.code).toBe("attest_incomplete");
    expect(callsOf(f.state, "key")).toEqual([]);
    await act(async () => {
      expect(
        await seen.actions!.pressKey(
          keyIn(release, "release_round"),
          release,
          undefined,
          ["scene_ready"],
        ),
      ).toBe(true);
    });
    const inventory = viewOf("await_inventory");
    await act(async () => {
      expect(
        await seen.actions!.pressKey(keyIn(inventory, "quit"), inventory),
      ).toBe(true);
    });
    const sent = callsOf(f.state, "key");
    expect(sent).toHaveLength(2);
    expect(sent[0].attest).toEqual(["scene_ready"]);
    expect(sent[1]).not.toHaveProperty("attest");
  });

  test("the forced end is not sent without its two ticks", async () => {
    const { f, seen, element } = harness();
    await render(element);
    for (const attest of [
      undefined,
      [],
      ["hands_clear"],
      ["no_client", "hands_clear"],
      ["estop_hand", "hands_clear", "no_client"], // the tick that is gone
    ]) {
      await act(async () => {
        expect(await seen.actions!.end("end terminal D", attest)).toBe(false);
      });
      expect(seen.actions!.refused?.failure.code).toBe("attest_incomplete");
    }
    expect(callsOf(f.state, "end")).toEqual([]);
  });

  test("it sends nothing while the prompt on D's screen is not the one of the key", async () => {
    const { f, seen, element } = harness();
    await render(element);
    const view = viewOf("await_phrase", (doc) => {
      doc.state.prompt.kind = "release";
    });
    const key = keyIn(view, "execute");
    await act(async () => {
      expect(await seen.actions!.pressKey(key, view, key.phrase!)).toBe(false);
    });
    expect(callsOf(f.state, "key")).toEqual([]);
    expect(seen.actions!.refused?.failure.code).toBe("stale_page");
    // No prompt at all.
    const bare = viewOf("await_phrase", (doc) => {
      doc.state.prompt = null;
    });
    await act(async () => {
      expect(
        await seen.actions!.pressKey(keyIn(bare, "execute"), bare, key.phrase!),
      ).toBe(false);
    });
    expect(callsOf(f.state, "key")).toEqual([]);
  });
});

describe("the Enter that asks to resume", () => {
  // Both kinds of wait are level B now (which kind a wait is rests on an
  // inference, so the asking Enter has the delay, the gap and the presence
  // check too); the line under the key must not say "D resumes at once" for
  // the one that asks a second time, and must not hide it for the one that
  // does.
  test("a wait that asks again: step 1 of 2, with the warning that a D that resumes at once would move the arm", async () => {
    const f = await openStep({ run: runDoc("await_resume") });
    const key = f.state.run!.keys.find(
      (k: { id: string }) => k.id === "resume_ask",
    );
    expect(key.level).toBe("B");
    await waitOn(f.host, "resume_ask");
    const d = text($(f.host, "marvel0-autonomy-press-resume_ask"));
    expect(d).toContain(E["marvel0.autonomy.hazard.resume_ask_confirm"]);
    expect(d).not.toContain(E["marvel0.autonomy.hazard.resume_ask"]);
    expect(
      text(keyButton(f.host, "resume_ask")!.closest(".rg-akey")),
    ).toContain(E["marvel0.autonomy.motion.may_move"]);
  });

  test("a wait D resumes on at once: said so", async () => {
    const f = await openStep({ run: runDoc("await_resume_direct") });
    await waitOn(f.host, "resume_ask");
    const d = text($(f.host, "marvel0-autonomy-press-resume_ask"));
    expect(d).toContain(E["marvel0.autonomy.hazard.resume_ask"]);
    expect(d).not.toContain(E["marvel0.autonomy.hazard.resume_ask_confirm"]);
  });
});
