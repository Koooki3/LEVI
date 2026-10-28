import { describe, expect, test } from "bun:test";
import {
  TASK_SET_MAX,
  canUse,
  initialSpeech,
  readMatch,
  readTaskSet,
  shownTaskSet,
  speechReducer,
  stepChoices,
  taskSetPrompts,
  usablePrompts,
  type Match,
  type Proposal,
  type SpeechState,
} from "../speech-logic";
import {
  KNOWN,
  matchA,
  matchC,
  matchV,
  taskSetOf,
  taskStep,
} from "./speech-fixtures";

// The task set preview in the model of the voice card: what is read from an
// answer, what is shown, and which sentences Use may hand over. A set is a
// preview, so every rule here is one of fail-closed reading.

const SET = taskSetOf([taskStep(1, [KNOWN[2]]), taskStep(2, [KNOWN[1]])]);
const match = (over: Record<string, unknown> = {}): Match =>
  readMatch(matchC({ task_set: SET, ...over }))!;

describe("reading the task set of an answer", () => {
  test("reads ordered steps with their sentences, grades and words", () => {
    const set = match().taskSet!;
    expect(set.steps.map((step) => step.index)).toEqual([1, 2]);
    expect(set.steps.map((step) => step.best?.prompt)).toEqual([
      KNOWN[2],
      KNOWN[1],
    ]);
    expect(set.steps.map((step) => step.tier)).toEqual(["A", "A"]);
    expect(set.steps[0]!.heard).toBe("step 1 words");
    expect(set.spokenSteps).toBe(2);
    expect(set.reordered).toBe(false);
    expect(set.orderUncertain).toBe(false);
  });

  test("an answer without a task set (an older server) has none, and the rest still reads", () => {
    const read = readMatch(matchA(KNOWN[2]))!;
    expect(read.taskSet).toBeNull();
    expect(read.best?.prompt).toBe(KNOWN[2]);
    expect(shownTaskSet(read)).toBeNull();
  });

  test("a step sentence outside the allowed list leaves no set (and no other change)", () => {
    for (const bad of [
      taskStep(2, ["rm -rf /"]),
      taskStep(2, [KNOWN[1], "format the disk"]),
      taskStep(2, [KNOWN[1], KNOWN[2]], { best: { prompt: " " + KNOWN[1] } }),
      taskStep(2, [KNOWN[1]], { heard: "" }),
    ]) {
      const read = match({
        task_set: taskSetOf([taskStep(1, [KNOWN[2]]), bad]),
      });
      expect(read.taskSet).toBeNull();
      expect(read.allowed).toEqual(KNOWN);
    }
  });

  test("shapes that cannot be trusted leave no set", () => {
    const one = taskStep(1, [KNOWN[2]]);
    const cases: unknown[] = [
      null,
      "steps",
      { ...SET, steps: "no" },
      { ...SET, spoken_steps: "2" },
      { ...SET, spoken_steps: 1 }, // fewer spoken steps than steps
      taskSetOf([{ ...one, tier: "V" }, taskStep(2, [KNOWN[1]])]),
      taskSetOf([{ ...one, tier: "Z" }, taskStep(2, [KNOWN[1]])]),
      taskSetOf([{ ...one, index: 0 }, taskStep(2, [KNOWN[1]])]),
      taskSetOf([{ ...one, index: 1.5 }, taskStep(2, [KNOWN[1]])]),
      taskSetOf([{ ...one, spoken: [] }, taskStep(2, [KNOWN[1]])]),
      taskSetOf([{ ...one, best: null }, taskStep(2, [KNOWN[1]])]), // A without a sentence
      taskSetOf([one, null as unknown as Record<string, unknown>]),
      taskSetOf(
        Array.from({ length: TASK_SET_MAX + 1 }, (_, i) =>
          taskStep(i + 1, [KNOWN[0]]),
        ),
      ),
    ];
    for (const task_set of cases) {
      expect(readMatch(matchC({ task_set }))!.taskSet).toBeNull();
    }
  });

  test("a set the server refused is no set", () => {
    for (const refused of ["stop", "negation", "unsafe", "other"]) {
      expect(match({ task_set: { ...SET, refused } }).taskSet).toBeNull();
    }
  });

  test("a V result has no task set whatever the answer carries", () => {
    for (const flag of ["stop", "negation", "unsafe"]) {
      const read = readMatch(matchV(flag, { task_set: SET }))!;
      expect(read.taskSet).toBeNull();
      expect(taskSetPrompts(read)).toEqual([]);
    }
    // a flag on a result whose tier does not say V is still V
    const flagged = readMatch(matchC({ flag: "stop", task_set: SET }))!;
    expect(flagged.taskSet).toBeNull();
  });

  test("the display rules refuse a vetoed result on their own, whatever was read", () => {
    const read = match();
    for (const vetoed of [
      { ...read, flag: "stop" as const },
      { ...read, tier: "V" as const },
    ]) {
      expect(vetoed.taskSet).not.toBeNull();
      expect(shownTaskSet(vetoed)).toBeNull();
      expect(taskSetPrompts(vetoed)).toEqual([]);
    }
  });

  test("a step that fits nothing carries no sentence, whatever the answer says", () => {
    const step = taskStep(2, [], { tier: "C", best: { prompt: KNOWN[1] } });
    const set = match({
      task_set: taskSetOf([taskStep(1, [KNOWN[2]]), step]),
    }).taskSet!;
    expect(set.steps[1]!.best).toBeNull();
    expect(stepChoices(set.steps[1]!)).toEqual([]);
  });

  test("reads the steps that were not understood, and only real step numbers", () => {
    const read = (unclear: unknown) =>
      match({ task_set: { ...SET, unclear } }).taskSet!.unclear;
    expect(read([2])).toEqual([2]);
    expect(read([2, 1, 2])).toEqual([1, 2]);
    expect(read([0, 3, 1.5, "1", null, 2])).toEqual([2]);
    expect(read("2")).toEqual([]);
    expect(match().taskSet!.unclear).toEqual([]);
    // an older server sends none
    const { unclear: _drop, ...older } = SET as Record<string, unknown>;
    void _drop;
    expect(match({ task_set: older }).taskSet!.unclear).toEqual([]);
  });

  test("too many steps are flagged and not shown", () => {
    const read = match({
      task_set: taskSetOf([], { too_many: true, spoken_steps: 13 }),
    });
    expect(read.taskSet?.tooMany).toBe(true);
    expect(shownTaskSet(read)).toBeNull();
  });
});

describe("what the card shows and what Use may hand over", () => {
  test("a set is shown from two steps on", () => {
    expect(shownTaskSet(match())).not.toBeNull();
    const single = match({ task_set: taskSetOf([taskStep(1, [KNOWN[2]])]) });
    expect(shownTaskSet(single)).toBeNull();
    expect(taskSetPrompts(single)).toEqual([]);
  });

  test("a grade A step offers its one sentence, grade B up to three without a favourite, grade C none", () => {
    const set = match({
      task_set: taskSetOf([
        taskStep(1, [KNOWN[2]]),
        taskStep(2, [KNOWN[1], KNOWN[0], KNOWN[2]], { tier: "B" }),
        taskStep(3, [], { tier: "C" }),
      ]),
    }).taskSet!;
    expect(stepChoices(set.steps[0]!).map((c) => c.prompt)).toEqual([KNOWN[2]]);
    expect(stepChoices(set.steps[1]!).map((c) => c.prompt)).toEqual([
      KNOWN[1],
      KNOWN[0],
      KNOWN[2],
    ]);
    expect(stepChoices(set.steps[2]!)).toEqual([]);
    // a repeated sentence is offered once
    const twice = taskStep(2, [KNOWN[1], KNOWN[1]], { tier: "B" });
    const read = match({
      task_set: taskSetOf([taskStep(1, [KNOWN[2]]), twice]),
    }).taskSet!;
    expect(stepChoices(read.steps[1]!)).toHaveLength(1);
  });

  test("the sentences of a shown set are all of the allowed list", () => {
    const read = match();
    expect(taskSetPrompts(read)).toEqual([KNOWN[2], KNOWN[1]]);
    for (const prompt of taskSetPrompts(read))
      expect(read.allowed).toContain(prompt);
  });
});

function proposalState(read: Match, at = 0): SpeechState {
  let state = speechReducer(initialSpeech, { type: "begin", seq: 1 });
  state = speechReducer(state, { type: "uploading", seq: 1 });
  state = speechReducer(state, {
    type: "answer",
    seq: 1,
    at,
    forModel: "m",
    truncated: false,
    heard: {
      heard: true,
      reason: null,
      transcript: "x then y",
      language: "English",
      model: "stand-in",
      match: read,
    },
  });
  return speechReducer(state, { type: "arm", id: 1 });
}

describe("Use on a step", () => {
  test("hands over a sentence of a step, after the delay, and only that sentence", () => {
    const state = proposalState(match());
    const proposal = state.proposal as Proposal;
    expect(usablePrompts(proposal)).toEqual([...KNOWN]); // the whole list (tier C) first
    for (const prompt of [KNOWN[1], KNOWN[2]]) {
      expect(canUse(state, prompt, 900)).toBe(true);
      expect(canUse(state, prompt, 100)).toBe(false); // before the 800 ms
      expect(canUse(state, prompt, 60_000)).toBe(false); // after the 60 s
    }
    expect(canUse(state, "run the arm", 900)).toBe(false);
    expect(canUse(state, "step 1 words", 900)).toBe(false); // the heard words are not a sentence
  });

  test("a step sentence is usable even when the whole result offers something else (tier A elsewhere)", () => {
    const read = readMatch(
      matchA(KNOWN[0], {
        task_set: taskSetOf([taskStep(1, [KNOWN[2]]), taskStep(2, [KNOWN[1]])]),
      }),
    )!;
    const state = proposalState(read);
    expect(canUse(state, KNOWN[0], 900)).toBe(true);
    expect(canUse(state, KNOWN[2], 900)).toBe(true);
    expect(canUse(state, KNOWN[1], 900)).toBe(true);
  });

  test("without a shown set only the card's own sentences can be used", () => {
    const read = readMatch(
      matchA(KNOWN[0], { task_set: taskSetOf([taskStep(1, [KNOWN[2]])]) }),
    )!;
    const state = proposalState(read);
    expect(canUse(state, KNOWN[0], 900)).toBe(true);
    expect(canUse(state, KNOWN[2], 900)).toBe(false);
  });

  test("a V result lets nothing through, set or not", () => {
    const state = proposalState(readMatch(matchV("stop", { task_set: SET }))!);
    for (const prompt of KNOWN) expect(canUse(state, prompt, 900)).toBe(false);
  });

  test("property: nothing canUse accepts is outside the allowed list", () => {
    const pool = [
      ...KNOWN,
      "rm -rf /",
      "x",
      KNOWN[0] + " ",
      "",
      "step 1 words",
    ];
    let seed = 7;
    const pick = () => {
      seed = (seed * 1103515245 + 12345) % 2147483648;
      return pool[seed % pool.length]!;
    };
    let checked = 0;
    for (let n = 0; n < 400; n += 1) {
      const steps = Array.from({ length: 1 + (n % 4) }, (_, i) =>
        taskStep(i + 1, [pick(), pick()], { tier: n % 3 === 0 ? "B" : "A" }),
      );
      const flag = n % 7 === 0 ? "stop" : null;
      const read = readMatch({
        ...(flag ? matchV(flag) : matchC()),
        task_set: taskSetOf(steps),
      });
      if (!read) continue;
      const state = proposalState(read);
      for (const prompt of pool) {
        if (canUse(state, prompt, 900)) {
          checked += 1;
          expect(read.allowed).toContain(prompt);
          expect(flag).toBeNull();
        }
      }
    }
    expect(checked).toBeGreaterThan(100);
  });
});

test("readTaskSet reads straight from a record, with the allowed list given", () => {
  const allowed = new Set(KNOWN);
  expect(readTaskSet(SET, allowed)?.steps).toHaveLength(2);
  expect(readTaskSet(SET, new Set([KNOWN[2]]))).toBeNull(); // a step sentence is not allowed
});
