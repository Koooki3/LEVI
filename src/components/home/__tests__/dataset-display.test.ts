import { describe, expect, test } from "bun:test";
import { parseDatasetDisplay } from "../home-data";

describe("parseDatasetDisplay", () => {
  test("splits live robotics run folder slugs into scope, readable title, and location suffix", () => {
    expect(
      parseDatasetDisplay(
        "live.pi05_fr3_all_state__pick_the_eggplant_in_the_blue_plate__at__models",
      ),
    ).toEqual({
      scope: "pi05_fr3_all_state",
      title: "pick the eggplant in the blue plate",
      suffix: "models",
    });
  });

  test("preserves simple dataset names cleanly without synthetic scope", () => {
    expect(parseDatasetDisplay("sample_recap")).toEqual({
      scope: null,
      title: "sample_recap",
      suffix: null,
    });
  });
});
