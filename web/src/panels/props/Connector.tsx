import type { Details } from "../../api/client";
import type { Selection } from "../../state";
import {
  cardText,
  Field,
  FieldError,
  NotesBox,
  SelectField,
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
  ShownOn,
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

/**
 * A connector end: its element, and, when the end is linked to one of that element's attributes (EA's "Link to
 * Element Feature"), the attribute after a dot (`Class.attribute`); each part selects its item.
 */
export function ConnectorEnd({ d, end }: { d: Details; end: "source" | "target" }) {
  const feature = d.refs[`${end}_feature`];
  return (
    <span>
      <ItemLink guid={d.refs[end]} kind="element">
        {lastName(d.fields[end])}
      </ItemLink>
      {feature && (
        <>
          .
          <ItemLink guid={feature} kind="attribute">
            {text(d.fields[`${end}_feature`])}
          </ItemLink>
        </>
      )}
    </span>
  );
}

/** Why a message argument field refuses `text`: EA separates the message's fields with ';'. */
export const noSemicolon = (t: string) => (t.includes(";") ? "cannot hold ';'" : null);

/**
 * A sequence message's operation (eaedit `set_message_operation`): those of its target lifeline's classifier, from
 * the server; once bound, its arguments and assign-to (`set_message_arguments`). Unbinding is not offered. Bound to
 * an operation that is gone (or no longer its target's), it says so and its arguments wait until it is bound again.
 * Nothing on an XMI export (`operation_state` null): binding is not offered there.
 */
export function MessageOperation({ d, run }: { d: Details; run: Run }) {
  const state = d.operation_state;
  if (!state) return null;
  const bound = d.refs.operation ?? "";
  const options = (d.operation_options ?? []).map((o) => ({ value: o.value, label: o.label }));
  if (state === "unbound" && options.length === 0)
    return (
      <Field label="Operation">
        <span className="muted">the target lifeline has no classifier with operations</span>
      </Field>
    );
  const choices = [
    ...(bound ? [] : [{ value: "", label: "— (not bound)" }]),
    // the bound one is always a choice, so the select shows it (and picking another one fires a change)
    ...(bound && !options.some((o) => o.value === bound)
      ? [{ value: bound, label: `${d.name ?? bound} (not offered)` }]
      : []),
    ...options,
  ];
  const missing = state === "missing";
  const args = (field: "arguments" | "assign_to") => (value: string) =>
    run("set_message_arguments", { message: d.guid, [field]: value });
  return (
    <>
      <Field label="Operation">
        <SelectField
          label="Operation"
          value={bound}
          options={choices}
          save={async (next) => {
            if (next && next !== bound)
              await run("set_message_operation", { message: d.guid, operation: next });
          }}
        />
      </Field>
      {missing && <FieldError error="bound to a missing operation: pick one to bind it again" />}
      {bound && (
        <>
          <Field label="Arguments">
            <TextField
              label="Arguments"
              value={text(d.fields.arguments)}
              validate={noSemicolon}
              readOnly={missing}
              save={args("arguments")}
            />
          </Field>
          <Field label="Assign to">
            <TextField
              label="Assign to"
              value={text(d.fields.assign_to)}
              validate={noSemicolon}
              readOnly={missing}
              save={args("assign_to")}
            />
          </Field>
        </>
      )}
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
        <ConnectorEnd d={d} end="source" />
      </Field>
      <Field label="Target">
        <ConnectorEnd d={d} end="target" />
      </Field>
      <ShownOn d={d} />
      {d.type === "Sequence" && <MessageOperation d={d} run={run} />}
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
