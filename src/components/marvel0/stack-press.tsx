"use client";
// The line beside a start or stop button of the arm stack: what the press does
// to the machine, in the words the confirm window used to carry. There is no
// window any more (owner decision 2026-11-11): one press sends the action with
// the statements (attest, all true) and the fixed confirmation phrase of the
// spec, and this line names the button and says what the press states. What it
// says comes from stack-dialog-logic.ts.
import { useLocale } from "@/components/levi-locale";
import { RefusedBlock, WordedText } from "./action-parts";
import { ConfirmRefusal } from "./confirm-refusal";
import { sayText } from "./marvel0-say";
import type { Refused } from "./use-stack-actions";
import {
  dialogSpec,
  type DialogKind,
  type DialogSpec,
} from "./stack-dialog-logic";
import type { ActView } from "./stack-act-logic";

export function PressNote({
  want,
  act,
  label,
  testId,
  spec: given,
}: {
  want: DialogKind;
  act: ActView | null;
  /** The button's own label: the line names the button it belongs to. */
  label: string;
  testId: string;
  spec?: DialogSpec;
}) {
  const { t } = useLocale();
  const spec = given ?? dialogSpec(want, act);
  const checks = spec.attest.map((item) => sayText(item.label, t));
  return (
    <div className="rg-presswarn" data-testid={testId}>
      <p className="rg-muted">
        {t("marvel0.ctl.press.sends").replace("{button}", label)}
        {spec.intro ? ` ${sayText(spec.intro, t)}` : ""}
      </p>
      {spec.estop && <p className="rg-warn">{t("marvel0.ctl.estop")}</p>}
      {spec.hazards.map((hazard, index) => (
        <p key={index} className="rg-warn">
          {sayText(hazard, t)}
        </p>
      ))}
      {checks.length > 0 && (
        <p className="rg-warn" data-testid={`${testId}-states`}>
          {t("marvel0.ctl.press.states")
            .replace("{button}", label)
            .replace("{checks}", checks.join("; "))}
        </p>
      )}
    </div>
  );
}

/** The refusal of a press, beside its button: the boxed "Refused:" block in the
 * backend's words, except a refused confirmation phrase, which is the page's
 * own mistake and is said as an internal error (never as something to type). */
export function PressRefusal({
  refused,
  testId,
}: {
  refused: Refused;
  testId: string;
}) {
  if (refused.failure.code === "confirm_required")
    return (
      <ConfirmRefusal failure={refused.failure} testId={testId}>
        <WordedText worded={refused.worded} />
      </ConfirmRefusal>
    );
  return (
    <RefusedBlock testId={testId} code={refused.failure.code}>
      <WordedText worded={refused.worded} />
    </RefusedBlock>
  );
}
