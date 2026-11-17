import { describe, expect, it } from "vitest";
import { nextChoice, readChoice, resolveTheme, writeChoice } from "./theme";

const storage = (init: Record<string, string> = {}) => {
  const data = { ...init };
  return {
    data,
    getItem: (k: string) => data[k] ?? null,
    setItem: (k: string, v: string) => {
      data[k] = v;
    },
    removeItem: (k: string) => {
      delete data[k];
    },
  };
};

describe("theme", () => {
  it("auto follows the system, light and dark override it", () => {
    expect(resolveTheme("auto", true)).toBe("dark");
    expect(resolveTheme("auto", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });
  it("the choice is remembered; auto is the default and is not stored", () => {
    const s = storage();
    expect(readChoice(s)).toBe("auto");
    writeChoice(s, "dark");
    expect(readChoice(s)).toBe("dark");
    writeChoice(s, "auto");
    expect(s.data).toEqual({});
    expect(readChoice(storage({ "eaedit.theme": "purple" }))).toBe("auto");
  });
  it("blocked storage falls back to auto and does not throw", () => {
    const blocked = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
      removeItem: () => {
        throw new Error("blocked");
      },
    };
    expect(readChoice(blocked)).toBe("auto");
    expect(() => writeChoice(blocked, "dark")).not.toThrow();
    expect(readChoice(null)).toBe("auto");
  });
  it("the switch cycles auto, light, dark", () => {
    expect([nextChoice("auto"), nextChoice("light"), nextChoice("dark")]).toEqual([
      "light",
      "dark",
      "auto",
    ]);
  });
});
