import { expect, test } from "vitest";
import type { DiagramView } from "../api/client";
import { build } from "./DiagramPanel";
import type { DiagramObject } from "./labels";

const obj = (o: Partial<DiagramObject>) =>
  ({
    kind: "Part",
    shape: "lifeline",
    name: "A",
    stereotypes: [],
    compartments: [],
    rect: [0, 0, 90, 300],
    drawn_height: 300,
    z: 1,
    ...o,
  }) as DiagramObject;

const view = (o: Partial<DiagramView>) =>
  ({
    guid: "{D}",
    name: "D",
    type: "Logical",
    objects: [],
    lines: [],
    messages: [],
    packages: [],
    ...o,
  }) as DiagramView;

const z = (v: DiagramView) =>
  Object.fromEntries(
    build(v, [], null, {}, {}, false, null).nodes.map((n) => [n.id, n.zIndex ?? 0]),
  );

const objects = [
  obj({ element: "{L}", z: 1 }),
  obj({ element: "{F}", kind: "InteractionFragment", shape: "fragment", z: 2 }),
  obj({ element: "{N}", kind: "Note", shape: "note", z: 3 }),
];

test("a sequence diagram's notes go above its messages, even the backmost, with no messages yet", () => {
  const layers = z(view({ type: "Sequence", objects }));
  // the messages' layer is 100000 (MESSAGES_Z): the note at the largest z still clears it
  expect(layers["{N}"]).toBeGreaterThan(100000);
  expect(layers["{F}"]).toBeLessThan(0);
  expect(layers["{L}"]).toBeGreaterThanOrEqual(0);
});

test("a note on another diagram stays in the shapes' layer", () => {
  const layers = z(view({ type: "Logical", objects }));
  expect(layers["{N}"]).toBeLessThan(100000);
});
