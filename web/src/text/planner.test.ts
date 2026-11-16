import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  appliedSummary,
  createPlanner,
  flipAction,
  itemClass,
  PLAN_DELAY_MS,
  type PlanItem,
  type PlanRequest,
  type PlanResult,
  shownPlan,
  toggleFlip,
} from "./planner";

const item = (kind: PlanItem["kind"], summary: string, flip: string | null = null): PlanItem => ({
  kind,
  target: "{T}",
  summary,
  ops: [],
  line: 3,
  flip,
});
const result = (extra: Partial<PlanResult> = {}): PlanResult => ({
  items: [],
  errors: [],
  conflicts: [],
  warnings: [],
  ...extra,
});
const body = (text: string, flips: string[] = []): PlanRequest => ({
  text,
  base: { a: "1" },
  flips,
});

describe("planner", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("plans once, 300 ms after the last edit, with the latest text", async () => {
    expect(PLAN_DELAY_MS).toBe(300);
    const sent: PlanRequest[] = [];
    const got: PlanResult[] = [];
    const p = createPlanner(
      async (b) => {
        sent.push(b);
        return result({ items: [item("create", `+ ${b.text}`)] });
      },
      (r) => got.push(r),
    );
    p.schedule(body("a"));
    await vi.advanceTimersByTimeAsync(200);
    p.schedule(body("ab"));
    await vi.advanceTimersByTimeAsync(200);
    p.schedule(body("abc"));
    await vi.advanceTimersByTimeAsync(299);
    expect(sent).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(sent).toEqual([body("abc")]);
    expect(got.map((r) => r.items[0].summary)).toEqual(["+ abc"]);
  });

  it("drops an answer overtaken by a later request", async () => {
    const got: string[] = [];
    const answers: Record<string, (r: PlanResult) => void> = {};
    const p = createPlanner(
      (b) =>
        new Promise<PlanResult>((resolve) => {
          answers[b.text] = resolve;
        }),
      (r) => got.push(r.items[0].summary),
    );
    p.schedule(body("old"));
    await vi.advanceTimersByTimeAsync(PLAN_DELAY_MS);
    p.schedule(body("new"));
    await vi.advanceTimersByTimeAsync(PLAN_DELAY_MS);
    answers.new(result({ items: [item("create", "new")] }));
    answers.old(result({ items: [item("create", "old")] }));
    await vi.advanceTimersByTimeAsync(0);
    expect(got).toEqual(["new"]);
  });

  it("cancel stops a pending plan", async () => {
    const request = vi.fn(async () => result());
    const p = createPlanner(request, () => {});
    p.schedule(body("x"));
    p.cancel();
    await vi.advanceTimersByTimeAsync(PLAN_DELAY_MS * 2);
    expect(request).not.toHaveBeenCalled();
  });

  it("a toggled flip goes with the next plan", async () => {
    const sent: PlanRequest[] = [];
    const p = createPlanner(
      async (b) => {
        sent.push(b);
        return result();
      },
      () => {},
    );
    const flips = toggleFlip([], "{A}");
    expect(flips).toEqual(["{A}"]);
    p.schedule(body("t", flips));
    await vi.advanceTimersByTimeAsync(PLAN_DELAY_MS);
    expect(sent[0].flips).toEqual(["{A}"]);
    expect(toggleFlip(flips, "{A}")).toEqual([]);
    expect(toggleFlip(["{A}"], "{B}")).toEqual(["{A}", "{B}"]);
  });
});

describe("plan display", () => {
  it("colours items by kind", () => {
    expect(itemClass(item("create", "+ X"))).toBe("add");
    expect(itemClass(item("place", "+ X"))).toBe("add");
    expect(itemClass(item("update", "~ X"))).toBe("chg");
    expect(itemClass(item("rename", "~ X"))).toBe("chg");
    expect(itemClass(item("delete", "− X"))).toBe("del");
    expect(itemClass(item("conflict", "! X"))).toBe("err");
  });

  it("keeps the last valid plan, greyed, while the text has errors", () => {
    const valid = shownPlan(null, result({ items: [item("create", "+ A.x: long")] }));
    expect(valid.stale).toBe(false);
    const err = { line: 2, col: 1, end_line: 2, end_col: 4, message: "invalid syntax" };
    const broken = shownPlan(valid, result({ errors: [err] }));
    expect(broken.stale).toBe(true);
    expect(broken.items).toEqual(valid.items);
    expect(broken.errors).toEqual([err]);
    const fixed = shownPlan(broken, result());
    expect(fixed).toMatchObject({ stale: false, items: [], errors: [] });
  });

  it("offers a rename's flip both ways, and a retype's on/off", () => {
    expect(flipAction(item("rename", "~ A.one → A.uno", "{G}"), [])).toEqual({
      id: "{G}",
      label: "as delete + add",
    });
    expect(flipAction(item("delete", "− A.one", "{G}"), ["{G}"])).toEqual({
      id: "{G}",
      label: "as rename",
    });
    expect(flipAction(item("update", "~ also update", "retype:{G}"), [])?.label).toBe("turn off");
    expect(
      flipAction(item("update", "~ also update (off)", "retype:{G}"), ["retype:{G}"])?.label,
    ).toBe("turn on");
    expect(flipAction(item("create", "+ A.x: long"), [])).toBeNull();
  });

  it("summarises an apply", () => {
    const items = [
      item("create", "+ struct New in core::data (0 attr)"),
      item("create", "+ Store.extra: long"),
    ];
    expect(appliedSummary(2, 0, items, "package")).toBe(
      "Applied 2 change(s). Created 1 class(es) – drag them from the tree onto a diagram.",
    );
    expect(appliedSummary(2, 1, items, "diagram")).toBe(
      "Applied 2 change(s). Created 1 class(es) and placed them on the diagram. 1 conflict(s) not applied.",
    );
    expect(appliedSummary(1, 0, [items[1]], "package")).toBe("Applied 1 change(s).");
    expect(appliedSummary(0, 0, [], "package")).toBe("Nothing to apply.");
  });
});
