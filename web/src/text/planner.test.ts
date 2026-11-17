import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  appliedSummary,
  comparison,
  conflictNotice,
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

const item = (
  kind: PlanItem["kind"],
  summary: string,
  flip: string | null = null,
  flip_label: string | null = null,
): PlanItem => ({ kind, target: "{T}", summary, ops: [], line: 3, flip, flip_label });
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

  it("flush plans at once, delivers the answer and drops a pending one", async () => {
    const sent: string[] = [];
    const got: string[] = [];
    const p = createPlanner(
      async (b) => {
        sent.push(b.text);
        return result({ items: [item("create", b.text)] });
      },
      (r) => got.push(r.items[0].summary),
    );
    p.schedule(body("typed"));
    const r = await p.flush(body("now"));
    expect(r.items[0].summary).toBe("now");
    await vi.advanceTimersByTimeAsync(PLAN_DELAY_MS * 2);
    expect(sent).toEqual(["now"]);
    expect(got).toEqual(["now"]);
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

  it("offers the flip the server names", () => {
    expect(flipAction(item("rename", "~ A.one → A.uno", "{G}", "as delete + add"))).toEqual({
      id: "{G}",
      label: "as delete + add",
    });
    expect(flipAction(item("update", "~ also update", "retype:{G}", "turn off"))).toEqual({
      id: "retype:{G}",
      label: "turn off",
    });
    expect(flipAction(item("create", "+ A.x: long"))).toBeNull();
  });

  it("summarises an apply with the server's count of created classes", () => {
    expect(appliedSummary(2, 1, "package")).toBe(
      "Applied 2 change(s). Created 1 class(es) – drag them from the tree onto a diagram.",
    );
    expect(appliedSummary(3, 2, "diagram")).toBe(
      "Applied 3 change(s). Created 2 class(es) and placed them on the diagram.",
    );
    expect(appliedSummary(1, 0, "package")).toBe("Applied 1 change(s).");
    expect(appliedSummary(0, 0, "package")).toBe("Nothing applied.");
  });

  it("says which edits a conflict kept", () => {
    expect(conflictNotice(2)).toBe(
      "2 item(s) not applied (changed in the model). Your edits for them are still in the editor. Reload to see the model's version.",
    );
  });
});

describe("comparison", () => {
  const base = {
    kind: "conflict" as const,
    target: "{T}",
    summary: "! Store",
    ops: [],
    line: 3,
  };
  it("is the model's and the user's text with the user's lines, for a conflict that has them", () => {
    expect(
      comparison({
        ...base,
        model_text: "m",
        user_text: "u",
        user_start_line: 3,
        user_end_line: 6,
      }),
    ).toEqual({ model: "m", user: "u", start: 3, end: 6, take: "m" });
  });
  it("takes the server's take text: the model's plus the user's comments inside the item", () => {
    expect(
      comparison({
        ...base,
        model_text: "T = long",
        user_text: "T = int",
        user_start_line: 3,
        user_end_line: 5,
        take_text: "T = long\n# mine",
      })?.take,
    ).toBe("T = long\n# mine");
  });
  it("is none without the model's text, or for an item that is not a conflict", () => {
    expect(comparison({ ...base, model_text: null, user_text: "u" })).toBeNull();
    expect(comparison({ ...base })).toBeNull();
    expect(
      comparison({
        ...base,
        kind: "update",
        model_text: "m",
        user_text: "u",
        user_start_line: 1,
        user_end_line: 1,
      }),
    ).toBeNull();
  });
});
