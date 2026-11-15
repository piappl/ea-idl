import { describe, expect, it } from "vitest";
import { isRowPaste, parseRows } from "./paste";

describe("parseRows", () => {
  it("reads one row per line, four cells each", () => {
    expect(parseRows("a\tlong\t0..1\tfirst\nb\tIdentifier\t*\tsecond")).toEqual([
      { name: "a", type: "long", mult: "0..1", notes: "first" },
      { name: "b", type: "Identifier", mult: "*", notes: "second" },
    ]);
  });

  it("leaves missing cells empty", () => {
    expect(parseRows("a\tlong")).toEqual([{ name: "a", type: "long", mult: "", notes: "" }]);
    expect(parseRows("a")).toEqual([{ name: "a", type: "", mult: "", notes: "" }]);
  });

  it("takes Windows line endings", () => {
    expect(parseRows("a\tlong\r\nb\tshort\r\n")).toEqual([
      { name: "a", type: "long", mult: "", notes: "" },
      { name: "b", type: "short", mult: "", notes: "" },
    ]);
  });

  it("drops blank lines", () => {
    expect(parseRows("\na\n\n  \nb\n")).toEqual([
      { name: "a", type: "", mult: "", notes: "" },
      { name: "b", type: "", mult: "", notes: "" },
    ]);
  });

  it("ignores columns after the fourth", () => {
    expect(parseRows("a\tlong\t1\tnotes\textra\tmore")).toEqual([
      { name: "a", type: "long", mult: "1", notes: "notes" },
    ]);
  });
});

describe("isRowPaste", () => {
  it("is a row paste with a tab or a newline, a plain paste otherwise", () => {
    expect(isRowPaste("a\tb")).toBe(true);
    expect(isRowPaste("a\nb")).toBe(true);
    expect(isRowPaste("a\r\nb")).toBe(true);
    expect(isRowPaste("just text")).toBe(false);
  });
});
