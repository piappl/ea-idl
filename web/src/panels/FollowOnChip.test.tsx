import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import openapi from "../api/openapi.json";
import { FollowOnChip } from "./FollowOnChip";

/** The level a new session runs at: the server's default for `SessionInfo.follow_ons`. */
const CURRENT = openapi.components.schemas.SessionInfo.properties.follow_ons.default;

const chip = (level: number) => renderToStaticMarkup(<FollowOnChip level={level} />);

describe("FollowOnChip", () => {
  it("says what an old change file's session does not follow", () => {
    expect(chip(0)).toContain("old change file: follow-ons off");
    expect(chip(1)).toContain("old change file: rename follow-on off");
    expect(chip(2)).toContain("old change file: operation types don&#x27;t follow");
    expect(chip(2)).toContain('class="chip"');
  });
  it("is nothing at the current level", () => {
    expect(CURRENT).toBeGreaterThan(2);
    expect(chip(CURRENT)).toBe("");
  });
});
