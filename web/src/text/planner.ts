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

const RETYPE = "retype:";

/**
 * The flip an item offers: a rename can be planned as delete + add instead (and back: both halves of a flipped
 * pair carry its id); a retype by name can be turned off (and on). None for an item without a flip id.
 */
export function flipAction(item: PlanItem, flips: string[]): { id: string; label: string } | null {
  const id = item.flip;
  if (!id) return null;
  const flipped = flips.includes(id);
  if (id.startsWith(RETYPE)) return { id, label: flipped ? "turn on" : "turn off" };
  return { id, label: flipped ? "as rename" : "as delete + add" };
}

/** A created class or typedef (not an attribute or literal): the server's summary counts its attributes. */
const createsClass = (item: PlanItem) =>
  item.kind === "create" && /\(\d+ attr\)/.test(item.summary);

/** The line shown after an apply: how many items ran, the classes created and where they went, conflicts. */
export function appliedSummary(
  applied: number,
  conflicts: number,
  items: PlanItem[],
  scope: TextScope,
): string {
  if (applied === 0 && conflicts === 0) return "Nothing to apply.";
  const parts = [`Applied ${applied} change(s).`];
  const created = items.filter(createsClass).length;
  if (created > 0) {
    parts.push(
      scope === "diagram"
        ? `Created ${created} class(es) and placed them on the diagram.`
        : `Created ${created} class(es) – drag them from the tree onto a diagram.`,
    );
  }
  if (conflicts > 0) parts.push(`${conflicts} conflict(s) not applied.`);
  return parts.join(" ");
}
