import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Tool } from "../api/client";
import { Toolbox, UNVERIFIED } from "./Toolbox";

const tool = (id: string, extra: Partial<Tool> = {}): Tool => ({
  id,
  label: id,
  icon: "other",
  kind: "element",
  op: "create_and_place",
  args: {},
  verified: true,
  warns: [],
  ...extra,
});

// element tools: a section of connectors only starts folded
const html = (items: Tool[]) =>
  renderToStaticMarkup(
    <Toolbox
      toolbox={{ sections: [{ title: "Basic", items }], warnings: [] }}
      state={{ step: "idle" }}
      pick={() => {}}
    />,
  );

describe("Toolbox", () => {
  it("marks a tool eaedit warns about in amber, with the warning as its title", () => {
    const warn = "unusual-ends: ControlFlow belongs between activity nodes, ports or states";
    const out = html([tool("ControlFlow", { warns: [warn] }), tool("Association")]);
    const flow = out.slice(
      out.indexOf('data-tool="ControlFlow"'),
      out.indexOf('data-tool="Association"'),
    );
    expect(flow).toContain(`<span class="dg-warns" title="${warn}">`);
    expect(out.slice(out.indexOf('data-tool="Association"'))).not.toContain("dg-warns");
  });

  it("keeps the unverified mark beside it", () => {
    const warn = "unverified-default: EA's defaults for Aggregation are not verified";
    const out = html([tool("Aggregation", { verified: false, warns: [warn] })]);
    expect(out).toContain(`title="${UNVERIFIED}"`);
    expect(out).toContain("dg-warns");
    expect(out).toContain("unverified-default");
  });
});
