import { describe, expect, it } from "vitest";
import { guardUnload } from "./unload";

const unload = (target: EventTarget) => {
  const event = new Event("beforeunload", { cancelable: true });
  target.dispatchEvent(event);
  return event.defaultPrevented;
};

describe("guardUnload", () => {
  it("asks only while a text is edited, until removed", () => {
    const target = new EventTarget();
    let edited = false;
    const remove = guardUnload(() => edited, target);
    expect(unload(target)).toBe(false);
    edited = true;
    expect(unload(target)).toBe(true);
    remove();
    expect(unload(target)).toBe(false);
  });
});
