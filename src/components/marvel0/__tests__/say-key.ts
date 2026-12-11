import type { Say } from "../marvel0-logic";

/** The catalogue key of a `Say` that names one; undefined for a raw, age or
 * joined `Say` (so a test that expects a key fails when it gets another kind). */
export function sayKey(say: Say | null | undefined): string | undefined {
  return say && "key" in say ? say.key : undefined;
}
