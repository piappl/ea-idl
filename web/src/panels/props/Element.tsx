import { useQuery } from "@tanstack/react-query";
import { type Details, type DiagramView, getDiagram } from "../../api/client";
import { useUi } from "../../state";
import {
  Field,
  FieldError,
  NotesBox,
  Section,
  SelectField,
  StereotypeChips,
  Tags,
  TextField,
  useAction,
  useOp,
} from "../fields";
import { KindIcon } from "../KindIcon";
import { AttributeGrid } from "./AttributeGrid";
import { GeneratedIdl } from "./Idl";
import { Connectors, DeleteFromModel, focusOf, ItemLink, ShownOn, text } from "./shared";

/** The one op a kind choice sends: a replace when the element has a kind, else an add; null for no change. */
export function kindChange(
  d: Details,
  next: string,
): { op: string; args: Record<string, unknown> } | null {
  if (!next || next === d.idl_kind) return null;
  return d.idl_kind
    ? { op: "replace_stereotype", args: { target: d.guid, old: d.idl_kind, new: next } }
    : { op: "add_stereotype", args: { target: d.guid, name: next } };
}

/** The IDL kind select; the kinds and the stereotype names to send come from the server (`kind_options`). */
function KindSelect({
  d,
  run,
}: {
  d: Details;
  run: (op: string, a: Record<string, unknown>) => Promise<unknown>;
}) {
  const options = [
    ...(d.idl_kind ? [] : [{ value: "", label: "— (no IDL kind)" }]),
    ...d.kind_options.map((o) => ({ value: o.stereotype, label: o.label })),
  ];
  return (
    <SelectField
      label="IDL kind"
      value={d.idl_kind ?? ""}
      options={options}
      save={async (next) => {
        const change = kindChange(d, next);
        if (change) await run(change.op, change.args);
      }}
    />
  );
}

/** Elements joined to this one by connectors that the open diagram does not show; "Show" places one there. */
function RelatedOffDiagram({ d }: { d: Details }) {
  const model = useUi((s) => s.model);
  const diagram = useUi((s) => s.selection?.diagram ?? s.activeDiagram);
  const author = useUi((s) => s.author);
  const { data: view } = useQuery({
    queryKey: ["diagram", model, diagram],
    queryFn: ({ signal }) => getDiagram(model as string, diagram as string, signal),
    enabled: model !== null && diagram !== null,
  });
  if (!view?.objects.some((o) => o.element === d.guid)) return null;
  const shown = new Set(view.objects.map((o) => o.element));
  const rows = d.related.filter((r) => !shown.has(r.guid));
  if (rows.length === 0) return null;
  return (
    <div className="related-off">
      <Section title="Related, not on this diagram" />
      {rows.map((r) => (
        <div key={r.guid} className="rel">
          <KindIcon icon={r.icon} />
          <ItemLink guid={r.guid} kind="element">
            {r.name}
          </ItemLink>
          <span className="muted">
            {r.connectors} connector{r.connectors > 1 ? "s" : ""} · {r.package}
          </span>
          {author && view.editable && view.packages.length > 0 && (
            <ShowOnDiagram view={view} element={r.guid} />
          )}
        </div>
      ))}
    </div>
  );
}

/** "Show": the element placed on the diagram where eaedit finds room (one `place`, no rect). */
function ShowOnDiagram({ view, element }: { view: DiagramView; element: string }) {
  const run = useOp(view.packages);
  const action = useAction();
  return (
    <>
      <button
        type="button"
        className="rel-show"
        onClick={() => void action.run(() => run("place", { diagram: view.guid, element }))}
      >
        Show
      </button>
      <FieldError error={action.error} />
    </>
  );
}

export function Element({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const idl = d.kind_options.length > 0;
  const update = (field: string) => (value: string) =>
    run("update_element", { el: d.guid, [field]: value });
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} />
        <TextField label="Name" className="title" value={d.name} save={update("name")} />
      </div>
      <NotesBox value={d.notes} save={update("notes")} />
      {idl && (
        <Field label="Kind">
          <KindSelect d={d} run={run} />
        </Field>
      )}
      <Field label="Type">
        <span>{d.type}</span>
      </Field>
      <Field label="Stereotypes">
        <StereotypeChips target={d.guid} names={d.stereotypes} metaclass={d.type} run={run} />
      </Field>
      <Field label="Package">
        <ItemLink guid={d.refs.package} kind="package">
          {d.package}
        </ItemLink>
      </Field>
      <ShownOn d={d} />
      <Field label="Alias">
        <TextField label="Alias" value={text(d.fields.alias)} save={update("alias")} />
      </Field>
      <AttributeGrid d={d} run={run} />
      <Connectors rows={d.connectors} self={d.guid} />
      <RelatedOffDiagram d={d} />
      <Section title="Used by" />
      <div>
        {d.used_by.length === 0 ? (
          <span className="muted">nothing</span>
        ) : (
          d.used_by.map((u, i) => (
            <span key={u.guid}>
              {i > 0 && ", "}
              <ItemLink guid={u.guid} kind="element">
                {u.name}
              </ItemLink>
            </span>
          ))
        )}
      </div>
      <Tags target={d.guid} tags={d.tags} stereotypes={d.stereotypes} run={run} />
      <GeneratedIdl guid={d.guid} />
      <DeleteFromModel kind="element" guid={d.guid} what={d.name || "this element"} run={run} />
    </>
  );
}
