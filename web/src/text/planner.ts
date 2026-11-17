/**
 * The text tab's plan, as the server makes it: requested a moment after the last edit, older answers dropped,
 * and shown without any notation rules of its own (parsing, planning, errors and conflicts are the server's).
 */
import type { TextError, TextPlan, TextPlanRequest, TextScope } from "../api/edit";
import type { components } from "../api/types";

export type PlanItem = components["schemas"]["PlanItemOut"];
export type PlanResult = TextPlan;
export type PlanRequest = TextPlanRequest & { base: Record<string, string>; flips: string[] };

/** Time after the last edit before the text is planned. */
export const PLAN_DELAY_MS = 300;

export type Planner = {
  /** Plan `body` once nothing newer is scheduled for `PLAN_DELAY_MS`. */
  schedule: (body: PlanRequest) => void;
  /** Plan `body` now (a scheduled plan is dropped); the answer also goes to `onResult`. */
  flush: (body: PlanRequest) => Promise<PlanResult>;
  /** Forget a scheduled plan and any answer still on its way. */
  cancel: () => void;
};

/**
 * Debounced planning: `request` runs `delay` ms after the last `schedule`; only the answer to the latest request
 * reaches `onResult` (an older one arriving late is dropped), and a failure reaches `onError`.
 */
export function createPlanner(
  request: (body: PlanRequest) => Promise<PlanResult>,
  onResult: (result: PlanResult, body: PlanRequest) => void,
  onError: (error: unknown) => void = () => {},
  delay: number = PLAN_DELAY_MS,
): Planner {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let latest = 0;
  return {
    schedule(body) {
      clearTimeout(timer);
      const ticket = ++latest;
      timer = setTimeout(() => {
        request(body).then(
          (result) => {
            if (ticket === latest) onResult(result, body);
          },
          (error) => {
            if (ticket === latest) onError(error);
          },
        );
      }, delay);
    },
    async flush(body) {
      clearTimeout(timer);
      const ticket = ++latest;
      const result = await request(body);
      if (ticket === latest) onResult(result, body);
      return result;
    },
    cancel() {
      clearTimeout(timer);
      latest++;
    },
  };
}

/** `flips` with `id` added, or removed when it is there. */
export const toggleFlip = (flips: string[], id: string): string[] =>
  flips.includes(id) ? flips.filter((f) => f !== id) : [...flips, id];

/** What the panel shows: the plan, its errors and conflicts; `stale` when the items are the last valid plan's. */
export type Shown = {
  items: PlanItem[];
  conflicts: PlanItem[];
  errors: TextError[];
  warnings: TextError[];
  stale: boolean;
};

export const EMPTY: Shown = { items: [], conflicts: [], errors: [], warnings: [], stale: false };

/**
 * The panel's next state for `result`: a text with errors plans nothing, so the last valid plan stays (greyed,
 * `stale`) under the errors instead of the panel flickering empty while a line is half typed.
 */
export function shownPlan(previous: Shown | null, result: PlanResult): Shown {
  if (result.errors.length > 0) {
    return {
      items: previous?.items ?? [],
      conflicts: previous?.conflicts ?? [],
      errors: result.errors,
      warnings: result.warnings,
      stale: true,
    };
  }
  return { ...result, stale: false };
}

/** The colour class of an item: added (green), changed (amber), removed (red), refused (red). */
export function itemClass(item: PlanItem): "add" | "chg" | "del" | "err" {
  switch (item.kind) {
    case "create":
    case "place":
      return "add";
    case "delete":
      return "del";
    case "conflict":
      return "err";
    default:
      return "chg";
  }
}

/** The flip an item offers, as the server names it (a rename planned as delete + add instead, and back; a retype
 * by name turned off and on); none for an item without one. */
export function flipAction(item: PlanItem): { id: string; label: string } | null {
  return item.flip && item.flip_label ? { id: item.flip, label: item.flip_label } : null;
}

/** The line shown after an apply: how many items ran, and the classes it created (`created`, from the server). */
export function appliedSummary(applied: number, created: number, scope: TextScope): string {
  if (applied === 0) return "Nothing applied.";
  const parts = [`Applied ${applied} change(s).`];
  if (created > 0) {
    parts.push(
      scope === "diagram"
        ? `Created ${created} class(es) and placed them on the diagram.`
        : `Created ${created} class(es) – drag them from the tree onto a diagram.`,
    );
  }
  return parts.join(" ");
}

/** The notice after an apply that refused `n` conflicting items: their edits stay in the editor. */
export const conflictNotice = (n: number) =>
  `${n} item(s) not applied (changed in the model). Your edits for them are still in the editor. Reload to see the model's version.`;

/** What "Compare" shows for a conflict: the model's current item text and the user's, the lines of the user's in
 * the text, and what "Take model's" puts there (`take`, the server's: the model's text plus the user's comments that
 * sat inside the item); none when the model no longer has the item (or it is the notes). */
export function comparison(
  item: PlanItem,
): { model: string; user: string; start: number; end: number; take: string } | null {
  const { model_text, user_text, user_start_line, user_end_line, take_text } = item;
  if (item.kind !== "conflict" || model_text == null || user_text == null) return null;
  if (user_start_line == null || user_end_line == null) return null;
  return {
    model: model_text,
    user: user_text,
    start: user_start_line,
    end: user_end_line,
    take: take_text ?? model_text,
  };
}
