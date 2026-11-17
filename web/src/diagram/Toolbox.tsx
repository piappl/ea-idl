import { useState } from "react";
import type { Tool, Toolbox as ToolboxData } from "../api/client";
import type { IconName } from "../panels/icons";
import { KindIcon } from "../panels/KindIcon";
import { hintText, type ToolState } from "./connect";

export const UNVERIFIED = "EA storage for this type is not verified yet";

/** The floating toolbox: the server's sections of tools, and what went wrong reading what it offers. */
export function Toolbox({
  toolbox,
  state,
  pick,
}: {
  toolbox: ToolboxData;
  state: ToolState;
  pick: (tool: Tool) => void;
}) {
  const inUse = state.step === "idle" ? null : state.tool.id;
  // the toolbox floats over the diagram: connector sections start folded (the → handle draws the common two)
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const isOpen = (s: ToolboxData["sections"][number]) =>
    open[s.title] ??
    (!s.items.every((t) => t.kind === "connector") || s.items.some((t) => t.id === inUse));
  return (
    <div className="dg-toolbox nowheel" role="toolbar" aria-label="Toolbox">
      {toolbox.warnings.map((w) => (
        <div key={w} className="dg-tool-warn" role="alert">
          ⚠ {w}
        </div>
      ))}
      {toolbox.sections.map((section) => (
        <div key={section.title} className="dg-tsec">
          <button
            type="button"
            className="dg-tt"
            aria-expanded={isOpen(section)}
            onClick={() => setOpen((o) => ({ ...o, [section.title]: !isOpen(section) }))}
          >
            {isOpen(section) ? "▾" : "▸"} {section.title}
          </button>
          {isOpen(section) &&
            section.items.map((tool) => (
              <button
                key={tool.id}
                type="button"
                className={`dg-tool${inUse === tool.id ? " on" : ""}`}
                aria-pressed={inUse === tool.id}
                data-tool={tool.id}
                title={[
                  tool.verified ? tool.label : `${tool.label}: ${UNVERIFIED}`,
                  ...tool.warns,
                ].join("\n")}
                onClick={() => pick(tool)}
              >
                {tool.kind === "connector" ? (
                  <span className="dg-tglyph" aria-hidden="true">
                    {tool.args.type === "Generalization" ? "▷" : "→"}
                  </span>
                ) : (
                  <KindIcon icon={tool.icon as IconName} />
                )}
                <span className="dg-tlabel">{tool.label}</span>
                {tool.warns.length > 0 && (
                  <span className="dg-warns" title={tool.warns.join("\n")}>
                    !
                  </span>
                )}
                {!tool.verified && (
                  <span className="dg-unverified" title={UNVERIFIED}>
                    ?
                  </span>
                )}
              </button>
            ))}
        </div>
      ))}
    </div>
  );
}

/** The hint box: what the tool in use waits for, else how to edit on the canvas. */
export function Hint({ state, packageName }: { state: ToolState; packageName: string }) {
  const text = hintText(state, packageName);
  return (
    <div className="dg-hint" aria-live="polite">
      {text ?? (
        <>
          Select a class and drag its <b className="dg-accent">→</b> handle to another class to
          connect (Shift = generalization). Drag shapes to move. Pick a tool, then click the canvas.
          Drag classes from the tree onto the canvas. Click empty canvas for diagram properties.{" "}
          <kbd>Del</kbd> hides from diagram, <kbd>Ctrl+Z</kbd> undo.
        </>
      )}
    </div>
  );
}
