import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { type Details, getItem, type TreeNode } from "../api/client";
import { useUi } from "../state";
import { LinkMarker } from "./LinkMarker";

type Attr = Details["attributes"][number];

const mult = (lower: unknown, upper: unknown) =>
  lower == null && upper == null ? "" : `${lower ?? ""}..${upper ?? ""}`;

const text = (v: unknown) => (v == null || v === "" ? "" : String(v));

function Notes({ notes }: { notes: string | null }) {
  return notes ? <div className="notes">{notes}</div> : null;
}

function Chips({ names }: { names: string[] }) {
  return names.length === 0 ? (
    <span className="muted">none</span>
  ) : (
    <>
      {names.map((s) => (
        <span key={s} className="chip">
          {s}
        </span>
      ))}{" "}
    </>
  );
}

function Fields({ rows }: { rows: [string, ReactNode][] }) {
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

function Tags({ tags }: { tags: Details["tags"] }) {
  const entries = Object.entries(tags);
  if (entries.length === 0) return null;
  return (
    <>
      <h2>Tags</h2>
      <Fields rows={entries.map(([k, v]) => [k, text(v)])} />
    </>
  );
}

function TypeText({ type, link }: { type: string | null; link: Attr["link"] | null | undefined }) {
  return <span className={link === "unknown" ? "unknown" : undefined}>{type ?? ""}</span>;
}

function AttributeTable({ rows }: { rows: Attr[] }) {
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
            onClick={() => select({ guid: a.guid, kind: "attribute" })}
          >
            <td>
              <LinkMarker link={a.link} />
            </td>
            <td>{a.name}</td>
            <td>
              <TypeText type={a.type} link={a.link} />
            </td>
            <td>{mult(a.lower, a.upper)}</td>
            <td className="muted">{a.notes ? "¶" : ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Connectors({ rows }: { rows: Details["connectors"] }) {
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
              onClick={() => select({ guid: c.guid, kind: "connector" })}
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

function Body({ d, link }: { d: Details; link: TreeNode["link"] }) {
  const f = d.fields;
  switch (d.kind) {
    case "element":
      return (
        <>
          <Notes notes={d.notes} />
          <Fields
            rows={[
              ["Kind", d.type],
              ["Stereotypes", <Chips key="s" names={d.stereotypes} />],
              ["Package", d.package],
            ]}
          />
          <h2>{d.literals.length > 0 ? "Literals" : "Attributes"}</h2>
          {d.literals.length > 0 ? (
            <ul style={{ margin: 0, paddingLeft: 16 }}>
              {d.literals.map((l, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: literal names may repeat
                <li key={`${l}-${i}`}>{l}</li>
              ))}
            </ul>
          ) : (
            <AttributeTable rows={d.attributes} />
          )}
          <Tags tags={d.tags} />
          <Connectors rows={d.connectors} />
        </>
      );
    case "attribute":
      return (
        <>
          <Notes notes={d.notes} />
          <Fields
            rows={[
              ["Owner", text(f.owner)],
              [
                "Type",
                <span key="t">
                  <LinkMarker link={link} />
                  <TypeText type={d.type} link={link} />
                </span>,
              ],
              ["Multiplicity", mult(f.lower, f.upper)],
              ["Default", text(f.default)],
              ["Stereotypes", <Chips key="s" names={d.stereotypes} />],
            ]}
          />
          <Tags tags={d.tags} />
        </>
      );
    case "package":
      return (
        <>
          <Notes notes={d.notes} />
          <Fields
            rows={[
              ["Path", d.qualified_name],
              ["Stereotypes", <Chips key="s" names={d.stereotypes} />],
              ["Parent", d.package],
            ]}
          />
          <Tags tags={d.tags} />
        </>
      );
    case "diagram":
      return (
        <>
          <Notes notes={d.notes} />
          <Fields
            rows={[
              ["Package", d.package],
              ["Type", d.type],
              ["Stereotypes", <Chips key="s" names={d.stereotypes} />],
              ["Page", `${text(f.page_width)} x ${text(f.page_height)}`],
            ]}
          />
        </>
      );
    case "connector":
      return (
        <>
          <Notes notes={d.notes} />
          <Fields
            rows={[
              ["Type", d.type],
              ["Stereotypes", <Chips key="s" names={d.stereotypes} />],
              ["Source", text(f.source)],
              ["Target", text(f.target)],
              ["Source role", text(f.source_role)],
              ["Target role", text(f.target_role)],
              ["Source mult.", text(f.source_card)],
              ["Target mult.", text(f.target_card)],
              ["Direction", text(f.direction)],
            ]}
          />
          <Tags tags={d.tags} />
        </>
      );
    default:
      return <Notes notes={d.notes} />;
  }
}

export function Properties() {
  const model = useUi((s) => s.model);
  const selection = useUi((s) => s.selection);
  const queryClient = useQueryClient();
  const { data, error, isPending } = useQuery({
    queryKey: ["item", model, selection?.guid],
    queryFn: ({ signal }) => getItem(model as string, (selection as { guid: string }).guid, signal),
    enabled: model !== null && selection !== null,
  });

  if (!selection) return <div className="panel pad muted">Select an item in the tree.</div>;
  if (error) return <div className="panel error">{String(error)}</div>;
  if (isPending || !data) return <div className="panel pad muted">Loading...</div>;

  // Details carries no link state; the loaded tree node of the attribute does.
  let link: TreeNode["link"] = null;
  if (data.kind === "attribute") {
    for (const [, nodes] of queryClient.getQueriesData<TreeNode[]>({ queryKey: ["tree", model] })) {
      const hit = nodes?.find((n) => n.guid === data.guid);
      if (hit) {
        link = hit.link;
        break;
      }
    }
  }

  return (
    <div className="panel props pad">
      <h1>{data.name ?? "(unnamed)"}</h1>
      <Body d={data} link={link} />
    </div>
  );
}
