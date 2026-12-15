// INV-24: Exhaustive combinatorial two-sided (iff) safety proof of voice-run autoPick().
import { describe, expect, test } from "bun:test";
import { autoPick } from "../voice-run";
import { readMatch, type Proposal } from "../speech-logic";
import {
  KNOWN,
  generated,
  matchA,
  matchB,
  matchC,
  matchV,
  taskSetOf,
  taskStep,
} from "./speech-fixtures";

describe("INV-24: autoPick exact iff safety invariant across exhaustive state space", () => {
  test("auto-runs if and only if proposal is fresh, unedited, uncut, unvetoed, single clear step, no person intervention, and unambiguous", () => {
    const tiers = ["A", "B", "C", "V"] as const;
    const flags = [null, "stop"] as const;
    const bools = [false, true] as const;
    const shownTimes = [500, 1000, 1500] as const;
    const personModes = ["none", "showAll", "editing", "picked"] as const;
    const taskSets = [
      "none",
      "single_clean",
      "single_unclear",
      "single_spoken2",
      "multi_plain",
      "multi_unclear",
      "multi_reordered",
      "multi_uncertain",
      "too_many",
    ] as const;
    const genModes = [
      "none",
      "clean",
      "repaired",
      "disagree",
      "restricted_same",
      "restricted_diff",
    ] as const;

    let total = 0;
    let skipped = 0;
    let allowed = 0;

    for (const tier of tiers) {
      for (const flag of flags) {
        for (const edited of bools) {
          for (const truncated of bools) {
            for (const shownAt of shownTimes) {
              for (const person of personModes) {
                for (const ts of taskSets) {
                  for (const gm of genModes) {
                    const extra: Record<string, unknown> = {};
                    if (flag) extra.flag = flag;
                    if (ts === "single_clean") {
                      extra.task_set = taskSetOf([taskStep(1, [KNOWN[0]])]);
                    } else if (ts === "single_unclear") {
                      extra.task_set = taskSetOf([taskStep(1, [KNOWN[0]])], {
                        unclear: [1],
                      });
                    } else if (ts === "single_spoken2") {
                      extra.task_set = taskSetOf([taskStep(1, [KNOWN[0]])], {
                        spoken_steps: 2,
                      });
                    } else if (ts === "multi_plain") {
                      extra.task_set = taskSetOf([
                        taskStep(1, [KNOWN[0]]),
                        taskStep(2, [KNOWN[1]]),
                      ]);
                    } else if (ts === "multi_unclear") {
                      extra.task_set = taskSetOf(
                        [taskStep(1, [KNOWN[0]]), taskStep(2, [KNOWN[1]])],
                        { unclear: [2] },
                      );
                    } else if (ts === "multi_reordered") {
                      extra.task_set = taskSetOf(
                        [taskStep(1, [KNOWN[0]]), taskStep(2, [KNOWN[1]])],
                        { reordered: true },
                      );
                    } else if (ts === "multi_uncertain") {
                      extra.task_set = taskSetOf(
                        [taskStep(1, [KNOWN[0]]), taskStep(2, [KNOWN[1]])],
                        { order_uncertain: true },
                      );
                    } else if (ts === "too_many") {
                      extra.task_set = taskSetOf([], {
                        too_many: true,
                        spoken_steps: 13,
                      });
                    }
                    if (gm === "clean") {
                      extra.generated = generated({
                        prompt: KNOWN[0],
                        dataset_original: KNOWN[0],
                      });
                    } else if (gm === "repaired") {
                      extra.generated = generated({
                        prompt: KNOWN[0],
                        repairs: [{ heard: "blu", as: "blue" }],
                      });
                    } else if (gm === "disagree") {
                      extra.generated = generated({
                        prompt: KNOWN[1],
                        dataset_original: KNOWN[1],
                      });
                    } else if (gm === "restricted_same") {
                      extra.family = "restricted";
                      extra.generated = generated({
                        prompt: KNOWN[0],
                        dataset_original: KNOWN[0],
                      });
                    } else if (gm === "restricted_diff") {
                      extra.family = "restricted";
                      extra.generated = generated({ prompt: KNOWN[1] });
                    }
                    const raw =
                      tier === "A"
                        ? matchA(KNOWN[0], extra)
                        : tier === "B"
                          ? matchB(extra)
                          : tier === "C"
                            ? matchC(extra)
                            : matchV("stop", extra);
                    const match = readMatch(raw);
                    if (!match) {
                      skipped += 1;
                      continue;
                    }
                    const proposal: Proposal = {
                      id: 1,
                      transcript: "heard",
                      language: "Chinese",
                      model: "qwen3-asr",
                      forModel: "pi05_fr3_all_step49999",
                      armed: true,
                      checking: false,
                      draft: "heard",
                      match,
                      shownAt,
                      edited,
                      truncated,
                      showAll: person === "showAll",
                      editing: person === "editing",
                      picked: person === "picked" ? KNOWN[0] : null,
                    };
                    const res = autoPick(proposal, 1000);
                    total += 1;
                    const blockedTaskSet =
                      ts !== "none" && ts !== "single_clean";
                    const genUsable = gm === "clean" || gm === "disagree";
                    const mustWait =
                      tier === "V" ||
                      flag !== null ||
                      shownAt < 1000 ||
                      edited ||
                      truncated ||
                      blockedTaskSet ||
                      person !== "none" ||
                      gm === "repaired" ||
                      (tier === "A" && gm === "disagree") ||
                      (tier !== "A" && !genUsable);
                    const canAutoRun = !mustWait;
                    expect("prompt" in res).toBe(canAutoRun);
                    expect("why" in res).toBe(mustWait);
                    if (canAutoRun) allowed += 1;
                  }
                }
              }
            }
          }
        }
      }
    }
    expect(skipped).toBe(0);
    expect(total).toBe(4 * 2 * 2 * 2 * 3 * 4 * 9 * 6);
    expect(allowed).toBeGreaterThan(0);
  });
});
