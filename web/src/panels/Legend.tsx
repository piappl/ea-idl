import { useEffect, useRef, useState } from "react";

export type Marker = { sample: string; className: string; meaning: string };

/** Every marker the tree, the diagrams and the chrome use, with its meaning. */
export const MARKERS: Marker[] = [
  { sample: "●", className: "marker linked", meaning: "attribute linked to an association" },
  {
    sample: "○",
    className: "marker unlinked",
    meaning: "attribute with a class type but no association",
  },
  {
    sample: "(blank)",
    className: "marker",
    meaning: "primitive type, or an enum literal: no link to make",
  },
  {
    sample: "Type",
    className: "type unknown",
    meaning: "red type: the name matches no known class or primitive",
  },
  { sample: "¶", className: "hasnote", meaning: "has notes" },
  { sample: "", className: "ondia", meaning: "on the open diagram" },
  { sample: "name", className: "lbl-new", meaning: "green label: new in this session" },
  { sample: "name", className: "lbl-mod", meaning: "amber label: changed in this session" },
  {
    sample: "+N",
    className: "badge-demo",
    meaning: "N connectors of the class lead off the diagram",
  },
  { sample: "×N", className: "badge-demo", meaning: "N connectors of one type drawn as one line" },
  {
    sample: "",
    className: "newbox",
    meaning: "dashed green box: a class added to the diagram in this session",
  },
  {
    sample: "SVG",
    className: "badge-demo",
    meaning: "drawn by the server; editing on canvas comes later",
  },
];

export function LegendList() {
  return (
    <dl className="legend-list">
      {MARKERS.map((m) => (
        <div key={m.meaning} className="legend-row" title={m.meaning}>
          <dt>
            <span className={m.className} title={m.meaning}>
              {m.sample}
            </span>
          </dt>
          <dd>{m.meaning}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The "?" button of the status bar with its popover. */
export function Legend() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return (
    <span className="legend" ref={ref}>
      <button
        type="button"
        className="legend-btn"
        aria-label="Legend"
        aria-expanded={open}
        title="Legend: what the markers mean"
        onClick={() => setOpen(!open)}
      >
        ?
      </button>
      {open && (
        <div className="legend-pop" role="dialog" aria-label="Legend">
          <h3>Legend</h3>
          <LegendList />
        </div>
      )}
    </span>
  );
}
