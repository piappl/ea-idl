import { expect, test } from "vitest";
import { DEFAULT_VIEW, toggleSeparate } from "./viewSettings";

test("toggleSeparate adds and removes one pair, keeping the rest", () => {
  const on = toggleSeparate(DEFAULT_VIEW, "Association|a|b");
  expect(on).toEqual({ separate: ["Association|a|b"], notes_on_shapes: false });
  const two = toggleSeparate({ ...on, notes_on_shapes: true }, "Usage|a|c");
  expect(two).toEqual({ separate: ["Association|a|b", "Usage|a|c"], notes_on_shapes: true });
  expect(toggleSeparate(two, "Association|a|b")).toEqual({
    separate: ["Usage|a|c"],
    notes_on_shapes: true,
  });
});
