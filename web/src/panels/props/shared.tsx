import type { ReactNode } from "react";
import type { Details } from "../../api/client";
import { useSeparate } from "../../diagram/separate";
import { useUi } from "../../state";
import { formatMultiplicity } from "../fields";
import { LinkMarker } from "../LinkMarker";

export type Attr = Details["attributes"][number];
export type Run = (op: string, args: Record<string, unknown>) => Promise<unknown>;

/** The last segment of a qualified name. */
export const lastName = (q: unknown) =>
  String(q ?? "")
    .split("::")
    .pop() as string;

export const text = (v: unknown) => (v == null || v === "" ? "" : String(v));

/** The package a new session opens on when this item is edited: its owner, or a root package itself. */
export const focusOf = (d: Details) => d.refs.package ?? d.guid;

/** Read-only label/value rows. */
export function ReadFields({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl>
      {rows.map(([k, v]) => (
        <div key={k} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v === "" || v == null ? <span className="muted">-</span> : v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A name that selects an item, by mouse or keyboard. */
export function ItemLink({
  guid,
  kind,
  children,
}: {
  guid: string | null | undefined;
  kind: string;
  children: ReactNode;
}) {
  const select = useUi((s) => s.select);
  if (!guid) return <>{children}</>;
  return (
    <button type="button" className="link" onClick={() => select({ guid, kind })}>
      {children}
    </button>
  );
}

export function TypeText({
  type,
  link,
}: {
  type: string | null;
  link: Attr["link"] | null | undefined;
}) {
  return <span className={link === "unknown" ? "unknown" : undefined}>{type ?? ""}</span>;
}

/** The plan-1 attribute table (read-only; the editable grid replaces it). */
export function AttributeTable({ rows }: { rows: Attr[] }) {
  const select = useUi((s) => s.select);
  if (rows.length === 0) return <div className="muted">No attributes</div>;
  return (
    <table>
      <thead>
        <tr>
          <th />
          <th>Name</th>
          <th>Type</th>
          <th>Mult.</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {rows.map((a) => (
          <tr
            key={a.guid}
            className="click"
            tabIndex={0}
            onClick={() => select({ guid: a.guid, kind: "attribute" })}
            onKeyDown={(e) => e.key === "Enter" && select({ guid: a.guid, kind: "attribute" })}
          >
            <td>
              <LinkMarker link={a.link} />
            </td>
            <td>{a.name}</td>
            <td>
              <TypeText type={a.type} link={a.link} />
            </td>
            <td>{formatMultiplicity(a.lower, a.upper)}</td>
            <td className="muted">{a.notes ? "¶" : ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Connectors({ rows }: { rows: Details["connectors"] }) {
  const select = useUi((s) => s.select);
  if (rows.length === 0) return null;
  return (
    <>
      <h2>Connectors</h2>
      <table>
        <thead>
          <tr>
            <th>Type</th>
            <th>Name</th>
            <th>Source</th>
            <th>Target</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr
              key={c.guid}
              className="click"
              tabIndex={0}
              onClick={() => select({ guid: c.guid, kind: "connector" })}
              onKeyDown={(e) => e.key === "Enter" && select({ guid: c.guid, kind: "connector" })}
            >
              <td>{c.type}</td>
              <td>{c.name}</td>
              <td>{[c.source_role, c.source_card].filter(Boolean).join(" ")}</td>
              <td>{[c.target_role, c.target_card].filter(Boolean).join(" ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** The "draw separately" switch for connectors of one type joining the same pair on a diagram. */
export function SeparateToggle({ diagram, pair }: { diagram: string; pair: string }) {
  const on = useSeparate((s) => (s.byDiagram[diagram] ?? []).includes(pair));
  const toggle = useSeparate((s) => s.toggle);
  return (
    <label className="toggle">
      <input type="checkbox" checked={on} onChange={() => toggle(diagram, pair)} />
      Draw separately on this diagram (with role labels)
    </label>
  );
}
