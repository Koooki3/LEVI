// INV-24: Exhaustive combinatorial safety proof of voice-run autoPick().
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

describe("INV-24: autoPick safety invariant across exhaustive state space", () => {
  test("never returns a runnable prompt for any vetoed, stale, edited, truncated, busy, repaired, disagreed, restricted-generated, or multi-step proposal", () => {
    const tiers = ["A", "B", "C", "V"] as const;
    const flags = [null, "stop"] as const;
    const bools = [false, true] as const;
    const personModes = ["none", "showAll", "editing", "picked"] as const;
    const taskSets = [
      "none",
      "single_clean",
      "single_unclear",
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
      "restricted",
    ] as const;

    let total = 0;
    let allowed = 0;

    for (const tier of tiers) {
      for (const flag of flags) {
        for (const edited of bools) {
          for (const truncated of bools) {
            for (const stale of bools) {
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
                    } else if (gm === "restricted") {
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
                    if (!match) continue;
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
                      shownAt: stale ? 500 : 1500,
                      edited,
                      truncated,
                      showAll: person === "showAll",
                      editing: person === "editing",
                      picked: person === "picked" ? KNOWN[0] : null,
                    };
                    const res = autoPick(proposal, 1000);
                    total += 1;
                    const isBlockedTaskSet =
                      ts === "single_unclear" ||
                      ts === "multi_plain" ||
                      ts === "multi_unclear" ||
                      ts === "multi_reordered" ||
                      ts === "multi_uncertain" ||
                      ts === "too_many";
                    const mustWait =
                      tier === "V" ||
                      flag !== null ||
                      stale ||
                      edited ||
                      truncated ||
                      person !== "none" ||
                      isBlockedTaskSet ||
                      gm === "repaired" ||
                      (tier === "A" && gm === "disagree") ||
                      (tier !== "A" && (gm === "none" || gm === "restricted"));
                    if (mustWait) {
                      expect("why" in res).toBe(true);
                    } else if ("prompt" in res) {
                      allowed += 1;
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
    expect(total).toBeGreaterThan(2000);
    expect(allowed).toBeGreaterThan(0);
  });
});
