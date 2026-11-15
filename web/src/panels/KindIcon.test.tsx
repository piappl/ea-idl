import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ICONS } from "./icons";
import { KindIcon } from "./KindIcon";
import { LegendList, MARKERS } from "./Legend";

describe("icon table", () => {
  const expected: Record<string, [string, string, string]> = {
    package: ["▤", "#e9d9a6", "#6a5310"],
    diagram: ["◇", "#d6e4ff", "#2a4e9c"],
    struct: ["S", "#ffe9a8", "#7a5600"],
    enum: ["E", "#c9ecd0", "#1d6b33"],
    typedef: ["T", "#d8def7", "#33428a"],
    union: ["U", "#f6d3e5", "#8c2a5d"],
    map: ["M", "#cdeef1", "#1f6a72"],
    class: ["C", "#e6e6e6", "#555"],
    note: ["N", "#fff3a6", "#6d6200"],
    interface: ["I", "#e6e6e6", "#555"],
    enumeration: ["E", "#e6e6e6", "#555"],
    part: ["P", "#e6e6e6", "#555"],
    activity: ["A", "#e6e6e6", "#555"],
    other: ["·", "#e6e6e6", "#555"],
  };

  it("has exactly the prototype glyphs and colours", () => {
    expect(Object.keys(ICONS).sort()).toEqual(Object.keys(expected).sort());
    for (const [name, [glyph, bg, fg]] of Object.entries(expected)) {
      const s = ICONS[name as keyof typeof ICONS];
      expect([name, s.glyph, s.bg, s.fg]).toEqual([name, glyph, bg, fg]);
      expect(s.dbg).toMatch(/^#[0-9a-f]{6}$/);
      expect(s.dfg).toMatch(/^#[0-9a-f]{6}$/);
    }
  });

  it("renders the glyph with the colours as custom properties", () => {
    const html = renderToStaticMarkup(<KindIcon icon="struct" />);
    expect(html).toContain(">S<");
    expect(html).toContain("--ib:#ffe9a8");
    expect(html).toContain("--if:#7a5600");
    expect(html).toContain('class="ico struct"');
  });
});

describe("legend", () => {
  it("lists every marker with its meaning", () => {
    const html = renderToStaticMarkup(<LegendList />);
    for (const sample of ["●", "○", "¶", "+N", "×N"]) expect(html).toContain(sample);
    for (const phrase of [
      "linked",
      "no association",
      "primitive",
      "red type",
      "has notes",
      "on the open diagram",
      "green label",
      "amber label",
      "dashed green box",
      "drawn by the server; editing on canvas comes later",
    ]) {
      expect(html).toContain(phrase);
    }
    expect(MARKERS.length).toBeGreaterThanOrEqual(12);
  });
});
