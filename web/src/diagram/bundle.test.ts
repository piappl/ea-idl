import { expect, test } from "vitest";
import type { DiagramLine } from "./bundle";
import { bundleConnectors, bundleLines, PLAIN, pairKey } from "./bundle";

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
  source_end: { kind: "none" },
  target_end: { kind: "arrow" },
  stereotypes: [],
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
    ends: { source: "none", target: "arrow" },
    midTop: null,
    midBottom: null,
    dash: null,
    title: "Association",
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

type Kind = DiagramLine["source_end"]["kind"];
const ended = (connector: string, source: string, target: string, from: Kind, to: Kind) => ({
  ...line(connector, "Association", source, target),
  source_end: { kind: from },
  target_end: { kind: to },
});

test("a single line takes the server's ends", () => {
  const [drawn] = bundleLines([ended("{x}", "{A}", "{B}", "filled-diamond", "arrow")], new Set());
  expect(drawn.ends).toEqual({ source: "filled-diamond", target: "arrow" });
});

test("a bundle whose connectors agree on their ends (in its own orientation) keeps them", () => {
  const drawn = bundleLines(
    [
      ended("{x}", "{A}", "{B}", "diamond", "arrow"),
      ended("{y}", "{B}", "{A}", "arrow", "diamond"),
    ],
    new Set(),
  );
  expect(drawn).toHaveLength(1);
  expect(drawn[0]).toMatchObject({
    source: "{A}",
    target: "{B}",
    ends: { source: "diamond", target: "arrow" },
  });
});

test("a bundle whose connectors disagree on their ends is drawn plain", () => {
  const ab = ended("{x}", "{A}", "{B}", "none", "arrow");
  const ba = ended("{y}", "{B}", "{A}", "none", "arrow");
  expect(bundleLines([ab, ba], new Set())[0].ends).toEqual(PLAIN);
  const none = ended("{z}", "{A}", "{B}", "none", "none");
  expect(bundleLines([ab, none], new Set())[0].ends).toEqual(PLAIN);
  const back = ended("{w}", "{B}", "{A}", "arrow", "none");
  expect(bundleLines([ab, back], new Set())[0].ends).toEqual({ source: "none", target: "arrow" });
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

test("the server's dash goes with a single line and with a bundle", () => {
  const flow = { ...line("{f}", "InformationFlow", "{A}", "{B}"), dash: "6,3" };
  expect(bundleLines([flow], new Set())[0].dash).toBe("6,3");
  expect(bundleLines([flow, { ...flow, connector: "{g}" }], new Set())[0].dash).toBe("6,3");
  expect(bundleLines([line("{a}", "Association", "{A}", "{B}")], new Set())[0].dash).toBeNull();
});

test("a line's tooltip names its stereotypes with its type", () => {
  const traced = { ...line("{t1}", "Abstraction", "{A}", "{B}"), stereotypes: ["trace"] };
  const both = { ...line("{t2}", "Abstraction", "{C}", "{D}"), stereotypes: ["trace", "refine"] };
  const plain = line("{p1}", "Dependency", "{A}", "{B}");
  const titles = bundleLines([traced, both, plain], new Set()).map((l) => l.title);
  expect(titles).toEqual(["«trace» Abstraction", "«trace, refine» Abstraction", "Dependency"]);
  // a bundle: the stereotypes its connectors have, each once
  const bundled = bundleLines(
    [traced, { ...traced, connector: "{t3}", stereotypes: ["trace", "refine"] }],
    new Set(),
  );
  expect(bundled.map((l) => l.title)).toEqual(["«trace, refine» Abstraction"]);
});
