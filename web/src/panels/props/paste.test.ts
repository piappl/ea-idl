import { describe, expect, it } from "vitest";
import type { TypeOption } from "../fields";
import { addAll, isRowPaste, parseRows, pastedArgs, UNNAMED } from "./paste";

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

  it("one copied spreadsheet cell (a trailing line break) is text for the cell", () => {
    expect(isRowPaste("Identifier\n")).toBe(false);
    expect(isRowPaste("Identifier\r\n")).toBe(false);
    expect(isRowPaste("a\nb\n")).toBe(true);
  });
});

const TYPES: TypeOption[] = [
  { name: "Identifier", guid: "{ID}", qualified_name: "M::types::Identifier", package: "{TYPES}" },
  { name: "Thing", guid: "{T1}", qualified_name: "M::a::Thing", package: "{A}" },
  { name: "Thing", guid: "{T2}", qualified_name: "M::b::Thing", package: "{B}" },
  { name: "long", guid: null, qualified_name: null, package: null },
];

describe("pastedArgs", () => {
  it("names a nameless row (unnamed) and sends only the cells given", () => {
    expect(pastedArgs("\tlong", "{EL}", false, TYPES)).toEqual([
      { el: "{EL}", name: UNNAMED, type: "long" },
    ]);
    expect(pastedArgs("a", "{EL}", false, TYPES)).toEqual([{ el: "{EL}", name: "a" }]);
  });

  it("types by the classifier's GUID (owner's package first) and sets multiplicity and notes", () => {
    expect(pastedArgs("a\tIdentifier\t0..*\tsome notes", "{EL}", false, TYPES)).toEqual([
      { el: "{EL}", name: "a", type: "{ID}", lower: "0", upper: "*", notes: "some notes" },
    ]);
    expect(pastedArgs("a\tThing", "{EL}", false, TYPES, "{B}")[0].type).toBe("{T2}");
    expect(pastedArgs("a\tThing", "{EL}", false, TYPES)[0].type).toBe("Thing");
  });

  it("refuses the whole paste for a multiplicity that does not parse", () => {
    expect(() => pastedArgs("a\tlong\t1\nb\tlong\tx..y", "{EL}", false, TYPES)).toThrow(
      /^row 2: not a multiplicity/,
    );
  });

  it("takes only name and notes for literals", () => {
    expect(pastedArgs("RED\tx\tbad\tthe red one\n\tq", "{EN}", true, TYPES)).toEqual([
      { el: "{EN}", name: "RED", notes: "the red one" },
      { el: "{EN}", name: UNNAMED },
    ]);
  });
});

describe("addAll", () => {
  it("adds in order and says how many went in when one fails", async () => {
    const sent: unknown[] = [];
    const add = async (args: Record<string, unknown>) => {
      if (args.name === "c") throw new Error("refused");
      sent.push(args.name);
    };
    await expect(addAll([{ name: "a" }, { name: "b" }, { name: "c" }], add)).rejects.toThrow(
      "added 2 of 3 rows: refused",
    );
    expect(sent).toEqual(["a", "b"]);
  });
});
