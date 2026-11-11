"use client";
// The refusal of a one-press write of the marvel0 page, shown beside the
// button that sent it. A `confirm_required` is the page's own mistake (the
// phrase it sent is not the one the server holds), so it is said as an
// internal error with the phrase the server expected, never as something to
// type: nothing on these pages is typed.
import type { ReactNode } from "react";
import { useLocale } from "@/components/levi-locale";
import type { ApiFailure } from "./deploy-api";

/** The refusal of a write, beside its button. */
export function ConfirmRefusal({
  failure,
  testId = "marvel0-confirm-refused",
  children,
}: {
  failure: ApiFailure;
  testId?: string;
  /** The refusal in the page's words, for every other code. */
  children: ReactNode;
}) {
  const { t } = useLocale();
  const internal = failure.code === "confirm_required";
  const expected =
    typeof failure.extra?.phrase === "string" ? failure.extra.phrase : null;
  return (
    <p
      className="rg-bad"
      role="alert"
      data-testid={testId}
      data-code={failure.code}
      data-internal={internal || undefined}
    >
      {internal ? (
        <>
          {t("marvel0.ctl.confirm.internal")}
          {expected
            ? ` ${t("marvel0.ctl.confirm.internal_expected").replace("{phrase}", expected)}`
            : ""}
        </>
      ) : (
        children
      )}
    </p>
  );
}
