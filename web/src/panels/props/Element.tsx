import { useQuery } from "@tanstack/react-query";
import { type Details, getDiagram, getModels } from "../../api/client";
import { useUi } from "../../state";
import {
  Field,
  NotesBox,
  Section,
  SelectField,
  StereotypeChips,
  shortName,
  stereotypeArg,
  Tags,
  TextField,
  useCatalogue,
  useOp,
} from "../fields";
import { KindIcon } from "../KindIcon";
import { AttributeTable, Connectors, focusOf, ItemLink, text } from "./shared";

/** IDL kind keyword → the stereotype that makes an element that kind. */
export const IDL_KINDS: [string, string][] = [
  ["struct", "idlStruct"],
  ["union", "idlUnion"],
  ["enum", "idlEnum"],
  ["typedef", "idlTypedef"],
  ["map", "idlMap"],
];
const IDL_NAMES = new Set(IDL_KINDS.map(([, s]) => s));

/** The element's IDL kind stereotype, as eaedit lists it (`IDL::idlStruct` or `idlStruct`). */
export const idlKindOf = (stereotypes: string[]) =>
  stereotypes.find((s) => IDL_NAMES.has(shortName(s))) ?? null;

/** The IDL layer is on with an attached eaidl config, or when the element already carries an IDL kind. */
function useIdlActive(d: Details) {
  const model = useUi((s) => s.model);
  const { data } = useQuery({ queryKey: ["models"], queryFn: ({ signal }) => getModels(signal) });
  const layers = data?.find((m) => m.name === model)?.layers ?? [];
  return layers.includes("IDL") || idlKindOf(d.stereotypes) !== null;
}

function KindSelect({
  d,
  run,
}: {
  d: Details;
  run: (op: string, a: Record<string, unknown>) => Promise<unknown>;
}) {
  const { data: cat } = useCatalogue();
  const current = idlKindOf(d.stereotypes);
  // The catalogue's entry for a kind when it has one (IDL profile preferred), else the IDL profile's name.
  const arg = (name: string) => {
    const all = (cat?.stereotypes ?? []).filter((s) => s.name === name);
    const entry = all.find((s) => s.fqname === `IDL::${name}`) ?? all[0];
    return entry ? stereotypeArg(entry) : `IDL::${name}`;
  };
  const options = [
    ...(current ? [] : [{ value: "", label: "— (no IDL kind)" }]),
    ...IDL_KINDS.map(([kw, s]) => ({ value: s, label: `${kw}  «${s}»` })),
  ];
  return (
    <SelectField
      label="IDL kind"
      value={current ? shortName(current) : ""}
      options={options}
      save={async (next) => {
        if (current) await run("remove_stereotype", { target: d.guid, name: current });
        if (next) await run("add_stereotype", { target: d.guid, name: arg(next) });
      }}
    />
  );
}

/** Elements joined to this one by connectors that the open diagram does not show (read-only for now). */
function RelatedOffDiagram({ d }: { d: Details }) {
  const model = useUi((s) => s.model);
  const diagram = useUi((s) => s.selection?.diagram ?? s.activeDiagram);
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
    <>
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
        </div>
      ))}
    </>
  );
}

export function Element({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const idl = useIdlActive(d);
  const update = (field: string) => (value: string) =>
    run("update_element", { el: d.guid, [field]: value });
  const isEnum = d.type === "Enumeration" || d.literals.length > 0;
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} />
        <TextField label="Name" className="title" value={d.name} save={update("name")} />
      </div>
      <NotesBox value={d.notes} save={update("notes")} />
      <Field label="Kind">{idl ? <KindSelect d={d} run={run} /> : <span>{d.type}</span>}</Field>
      <Field label="Stereotypes">
        <StereotypeChips target={d.guid} names={d.stereotypes} metaclass={d.type} run={run} />
      </Field>
      <Field label="Package">
        <ItemLink guid={d.refs.package} kind="package">
          {d.package}
        </ItemLink>
      </Field>
      <Field label="Alias">
        <TextField label="Alias" value={text(d.fields.alias)} save={update("alias")} />
      </Field>
      <h2>{isEnum ? "Literals" : "Attributes"}</h2>
      {isEnum ? (
        <ul style={{ margin: 0, paddingLeft: 16 }}>
          {d.literals.map((l, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: literal names may repeat
            <li key={`${l}-${i}`}>{l}</li>
          ))}
        </ul>
      ) : (
        <AttributeTable rows={d.attributes} />
      )}
      <Tags target={d.guid} tags={d.tags} stereotypes={d.stereotypes} run={run} />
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
      <Connectors rows={d.connectors} />
    </>
  );
}
