import { expect, test } from "vitest";
import type { Rect } from "./edit";
import { drawMessages, droppedOrder, messagePath, type SequenceMessage } from "./sequence";

const msg = (guid: string, order: number, y: number, source = "A", target = "B") =>
  ({
    guid,
    name: guid,
    label: `${guid}()`,
    returns: null,
    source,
    target,
    y,
    order,
    kind: "sync",
  }) as SequenceMessage;

const p6 = [msg("m1", 1, 174), msg("m2", 2, 286, "B", "A"), msg("m3", 3, 374)];

test("a message dropped between two others goes between them", () => {
  expect(droppedOrder(p6, "m3", 200)).toEqual(["m1", "m3", "m2"]);
  expect(droppedOrder(p6, "m1", 300)).toEqual(["m2", "m1", "m3"]);
  expect(droppedOrder(p6, "m2", 10)).toEqual(["m2", "m1", "m3"]);
  expect(droppedOrder(p6, "m1", 900)).toEqual(["m2", "m3", "m1"]);
});

test("a message dropped where it already is in the order changes nothing", () => {
  expect(droppedOrder(p6, "m2", 290)).toBeNull();
  expect(droppedOrder(p6, "m2", 200)).toBeNull();
  expect(droppedOrder(p6, "m1", 10)).toBeNull();
  expect(droppedOrder(p6, "nope", 10)).toBeNull();
});

test("messages run between the lifelines' centres; one without its lifeline is not drawn", () => {
  const rects = new Map<string, Rect>([
    ["A", [91, 50, 181, 405]],
    ["B", [353, 50, 443, 405]],
  ]);
  const drawn = drawMessages(
    [...p6, msg("lost", 4, 400, "A", "C")],
    rects,
    "m2",
    { m3: "rv-changed" },
    { guid: "m1", y: 222 },
  );
  expect(drawn.map((d) => [d.msg.guid, d.x1, d.x2, d.y, d.selected, d.className])).toEqual([
    ["m1", 136, 398, 222, false, undefined],
    ["m2", 398, 136, 286, true, undefined],
    ["m3", 136, 398, 374, false, "rv-changed"],
  ]);
});

test("a self message is a small loop to the right", () => {
  expect(messagePath({ x1: 136, x2: 136, y: 100, self: true })).toBe(
    "M 136,100 L 176,100 L 176,115 L 136,115",
  );
  expect(messagePath({ x1: 136, x2: 398, y: 100, self: false })).toBe("M 136,100 L 398,100");
});
