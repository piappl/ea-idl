import { expect, test } from "vitest";
import type { DiagramLine } from "./bundle";
import { bundleConnectors, bundleLines, MIXED, pairKey } from "./bundle";

const STORE = "{B-STORE}";
const IDENT = "{A-IDENT}";

const line = (
  connector: string,
  type: string,
  source: string,
  target: string,
  target_role: string | null = null,
): DiagramLine => ({
  connector,
  type,
  source,
  target,
  source_role: null,
  target_role,
  source_card: null,
  target_card: null,
  name: null,
  direction: "Source -> Destination",
});

const lines = [
  line("{c3}", "Association", STORE, IDENT, "one"),
  line("{c1}", "Association", STORE, IDENT, "many"),
  line("{c2}", "Association", STORE, IDENT, "opt"),
  line("{g1}", "Generalization", "{A}", "{B}"),
];

test("same-type lines between one pair bundle into one with a count label", () => {
  const drawn = bundleLines(lines, new Set());
  expect(drawn).toHaveLength(2);
  expect(drawn[0]).toEqual({
    id: "b:{c1},{c2},{c3}",
    type: "Association",
    source: STORE,
    target: IDENT,
    connectors: ["{c1}", "{c2}", "{c3}"],
    label: "×3",
    direction: "Source -> Destination",
    midTop: null,
    midBottom: null,
  });
  expect(drawn[1]).toMatchObject({ type: "Generalization", connectors: ["{g1}"] });
});

test("a pair in separate draws each connector labelled with its target role", () => {
  const key = `Association|${IDENT}|${STORE}`;
  expect(pairKey(lines[0])).toBe(key);
  const drawn = bundleLines(lines, new Set([key]));
  expect(drawn).toHaveLength(4);
  expect(drawn.map((d) => d.label)).toEqual(["one", "many", "opt", null]);
  expect(drawn.map((d) => d.connectors)).toEqual([["{c3}"], ["{c1}"], ["{c2}"], ["{g1}"]]);
  expect(drawn[0].id).not.toBe(drawn[1].id);
});

test("a reversed line of the same type bundles with the forward one", () => {
  const drawn = bundleLines(
    [line("{x}", "Association", "{A}", "{B}"), line("{y}", "Association", "{B}", "{A}")],
    new Set(),
  );
  expect(drawn).toHaveLength(1);
  expect(drawn[0]).toMatchObject({ label: "×2", connectors: ["{x}", "{y}"] });
});

test("different types between one pair stay apart", () => {
  const drawn = bundleLines(
    [line("{x}", "Association", "{A}", "{B}"), line("{y}", "Generalization", "{A}", "{B}")],
    new Set(),
  );
  expect(drawn).toHaveLength(2);
});

const directed = (connector: string, source: string, target: string, direction: string | null) => ({
  ...line(connector, "Association", source, target),
  direction,
});

test("a bundle whose connectors agree on direction (in its own orientation) keeps it", () => {
  const drawn = bundleLines(
    [
      directed("{x}", "{A}", "{B}", "Source -> Destination"),
      directed("{y}", "{B}", "{A}", "Destination -> Source"),
    ],
    new Set(),
  );
  expect(drawn).toHaveLength(1);
  expect(drawn[0]).toMatchObject({
    source: "{A}",
    target: "{B}",
    direction: "Source -> Destination",
  });
});

test("a bundle whose connectors disagree on direction is mixed: no arrowheads", () => {
  const ab = directed("{x}", "{A}", "{B}", "Source -> Destination");
  const ba = directed("{y}", "{B}", "{A}", "Source -> Destination");
  expect(bundleLines([ab, ba], new Set())[0].direction).toBe(MIXED);
  const none = directed("{z}", "{A}", "{B}", "Unspecified");
  expect(bundleLines([ab, none], new Set())[0].direction).toBe(MIXED);
  const unset = directed("{w}", "{B}", "{A}", null);
  expect(bundleLines([none, unset], new Set())[0].direction).toBe("Unspecified");
});

test("bundleConnectors reads a bundle id back, and nothing else", () => {
  const [drawn] = bundleLines(lines.slice(0, 3), new Set());
  expect(bundleConnectors(drawn.id)).toEqual(["{c1}", "{c2}", "{c3}"]);
  expect(bundleConnectors("{c1}")).toBeNull();
});

test("a single line keeps the server's middle labels; a bundle has none", () => {
  const union = {
    ...line("{u}", "Association", "{A}", "{B}"),
    mid_top: "n",
    mid_bottom: "«union»",
  };
  expect(bundleLines([union], new Set())[0]).toMatchObject({ midTop: "n", midBottom: "«union»" });
  const twice = bundleLines([union, { ...union, connector: "{v}" }], new Set())[0];
  expect(twice).toMatchObject({ midTop: null, midBottom: null });
});
