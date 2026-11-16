import type { Details } from "../../api/client";
import type { Selection } from "../../state";
import {
  cardText,
  Field,
  FieldError,
  NotesBox,
  StereotypeChips,
  sameCard,
  Tags,
  TextField,
  useAction,
  useAuthor,
  useOp,
} from "../fields";
import {
  DeleteFromModel,
  focusOf,
  ItemLink,
  lastName,
  type Run,
  SeparateToggle,
  text,
} from "./shared";

/** A connector end's multiplicity: the attribute parser and messages; sent as EA's card text. */
function CardField({
  label,
  value,
  save,
}: {
  label: string;
  value: string;
  save: (card: string) => Promise<unknown>;
}) {
  return (
    <TextField
      label={label}
      value={value}
      validate={(t) => {
        const c = cardText(t);
        return "error" in c ? c.error : null;
      }}
      same={(t) => sameCard(t, value)}
      save={(t) => {
        const c = cardText(t);
        return "error" in c ? Promise.reject(new Error(c.error)) : save(c.card);
      }}
    />
  );
}

/**
 * "Create attribute": the attribute this association stands for, on its source (eaedit `add_attribute_for`: named
 * after the target role, else the target in lowerCamel; typed by the target; the role set to its name). One op.
 */
function CreateAttribute({ conn, run }: { conn: string; run: Run }) {
  const author = useAuthor();
  const action = useAction();
  if (!author) return null;
  return (
    <>
      {" "}
      <button
        type="button"
        className="link"
        onClick={() => void action.run(() => run("add_attribute_for", { conn }))}
      >
        Create attribute
      </button>
      <FieldError error={action.error} />
    </>
  );
}

export function Connector({ d, sel }: { d: Details; sel: Selection }) {
  const run = useOp(focusOf(d));
  const f = d.fields;
  const update = (field: string) => (value: string) =>
    run("update_connector", { conn: d.guid, [field]: value });
  const source = lastName(f.source);
  const target = lastName(f.target);
  return (
    <>
      <div className="ptitle">
        <b>{d.type}</b>
        <TextField
          label="Name"
          className="title"
          value={d.name}
          placeholder="(no name)"
          save={update("name")}
        />
      </div>
      {sel.diagram && sel.pair && <SeparateToggle diagram={sel.diagram} pair={sel.pair} />}
      <Field label="Source">
        <ItemLink guid={d.refs.source} kind="element">
          {source}
        </ItemLink>
      </Field>
      <Field label="Target">
        <ItemLink guid={d.refs.target} kind="element">
          {target}
        </ItemLink>
      </Field>
      <Field label="Target role">
        <TextField label="Target role" value={text(f.target_role)} save={update("target_role")} />
      </Field>
      <Field label="Target mult.">
        <CardField
          label="Target multiplicity"
          value={text(f.target_card)}
          save={update("target_card")}
        />
      </Field>
      <Field label="Source role">
        <TextField label="Source role" value={text(f.source_role)} save={update("source_role")} />
      </Field>
      <Field label="Source mult.">
        <CardField
          label="Source multiplicity"
          value={text(f.source_card)}
          save={update("source_card")}
        />
      </Field>
      <Field label="Direction">
        <span>{text(f.direction) || "-"}</span>
      </Field>
      <Field label="Attribute">
        {d.refs.attribute ? (
          <span>
            matches attribute{" "}
            <ItemLink guid={d.refs.attribute} kind="attribute">
              {source}.{text(f.target_role)}
            </ItemLink>
          </span>
        ) : (
          <span>
            <span className="muted">no matching attribute</span>
            {d.type === "Association" && <CreateAttribute conn={d.guid} run={run} />}
          </span>
        )}
      </Field>
      <Field label="Stereotypes">
        <StereotypeChips target={d.guid} names={d.stereotypes} metaclass={d.type} run={run} />
      </Field>
      <NotesBox label="Connector notes" value={d.notes} save={update("notes")} />
      <Tags target={d.guid} tags={d.tags} stereotypes={d.stereotypes} run={run} />
      <DeleteFromModel
        kind="connector"
        guid={d.guid}
        what={`the ${d.type ?? "connector"} ${source} → ${target}${f.target_role ? ` (role ${text(f.target_role)})` : ""}`}
        run={run}
      />
    </>
  );
}
