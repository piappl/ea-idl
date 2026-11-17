import { type ReactNode, useState } from "react";
import type { Details } from "../../api/client";
import { deleteFromModel } from "../../diagram/edit";
import { toggleSeparate, useViewSettings } from "../../diagram/viewSettings";
import { useUi } from "../../state";
import { Confirm, FieldError, useAction } from "../fields";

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

/** One end of a connector in an element's list: the element (a link, unless it is this one), its role and multiplicity. */
function ConnectorRowEnd({
  guid,
  name,
  role,
  card,
  self,
}: {
  guid: string;
  name: string | null | undefined;
  role: string | null | undefined;
  card: string | null | undefined;
  self: string;
}) {
  const select = useUi((s) => s.select);
  const label = name || "(unnamed)";
  return (
    <>
      {guid && guid !== self ? (
        <button
          type="button"
          className="link"
          onClick={(e) => {
            e.stopPropagation();
            select({ guid, kind: "element" });
          }}
        >
          {label}
        </button>
      ) : (
        <span className="muted">{label}</span>
      )}
      {role && <> {role}</>}
      {card && <span className="muted"> {card}</span>}
    </>
  );
}

/** An element's connectors: what each joins (the class at each end, with role and multiplicity); a row opens it. */
export function Connectors({ rows, self }: { rows: Details["connectors"]; self: string }) {
  const select = useUi((s) => s.select);
  if (rows.length === 0) return null;
  const named = rows.some((c) => c.name);
  return (
    <>
      <h2>Connectors</h2>
      <table>
        <thead>
          <tr>
            <th>Type</th>
            {named && <th>Name</th>}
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
              {named && <td>{c.name}</td>}
              <td>
                <ConnectorRowEnd
                  guid={c.source}
                  name={c.source_name}
                  role={c.source_role}
                  card={c.source_card}
                  self={self}
                />
              </td>
              <td>
                <ConnectorRowEnd
                  guid={c.target}
                  name={c.target_name}
                  role={c.target_role}
                  card={c.target_card}
                  self={self}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** The "draw separately" switch for connectors of one type joining the same pair on a diagram. */
export function SeparateToggle({ diagram, pair }: { diagram: string; pair: string }) {
  const { settings, save } = useViewSettings(diagram);
  return (
    <label className="toggle">
      <input
        type="checkbox"
        checked={settings.separate.includes(pair)}
        onChange={() => void save((v) => toggleSeparate(v, pair))}
      />
      Draw separately on this diagram (with role labels)
    </label>
  );
}

/** "Delete from model…": confirmed, then the element or connector is gone from the model and every diagram. */
export function DeleteFromModel({
  kind,
  guid,
  what,
  run,
}: {
  kind: "element" | "connector";
  guid: string;
  what: string;
  run: Run;
}) {
  const select = useUi((s) => s.select);
  const author = useUi((s) => s.author);
  const action = useAction();
  const [confirming, setConfirming] = useState(false);
  const planned = deleteFromModel(kind, guid, what);
  const remove = async () => {
    setConfirming(false);
    if (await action.run(() => run(planned.op, planned.args))) select(null);
  };
  if (!author) return null;
  return (
    <>
      <div className="actions">
        <button type="button" onClick={() => setConfirming(true)}>
          Delete from model…
        </button>
      </div>
      {confirming && (
        <Confirm
          message={planned.message}
          choices={[{ label: "Delete", primary: true, act: remove }]}
          onCancel={() => setConfirming(false)}
        />
      )}
      <FieldError error={action.error} />
    </>
  );
}
