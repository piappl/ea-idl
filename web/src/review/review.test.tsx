import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BeforeAfterLayout, bounds, markClasses } from "./BeforeAfter";
import { IdlDiffView } from "./IdlDiff";
import {
  ChangeList,
  EffectList,
  effectSummary,
  glyph,
  type Review,
  revertChange,
  revertOrder,
} from "./ReviewPanel";

type Group = Review["groups"][number];
type Change = Group["changes"][number];

const KINDS: Record<string, Change["kind"]> = { create_element: "add", delete_element: "delete" };

const change = (serial: number, summary: string, op = "update_element", extra = {}): Change => ({
  index: serial - 1,
  serial,
  actor: "ui",
  at: "2026-11-16T10:00:00Z",
  summary,
  op,
  kind: KINDS[op] ?? "change",
  diagrams: [],
  effects: [],
  ...extra,
});

const group = (guid: string, name: string, changes: Change[], extra = {}): Group => ({
  guid,
  kind: "element",
  name,
  icon: "struct",
  change: "modified",
  changes,
  layout: false,
  ...extra,
});

const review = (groups: Group[]): Review => ({
  groups,
  issues: [],
  warnings: [],
  outside_focus: [],
  pending: groups.reduce((n, g) => n + g.changes.length, 0),
  session_id: "s1",
});

const list = (props: Partial<Parameters<typeof ChangeList>[0]> = {}) =>
  renderToStaticMarkup(
    <ChangeList
      review={review([
        group("{S}", "Shop", [change(1, "rename Store → Shop"), change(3, "Shop notes")]),
        group("{N}", "Extra", [change(2, "create struct Extra", "create_element")], {
          change: "new",
        }),
        group("{D}", "Gone", [change(4, "delete Gone", "delete_element")], {
          change: "deleted",
          icon: "enum",
        }),
      ])}
      author={true}
      selected={null}
      errors={{}}
      onSelect={() => {}}
      onRevert={() => {}}
      {...props}
    />,
  );

describe("ChangeList", () => {
  it("shows one group per item with its icon, name and change chip, changes in order", () => {
    const out = list();
    const groups = [...out.matchAll(/<div class="rv-grp"[^>]*>(.*?)<\/div>/g)].map((m) =>
      m[1].replace(/<[^>]+>/g, "|"),
    );
    expect(groups).toHaveLength(3);
    expect(groups[0]).toContain("Shop");
    expect(groups[0]).toContain("modified");
    expect(groups[1]).toContain("new");
    expect(groups[2]).toContain("deleted");
    expect(out).toContain('class="ico struct"');
    expect(out).toContain('class="ico enum"');
    expect(out.indexOf("rename Store → Shop")).toBeLessThan(out.indexOf("Shop notes"));
    expect(out).toContain("ui");
  });
  it("gives each change a glyph by the kind the server gives it", () => {
    const out = list();
    expect(out).toMatch(/<span class="k add">\+<\/span>/);
    expect(out).toMatch(/<span class="k del">−<\/span>/);
    expect(out).toMatch(/<span class="k chg">~<\/span>/);
  });
  it("offers Revert only to the author, and shows a refusal under its change", () => {
    expect(list().match(/>Revert</g)).toHaveLength(4);
    expect(list({ author: false })).not.toContain(">Revert<");
    // no session to name the change by: nothing to revert
    expect(
      list({ review: { ...review([group("{S}", "S", [change(1, "x")])]), session_id: null } }),
    ).not.toContain(">Revert<");
    const out = list({ errors: { 3: "change 4 depends on it" } });
    expect(out).toContain('role="alert"');
    expect(out).toContain("change 4 depends on it");
  });
  it("marks the selected change", () => {
    expect(list({ selected: 3 })).toMatch(/class="rv-op selected"[^>]*data-serial="3"/);
  });
  it("has the prototype's empty state", () => {
    const out = renderToStaticMarkup(
      <ChangeList
        review={review([])}
        author={true}
        selected={null}
        errors={{}}
        onSelect={() => {}}
        onRevert={() => {}}
      />,
    );
    expect(out).toContain("No pending changes");
    expect(out).toContain(
      "Edits from the diagram, the properties panel, the text views and agents (MCP) all land in the same session and show up here before commit.",
    );
  });
});

describe("glyph", () => {
  it("maps the server's kind to the prototype's glyphs; a layout change shows on or off the diagram", () => {
    expect(glyph("add")).toEqual({ g: "+", cls: "add" });
    expect(glyph("delete")).toEqual({ g: "−", cls: "del" });
    expect(glyph("change")).toEqual({ g: "~", cls: "chg" });
    expect(glyph("model")).toEqual({ g: "~", cls: "chg" });
    expect(glyph("add", true)).toEqual({ g: "⊕", cls: "add" });
    expect(glyph("delete", true)).toEqual({ g: "⊖", cls: "del" });
    expect(glyph("change", true)).toEqual({ g: "↔", cls: "chg" });
  });
  it("infers nothing from the op's name", () => {
    const out = renderToStaticMarkup(
      <ChangeList
        review={review([
          group("{S}", "Shop", [change(1, "x", "delete_element", { kind: "change" })]),
          group("{D}", "D", [change(2, "y", "set_bounds", { kind: "add" })], { layout: true }),
        ])}
        author={false}
        selected={2}
        errors={{}}
        onSelect={() => {}}
        onRevert={() => {}}
      />,
    );
    expect(out).toMatch(/<span class="k chg">~<\/span>/);
    expect(out).toMatch(/<span class="k add">⊕<\/span>/);
    expect(out).not.toContain("−");
  });
});

describe("BeforeAfterLayout", () => {
  const html = (mode: "side" | "overlay", opacity = 40) =>
    renderToStaticMarkup(
      <BeforeAfterLayout mode={mode} opacity={opacity} before={<i>B</i>} after={<i>A</i>} />,
    );
  it("overlays the after side on the before side at the slider's opacity", () => {
    const out = html("overlay", 40);
    expect(out).toContain('class="rv-ba overlay"');
    expect(out).toMatch(/class="rv-layer rv-after" style="opacity:0.4"/);
    expect(out.indexOf("rv-before")).toBeLessThan(out.indexOf("rv-after"));
  });
  it("puts them side by side, both fully shown", () => {
    const out = html("side");
    expect(out).toContain('class="rv-ba side"');
    expect(out).not.toContain("opacity");
    expect(out).toContain("Before");
    expect(out).toContain("After");
  });
});

describe("markClasses", () => {
  const marks = { added: ["{A}"], changed: ["{C}"], removed: ["{R}"] };
  it("shows what was removed before, what was added after, what changed on both", () => {
    expect(markClasses(marks, "before")).toEqual({ "{C}": "rv-changed", "{R}": "rv-removed" });
    expect(markClasses(marks, "after")).toEqual({ "{A}": "rv-added", "{C}": "rv-changed" });
  });
});

describe("bounds", () => {
  const obj = (element: string, rect: number[]) => ({ element, rect, drawn_height: 0 });
  const view = (objects: ReturnType<typeof obj>[]) => ({ objects }) as never;
  it("fits both sides around the marked shapes, with room around them", () => {
    const before = view([obj("{A}", [0, 0, 10, 10]), obj("{M}", [500, 500, 600, 560])]);
    const after = view([obj("{A}", [0, 0, 10, 10]), obj("{M}", [700, 500, 800, 560])]);
    expect(bounds([before, after], new Set(["{M}"]))).toEqual([380, 380, 920, 680]);
  });
  it("fits every shape when nothing on the diagram is marked", () => {
    const v = view([obj("{A}", [0, 0, 10, 10]), obj("{B}", [50, 60, 70, 80])]);
    expect(bounds([v, null], new Set())).toEqual([0, 0, 70, 80]);
  });
});

describe("IdlDiffView", () => {
  it("colours added and removed lines, names the config, shows an eaidl error", () => {
    const out = renderToStaticMarkup(
      <IdlDiffView
        diffs={[
          {
            config: "config.yaml",
            unified:
              "--- before\n+++ after\n@@ -1,2 +1,3 @@\n struct Store {\n+    long extra;\n-    long gone;",
            error: null,
          },
          { config: "bad.yaml", unified: "", error: "ValueError: boom" },
        ]}
      />,
    );
    expect(out).toContain("config.yaml");
    expect(out).toMatch(/<div class="add">\+ {4}long extra;<\/div>/);
    expect(out).toMatch(/<div class="del">- {4}long gone;<\/div>/);
    expect(out).toMatch(/<div class="hunk">@@/);
    expect(out).toContain("ValueError: boom");
  });
  it("says so when nothing changed in the IDL", () => {
    const out = renderToStaticMarkup(
      <IdlDiffView diffs={[{ config: "config.yaml", unified: "", error: null }]} />,
    );
    expect(out).toContain("no IDL change");
  });
});

describe("revertChange", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("posts the change's serial and the review's session id to its revert route", async () => {
    const calls: { url: string; method?: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method, body: JSON.parse(init?.body as string) });
      return new Response(JSON.stringify({ open: true }), { status: 200 });
    });
    await revertChange("m", change(7, "x", "update_element", { index: 3 }), "s1");
    expect(calls).toEqual([
      { url: "/api/models/m/ops/3/revert", method: "POST", body: { serial: 7, session_id: "s1" } },
    ]);
  });
});

describe("layout groups and group revert", () => {
  const layout = group(
    "{DIA}",
    "identifier",
    [change(5, "move Identifier", "set_bounds"), change(6, "move Name", "set_bounds")],
    { layout: true, kind: "diagram", icon: "diagram" },
  );
  const out = (props = {}) =>
    list({
      review: review([
        group("{S}", "Shop", [change(1, "rename Store → Shop"), change(3, "notes")]),
        layout,
      ]),
      ...props,
    });
  it("a diagram's layout changes are one folded row: its name, how many, no change rows until opened", () => {
    const html = out();
    expect(html.replace(/<[^>]+>/g, "|")).toMatch(/Layout of \|*identifier/);
    expect(html).toContain("2 changes");
    expect(html).not.toContain("move Identifier");
    expect(html).toContain("rename Store → Shop");
  });
  it("a group of several changes offers Revert group to the author", () => {
    expect(out().match(/>Revert group</g)).toHaveLength(2);
    expect(out({ author: false })).not.toContain("Revert group");
    // a group of one change has its own Revert only
    const single = list()
      .split('class="rv-group')
      .find((g) => g.includes('data-guid="{N}"'));
    expect(single).toBeDefined();
    expect(single).not.toContain("Revert group");
  });
  it("a group reverts newest first, so each earlier change keeps its index", () => {
    expect(
      revertOrder([change(1, "a"), change(3, "b"), change(2, "c")]).map((c) => c.index),
    ).toEqual([2, 1, 0]);
  });
});

describe("what a change wrote", () => {
  type Effect = Change["effects"][number];
  const effect = (what: string, action: Effect["action"], name: string, extra = {}): Effect => ({
    what,
    action,
    item: `{${name}}`,
    name,
    own: false,
    fields: [],
    ...extra,
  });
  const created = [
    effect("element", "add", "NewStruct1", { own: true }),
    effect("stereotypes", "add", "NewStruct1", { own: true }),
    effect("tag", "add", "URI", {
      own: true,
      fields: [{ field: "value", before: null, after: null }],
    }),
    effect("tag", "add", "isEncapsulated", { own: true }),
    effect("placement", "add", "NewStruct1", { own: true }),
  ];
  it("sums up a change's rows besides its item's own row", () => {
    expect(effectSummary(created)).toBe("+2 tags · +1 placement · +stereotypes");
    expect(effectSummary([effect("element", "change", "Store", { own: true })])).toBe("");
    expect(
      effectSummary([
        effect("element", "change", "Store", { own: true }),
        effect("attribute", "change", "store", { own: false }),
      ]),
    ).toBe("~1 attribute elsewhere");
  });
  it("lists each row: what, its name, and the fields with before → after", () => {
    const html = renderToStaticMarkup(
      <EffectList
        effects={[
          effect("element", "change", "Shop", {
            own: true,
            fields: [{ field: "name", before: "Store", after: "Shop" }],
          }),
          effect("tag", "add", "minimum", {
            fields: [{ field: "value", before: null, after: "-40" }],
          }),
        ]}
      />,
    );
    const text = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
    expect(text).toContain("element Shop");
    expect(text).toContain("name: Store → Shop");
    expect(text).toContain("tag minimum");
    expect(text).toContain("= -40");
    expect(text).toContain("also");
  });
});
