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

// element tools (a section starts folded only when the server folds it)
const html = (items: Tool[]) =>
  renderToStaticMarkup(
    <Toolbox
      toolbox={{ sections: [{ title: "Basic", items, folded: false }], warnings: [] }}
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
    const warn = "unusual-ends: Transition belongs between activity nodes, ports or states";
    const out = html([tool("Transition", { verified: false, warns: [warn] })]);
    expect(out).toContain(`title="${UNVERIFIED}"`);
    expect(out).toContain(`<span class="dg-warns" title="${warn}">`);
  });

  it("folds a section only when the server says so, and not while its tool is in use", () => {
    const connector = (id: string) => tool(id, { kind: "connector", op: "connect" });
    const boxed = (folded: boolean, inUse: Tool | null) =>
      renderToStaticMarkup(
        <Toolbox
          toolbox={{
            sections: [{ title: "Messages", items: [connector("message:sync")], folded }],
            warnings: [],
          }}
          state={inUse ? { step: "armed", tool: inUse } : { step: "idle" }}
          pick={() => {}}
        />,
      );
    // connectors only, but open: a sequence diagram's messages have no handle to draw them
    expect(boxed(false, null)).toContain('data-tool="message:sync"');
    expect(boxed(false, null)).toContain("▾ Messages");
    expect(boxed(true, null)).not.toContain('data-tool="message:sync"');
    expect(boxed(true, null)).toContain("▸ Messages");
    expect(boxed(true, connector("message:sync"))).toContain('data-tool="message:sync"');
  });
});
