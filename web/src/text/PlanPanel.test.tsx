import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PlanPanel, type PlanPanelProps } from "./PlanPanel";
import type { PlanItem } from "./planner";

const item = (
  kind: PlanItem["kind"],
  summary: string,
  flip: string | null = null,
  flip_label: string | null = null,
): PlanItem => ({ kind, target: "{T}", summary, ops: [], line: 3, flip, flip_label });

const props = (extra: Partial<PlanPanelProps> = {}): PlanPanelProps => ({
  shown: { items: [], conflicts: [], errors: [], warnings: [], stale: false },
  onFlip: () => {},
  onApply: () => {},
  onReload: () => {},
  onCompare: () => {},
  busy: false,
  ready: true,
  summary: null,
  applyWarnings: [],
  notice: null,
  failure: null,
  kindWords: ["Struct", "Union"],
  ...extra,
});

const html = (p: PlanPanelProps) => renderToStaticMarkup(<PlanPanel {...p} />);

describe("PlanPanel", () => {
  it("lists items coloured by kind, with a flip on a rename", () => {
    const out = html(
      props({
        shown: {
          items: [
            item("create", "+ Store.extra: long"),
            item("rename", "~ Store.one → Store.uno", "{A}", "as delete + add"),
            item("delete", "− Store.gone"),
          ],
          conflicts: [],
          errors: [],
          warnings: [],
          stale: false,
        },
      }),
    );
    expect(out).toContain('<div class="pi add">+ Store.extra: long</div>');
    expect(out).toMatch(
      /class="pi chg">~ Store.one → Store.uno<button[^>]*>as delete \+ add<\/button>/,
    );
    expect(out).toContain('<div class="pi del">− Store.gone</div>');
    expect(out).toContain("Changes from text");
    expect(out).not.toMatch(/<button[^>]*disabled=""[^>]*>Apply/);
  });

  it("shows errors and conflicts, greys a stale plan and disables Apply", () => {
    const out = html(
      props({
        shown: {
          items: [item("create", "+ Store.extra: long")],
          conflicts: [item("conflict", "! Store changed in the model since the text was loaded")],
          errors: [{ line: 4, col: 5, end_line: 4, end_col: 9, message: "invalid syntax" }],
          warnings: [],
          stale: true,
        },
      }),
    );
    expect(out).toContain('<div class="pi err">✕ line 4: invalid syntax</div>');
    expect(out).toContain("changed in the model since you opened the text");
    expect(out).toContain('class="plan stale"');
    expect(out).toMatch(/<button[^>]*disabled=""[^>]*>Apply/);
  });

  it("offers Compare on a conflict whose model text is known, and not on one without", () => {
    const withText: PlanItem = {
      ...item("conflict", "! Store changed in the model since the text was loaded"),
      model_text: "class Store(Struct):\n    a: long",
      user_text: "class Store(Struct):\n    b: long",
      user_start_line: 4,
      user_end_line: 5,
    };
    const gone = item("conflict", "! Gone changed in the model since the text was loaded");
    const shown = {
      items: [],
      conflicts: [withText, gone],
      errors: [],
      warnings: [],
      stale: false,
    };
    const out = html(props({ shown }));
    expect(out.match(/>Compare<\/button>/g)).toHaveLength(1);
    expect(out).toMatch(/Store changed in the model since the text was loaded<button[^>]*>Compare/);
  });

  it("says when there is nothing to change, and shows the summary and notices", () => {
    const out = html(
      props({ summary: "Applied 1 change(s).", notice: "model changed; Reload to see it" }),
    );
    expect(out).toContain("No changes.");
    expect(out).toContain("Applied 1 change(s).");
    expect(out).toContain("model changed; Reload to see it");
    expect(out).toMatch(/<button[^>]*disabled=""[^>]*>Apply/);
    expect(out).toContain("<kbd>Ctrl+Enter</kbd>");
  });

  it("keeps Apply off until the text can be applied, and shows an apply's warnings", () => {
    const shown = {
      items: [item("create", "+ Store.extra: long")],
      conflicts: [],
      errors: [],
      warnings: [],
      stale: false,
    };
    expect(html(props({ shown, ready: false }))).toMatch(/<button[^>]*disabled=""[^>]*>Apply/);
    const out = html(props({ shown, applyWarnings: ["type 'lng' names no element"] }));
    expect(out).not.toMatch(/<button[^>]*disabled=""[^>]*>Apply/);
    expect(out).toContain('<div class="pi chg">⚠ type &#x27;lng&#x27; names no element</div>');
  });

  it("names the model's kind words in the cheat sheet, and none for a model without them", () => {
    const out = html(props({ kindWords: ["Struct", "Union"] }));
    expect(out).toContain("class X(Struct):");
    expect(out).toContain("kind = Struct · Union (omit when inherited from the base)");
    expect(out).not.toContain("Map");
    const plain = html(props({ kindWords: [] }));
    expect(plain).not.toContain("kind =");
    expect(plain).not.toContain("Struct");
    expect(plain).toContain("class X(Base):");
  });
});

describe("PlanPanel on the review link", () => {
  it("offers no Apply and says the text is read-only", () => {
    const out = html(props({ readOnly: true }));
    expect(out).not.toContain(">Apply<");
    expect(out).toContain("Read-only: opened from the review link.");
    expect(out).not.toContain("Type to add classes");
    expect(html(props())).toContain(">Apply<");
  });
});
