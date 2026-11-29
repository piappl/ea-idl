import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Details } from "../../api/client";
import { deleteChoices } from "./Attribute";
import { untouched } from "./AttributeGrid";
import { ConnectorEnd, MessageOperation, noSemicolon } from "./Connector";
import { kindChange } from "./Element";
import { Connectors, ShownOn } from "./shared";

const details = (extra: Partial<Details>): Details => ({
  guid: "{X}",
  kind: "element",
  name: "X",
  qualified_name: "M::X",
  type: "Class",
  stereotypes: [],
  notes: null,
  fields: {},
  tags: {},
  package: "M",
  attributes: [],
  literals: [],
  literal_rows: [],
  connectors: [],
  link: null,
  change: null,
  icon: "class",
  refs: {},
  used_by: [],
  related: [],
  kind_options: [],
  idl_kind: null,
  diagrams: [],
  path: [],
  operation_options: [],
  operation_state: null,
  classifier_options: [],
  operands: null,
  ...extra,
});

describe("kind select", () => {
  it("swaps the kind in one op", () => {
    const d = details({ idl_kind: "IDL::idlStruct" });
    expect(kindChange(d, "IDL::idlUnion")).toEqual({
      op: "replace_stereotype",
      args: { target: "{X}", old: "IDL::idlStruct", new: "IDL::idlUnion" },
    });
  });
  it("adds a first kind, and sends nothing for the current one", () => {
    expect(kindChange(details({ idl_kind: null }), "idlMap")).toEqual({
      op: "add_stereotype",
      args: { target: "{X}", name: "idlMap" },
    });
    expect(kindChange(details({ idl_kind: "IDL::idlStruct" }), "IDL::idlStruct")).toBeNull();
    expect(kindChange(details({ idl_kind: null }), "")).toBeNull();
  });
});

describe("delete attribute", () => {
  const attr = (link: Details["link"]) =>
    details({ guid: "{A}", kind: "attribute", name: "one", type: "Identifier", link });

  it("a linked attribute asks about its association: OK deletes both, the second keeps it", () => {
    const c = deleteChoices(attr("linked"));
    expect(c.message).toBe("Delete attribute one? Also delete its association to Identifier?");
    expect(c.choices.map((x) => [x.label, x.op])).toEqual([
      ["OK", { op: "delete_attribute", args: { attr: "{A}", keep_association: false } }],
      [
        "Keep association",
        { op: "delete_attribute", args: { attr: "{A}", keep_association: true } },
      ],
    ]);
  });
  it("an unlinked attribute has just OK", () => {
    const c = deleteChoices(attr("unlinked"));
    expect(c.message).toBe("Delete attribute one?");
    expect(c.choices.map((x) => x.label)).toEqual(["OK"]);
  });
  it("a literal is named so", () => {
    expect(deleteChoices(attr(null)).message).toBe("Delete literal one?");
  });
});

describe("empty new grid row", () => {
  const row = {
    guid: "{A}",
    name: "(unnamed)",
    notes: null,
    type: null,
    lower: "1",
    upper: "1",
    link: null,
  };
  it("is a row still as added", () => {
    expect(untouched(row)).toBe(true);
    expect(untouched({ ...row, lower: null, upper: null })).toBe(true);
  });
  it("is not once anything is filled in", () => {
    expect(untouched({ ...row, name: "ref" })).toBe(false);
    expect(untouched({ ...row, type: "long" })).toBe(false);
    expect(untouched({ ...row, upper: "*" })).toBe(false);
    expect(untouched({ ...row, notes: "n" })).toBe(false);
  });
});

describe("connector ends", () => {
  const conn = details({
    guid: "{C}",
    kind: "connector",
    type: "Association",
    fields: { source: "M::Message", target: "M::MessageHeader", target_feature: "kind" },
    refs: { source: "{S}", target: "{T}", target_feature: "{F}" },
  });
  const text = (html: string) => html.replace(/<[^>]+>/g, "");

  it("an end linked to an attribute shows its class and the attribute", () => {
    const html = renderToStaticMarkup(<ConnectorEnd d={conn} end="target" />);
    expect(text(html)).toBe("MessageHeader.kind");
    expect(html.match(/<button/g)).toHaveLength(2);
  });
  it("an end without one shows its class only", () => {
    const html = renderToStaticMarkup(<ConnectorEnd d={conn} end="source" />);
    expect(text(html)).toBe("Message");
    expect(html.match(/<button/g)).toHaveLength(1);
  });
});

describe("connector list", () => {
  const row = (extra: Partial<Details["connectors"][number]>): Details["connectors"][number] => ({
    guid: "{C}",
    type: "Association",
    name: null,
    source: "{IoN}",
    target: "{N}",
    source_name: "IdentifierOrName",
    target_name: "Name",
    source_role: null,
    target_role: "name",
    source_card: null,
    target_card: "0..1",
    ...extra,
  });
  const cells = (html: string) =>
    [...html.matchAll(/<td[^>]*>(.*?)<\/td>/g)].map((m) => m[1].replace(/<[^>]+>/g, ""));

  it("names the class at each end, with role and multiplicity", () => {
    const html = renderToStaticMarkup(<Connectors rows={[row({})]} self="{IoN}" />);
    expect(cells(html)).toEqual(["Association", "IdentifierOrName", "Name name 0..1"]);
  });
  it("links the other class, not this one", () => {
    const html = renderToStaticMarkup(<Connectors rows={[row({})]} self="{N}" />);
    expect(html.match(/<button[^>]*>([^<]*)</g)).toEqual([
      expect.stringContaining("IdentifierOrName"),
    ]);
  });
  it("shows a Name column only when a connector has a name", () => {
    expect(renderToStaticMarkup(<Connectors rows={[row({})]} self="{IoN}" />)).not.toContain(
      ">Name</th>",
    );
    expect(
      renderToStaticMarkup(<Connectors rows={[row({ name: "owns" })]} self="{IoN}" />),
    ).toContain(">Name</th>");
  });
});

describe("shown on", () => {
  it("lists the diagrams showing the item, or says there are none", () => {
    const on = renderToStaticMarkup(
      <ShownOn
        d={details({
          diagrams: [
            {
              guid: "{D1}",
              name: "identifier",
              icon: "diagram",
              package: "M::data",
              connectors: 0,
            },
            {
              guid: "{D2}",
              name: "message",
              icon: "diagram",
              package: "M::message",
              connectors: 0,
            },
          ],
        })}
      />,
    );
    expect(on.replace(/<[^>]+>/g, "")).toContain("identifier, message");
    expect(on.match(/<button/g)).toHaveLength(2);
    expect(renderToStaticMarkup(<ShownOn d={details({})} />)).toContain("on no diagram");
  });
});

describe("message operation", () => {
  const run = async () => ({});
  it("offers the server's operations, with an unbound choice while unbound", () => {
    const d = details({
      kind: "connector",
      type: "Sequence",
      operation_state: "unbound",
      operation_options: [{ value: "{OP}", label: "compute()" }],
    });
    const html = renderToStaticMarkup(<MessageOperation d={d} run={run} />);
    expect(html).toContain("— (not bound)");
    expect(html).toContain("compute()");
    expect(html).not.toContain("Arguments");
  });
  it("shows arguments and assign-to once bound", () => {
    const d = details({
      kind: "connector",
      type: "Sequence",
      refs: { operation: "{OP}" },
      operation_state: "bound",
      fields: { arguments: "42", assign_to: "r" },
      operation_options: [{ value: "{OP}", label: "compute()" }],
    });
    const html = renderToStaticMarkup(<MessageOperation d={d} run={run} />);
    expect(html).not.toContain("not bound");
    expect(html).toContain("Arguments");
    expect(html).toContain('value="42"');
  });
  it("says why there is nothing to bind", () => {
    const d = details({ kind: "connector", type: "Sequence", operation_state: "unbound" });
    expect(renderToStaticMarkup(<MessageOperation d={d} run={run} />)).toContain("no classifier");
  });
  it("shows nothing where binding is not offered (an XMI export)", () => {
    const d = details({ kind: "connector", type: "Sequence" });
    expect(renderToStaticMarkup(<MessageOperation d={d} run={run} />)).toBe("");
  });
  it("says a missing operation is missing, keeps it shown and locks the arguments", () => {
    const d = details({
      kind: "connector",
      type: "Sequence",
      name: "doIt()",
      refs: { operation: "{GONE}" },
      operation_state: "missing",
      fields: { arguments: "42", assign_to: "" },
      operation_options: [{ value: "{OP}", label: "compute()" }],
    });
    const html = renderToStaticMarkup(<MessageOperation d={d} run={run} />);
    expect(html).toContain("bound to a missing operation");
    expect(html).toContain("doIt() (not offered)");
    expect(html).toMatch(
      /aria-label="Arguments"[^>]*readOnly|readOnly[^>]*aria-label="Arguments"/i,
    );
  });
  it("refuses ';' in an argument", () => {
    expect(noSemicolon("a;b")).toBe("cannot hold ';'");
    expect(noSemicolon("a, b")).toBeNull();
  });
});
