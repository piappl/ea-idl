import type { DiagramView } from "../api/client";
import type { Rect } from "./edit";

export type SequenceMessage = DiagramView["messages"][number];

/** A lifeline's head height (px), as the server renderer draws it (EA's standard head). */
export const LIFELINE_HEAD = 50;

/** How far right a self message's loop reaches, and how far down it comes back (px), as the renderer draws it. */
export const SELF_LOOP_W = 40;
export const SELF_LOOP_H = 15;

/** A message as the canvas draws it: from the source lifeline's centre to the target's, at `y`. */
export type DrawnMessage = {
  msg: SequenceMessage;
  x1: number;
  x2: number;
  y: number;
  self: boolean;
  selected: boolean;
  /** An extra CSS class: the review's change mark or ring. */
  className?: string;
};

const centre = ([l, , r]: Rect) => (l + r) / 2;

/**
 * The messages drawn between the lifelines (`rects`: where each element's shape is drawn now), at their `y` (or,
 * for the one being dragged, where the pointer has it). A message whose lifeline is not drawn is left out.
 */
export function drawMessages(
  messages: readonly SequenceMessage[],
  rects: ReadonlyMap<string, Rect>,
  selected: string | null,
  marks: Record<string, string>,
  dragged: { guid: string; y: number } | null,
): DrawnMessage[] {
  const out: DrawnMessage[] = [];
  for (const msg of messages) {
    const a = rects.get(msg.source);
    const b = rects.get(msg.target);
    if (!a || !b) continue;
    out.push({
      msg,
      x1: centre(a),
      x2: centre(b),
      y: dragged?.guid === msg.guid ? dragged.y : msg.y,
      self: msg.source === msg.target,
      selected: selected === msg.guid,
      className: marks[msg.guid],
    });
  }
  return out;
}

/** The SVG path of a drawn message: a horizontal arrow, or a small loop out to the right and back. */
export function messagePath(m: Pick<DrawnMessage, "x1" | "x2" | "y" | "self">): string {
  if (m.self) {
    const right = m.x1 + SELF_LOOP_W;
    const bottom = m.y + SELF_LOOP_H;
    return `M ${m.x1},${m.y} L ${right},${m.y} L ${right},${bottom} L ${m.x2},${bottom}`;
  }
  return `M ${m.x1},${m.y} L ${m.x2},${m.y}`;
}

/**
 * The diagram's messages (GUIDs) in their new order when message `guid` is dropped at `y`: it goes after every
 * other message drawn above `y`. Null when that is the order they have already.
 */
export function droppedOrder(
  messages: readonly Pick<SequenceMessage, "guid" | "y" | "order">[],
  guid: string,
  y: number,
): string[] | null {
  const ordered = [...messages].sort((a, b) => a.order - b.order);
  if (!ordered.some((m) => m.guid === guid)) return null;
  const others = ordered.filter((m) => m.guid !== guid);
  const at = others.filter((m) => m.y < y).length;
  const next = [
    ...others.slice(0, at).map((m) => m.guid),
    guid,
    ...others.slice(at).map((m) => m.guid),
  ];
  return next.every((g, i) => g === ordered[i].guid) ? null : next;
}
