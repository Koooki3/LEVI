import { describe, expect, test } from "bun:test";
import { readFileSync, readdirSync } from "fs";
import { join } from "path";
import en from "@/i18n/en.json";
import zh from "@/i18n/zh.json";
import { render, setupDom } from "@/components/ds/__tests__/dom";
import { errorOf } from "../deploy-api";
import { ConfirmRefusal } from "../confirm-refusal";

setupDom();

// Owner decision 2026-11-11: every start and stop of the marvel0 pages is one
// press. No window, no tick box, no typed phrase. The behaviour of each button
// is pinned in its own component test; this file pins what the whole folder
// may no longer contain.
const dir = join(import.meta.dir, "..");
const source = (file: string) => readFileSync(join(dir, file), "utf8");
const code = readdirSync(dir).filter((file) => /\.tsx?$/.test(file));

describe("a refused phrase is the page's own error", () => {
  test("it is said as an internal error with the phrase the server holds, and never as something to type", async () => {
    await render(
      <ConfirmRefusal
        failure={errorOf(400, {
          detail: {
            code: "confirm_required",
            message: "Type the confirmation phrase exactly: stop it",
            phrase: "stop it",
          },
        })}
      >
        Type the confirmation phrase exactly: stop it
      </ConfirmRefusal>,
    );
    const shown = document.querySelector(
      "[data-testid=marvel0-confirm-refused]",
    )!;
    expect(shown.getAttribute("data-internal")).toBe("true");
    expect(shown.textContent).toContain(en["marvel0.ctl.confirm.internal"]);
    expect(shown.textContent).toContain("The server expects: stop it");
    expect(shown.textContent).not.toContain("Type the confirmation phrase");
  });

  test("without a phrase from the server there is still no prompt", async () => {
    await render(
      <ConfirmRefusal
        failure={errorOf(400, {
          detail: { code: "confirm_required", message: "Type it" },
        })}
      >
        Type it
      </ConfirmRefusal>,
    );
    const text = document.querySelector(
      "[data-testid=marvel0-confirm-refused]",
    )!.textContent!;
    expect(text).toBe(en["marvel0.ctl.confirm.internal"]);
  });

  test("another code shows the page's own words", async () => {
    await render(
      <ConfirmRefusal failure={errorOf(409, { detail: { code: "busy" } })}>
        Busy now
      </ConfirmRefusal>,
    );
    const shown = document.querySelector(
      "[data-testid=marvel0-confirm-refused]",
    )!;
    expect(shown.textContent).toBe("Busy now");
    expect(shown.getAttribute("data-internal")).toBeNull();
  });
});

describe("no start or stop opens a window, ticks boxes or asks for typing", () => {
  test("no source of the marvel0 folder uses a confirm window, a dialog or a tick box", () => {
    const users = code.filter((file) =>
      /ConfirmWindow|StackDialog|<Dialog\b|<Checkbox\b|type="checkbox"/.test(
        source(file),
      ),
    );
    expect(users).toEqual([]);
    expect(code).not.toContain("confirm-window.tsx");
    expect(code).not.toContain("stack-dialog.tsx");
  });

  test("the start and stop buttons have no text field at all; the run card's only field is the explicit next-episode instruction", () => {
    for (const file of [
      "run-start.tsx",
      "stack-panel.tsx",
      "stack-sequence.tsx",
      "stack-controls.tsx",
      "stack-press.tsx",
      "autonomy-keys.tsx",
    ])
      expect([
        file,
        /<Input\b|<textarea|type="text"/.test(source(file)),
      ]).toEqual([file, false]);
    const card = source("run-panel.tsx");
    expect(card.match(/<Input\b/g)).toHaveLength(1);
    expect(card).toContain('data-testid="marvel0-episode-change-prompt"');
  });

  test("the policy server card has overlap and scale as settings and no typed phrase", () => {
    const policy = source("deploy-panel.tsx");
    expect(policy.match(/<Input\b/g)).toHaveLength(2);
    expect(policy).toContain("vlashOverlapSteps");
    expect(policy).toContain("scale: event.target.value");
    expect(policy).not.toContain("setOverride");
  });

  test("the pause of the whole stack's start is a switch (a choice), not a confirmation", () => {
    expect(source("stack-sequence.tsx").match(/<Switch\b/g)).toHaveLength(1);
  });

  test("the catalogue has no sentence that asks for a phrase to be typed, and no key of the removed windows is left", () => {
    for (const catalog of [en, zh] as Array<Record<string, string>>) {
      const asks = Object.entries(catalog).filter(
        ([key, value]) =>
          /^marvel0\.(ctl|run|deploy|stack|err|cmd|scope|chain|act|step)\./.test(
            key,
          ) &&
          /\btyped?\b[^.]*\bphrase\b|must be typed|Type exactly|\btype it\b|输入[^。]*短语/i.test(
            value,
          ),
      );
      expect(asks.map(([key]) => key)).toEqual([]);
    }
    const E = en as Record<string, string>;
    for (const key of [
      "marvel0.ctl.confirm.ticks_left",
      "marvel0.ctl.btn.cancel",
      "marvel0.ctl.dialog.override",
      "marvel0.deploy.dialog.override",
      "marvel0.run.ack.estop",
    ])
      expect([key, key in E]).toEqual([key, false]);
  });
});
