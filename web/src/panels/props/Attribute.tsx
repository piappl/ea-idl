import { useState } from "react";
import type { Details } from "../../api/client";
import { useUi } from "../../state";
import {
  Confirm,
  Field,
  FieldError,
  multiplicityField,
  NotesBox,
  retype,
  StereotypeChips,
  Tags,
  TextField,
  useAction,
  useCatalogue,
  useOp,
  usePreview,
} from "../fields";
import { KindIcon } from "../KindIcon";
import { LinkMarker } from "../LinkMarker";
import { GeneratedIdl } from "./Idl";
import { focusOf, ItemLink, lastName, ShownOn, text } from "./shared";

export const TYPES_LIST = "ea-type-options";

/** The type datalist: each classifier by name, or by qualified name where names repeat; then primitives. */
export function TypeOptions() {
  const { data: cat } = useCatalogue();
  const types = cat?.types ?? [];
  const count = new Map<string, number>();
  for (const t of types) count.set(t.name, (count.get(t.name) ?? 0) + 1);
  const values = types.map((t) =>
    (count.get(t.name) ?? 0) > 1 && t.qualified_name ? t.qualified_name : t.name,
  );
  return (
    <datalist id={TYPES_LIST}>
      {[...new Set(values)].map((v) => (
        <option key={v} value={v} />
      ))}
    </datalist>
  );
}

type Op = { op: string; args: Record<string, unknown> };

/** The delete confirmation: a linked attribute asks about its association (OK deletes both, the second choice keeps
 * it); anything else just asks. */
export function deleteChoices(d: Pick<Details, "guid" | "name" | "type" | "link">): {
  message: string;
  choices: { label: string; op: Op }[];
} {
  const del = (keep: boolean): Op => ({
    op: "delete_attribute",
    args: { attr: d.guid, keep_association: keep },
  });
  if (d.link === "linked") {
    return {
      message: `Delete attribute ${d.name}? Also delete its association to ${d.type}?`,
      choices: [
        { label: "OK", op: del(false) },
        { label: "Keep association", op: del(true) },
      ],
    };
  }
  return {
    message: `Delete ${d.link == null ? "literal" : "attribute"} ${d.name}?`,
    choices: [{ label: "OK", op: del(false) }],
  };
}

export function Attribute({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const preview = usePreview(focusOf(d));
  const select = useUi((s) => s.select);
  const author = useUi((s) => s.author);
  const action = useAction();
  const [confirming, setConfirming] = useState(false);
  const f = d.fields;
  const literal = d.link == null;
  const owner = lastName(f.owner);
  const update = (fields: Record<string, unknown>) =>
    run("update_attribute", { attr: d.guid, ...fields });
  const remove = async (op: Op) => {
    setConfirming(false);
    const ok = await action.run(() => run(op.op, op.args));
    if (ok && d.refs.owner) select({ guid: d.refs.owner, kind: "element" });
  };
  const linked = d.link === "linked";
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} />
        <span className="owner-prefix">{owner}.</span>
        <TextField
          label="Name"
          className="title"
          value={d.name}
          save={(name) => update({ name })}
        />
      </div>
      <NotesBox label="Attribute notes" value={d.notes} save={(notes) => update({ notes })} />
      {!literal && (
        <>
          <TypeOptions />
          <Field label="Type">
            <TextField
              label="Type"
              value={d.type}
              list={TYPES_LIST}
              className={d.link === "unknown" ? "bad" : undefined}
              save={(t) => retype(d, t, (args) => preview("update_attribute", args), update)}
            />
          </Field>
          <Field label="Multiplicity">
            <TextField
              label="Multiplicity"
              placeholder="1"
              {...multiplicityField(f.lower, f.upper, update)}
            />
          </Field>
          <Field label="Association">
            <span className="assoc">
              <LinkMarker link={d.link} />{" "}
              {linked ? (
                <>
                  to {d.type} (role {d.name}){" "}
                  {author && (
                    <button
                      type="button"
                      className="small"
                      onClick={() => action.run(() => run("unlink_attribute", { attr: d.guid }))}
                    >
                      Remove
                    </button>
                  )}
                </>
              ) : d.link === "unlinked" ? (
                <>
                  <span className="warn">none</span>{" "}
                  {author && (
                    <button
                      type="button"
                      className="small"
                      onClick={() => action.run(() => run("link_attribute", { attr: d.guid }))}
                    >
                      Add association to {d.type}
                    </button>
                  )}
                </>
              ) : d.link === "unknown" ? (
                <span className="unknown">unknown type</span>
              ) : (
                <span className="muted">— primitive</span>
              )}
            </span>
          </Field>
          <Field label="Type link">
            {d.refs.classifier ? (
              <span className="muted">
                resolved to class{" "}
                <ItemLink guid={d.refs.classifier} kind="element">
                  {lastName(f.classifier) || d.type}
                </ItemLink>
              </span>
            ) : d.refs.type ? (
              <span>
                <span className="muted">name only</span>{" "}
                {author && (
                  <button
                    type="button"
                    className="small"
                    title="Type the attribute by the element itself (sets its classifier)"
                    onClick={() => action.run(() => update({ type: d.refs.type }))}
                  >
                    Link type
                  </button>
                )}
              </span>
            ) : (
              <span className="muted">—</span>
            )}
          </Field>
          <Field label="Default">
            <TextField
              label="Default"
              value={text(f.default)}
              save={(v) => update({ default: v })}
            />
          </Field>
        </>
      )}
      <Field label="Owner">
        <ItemLink guid={d.refs.owner} kind="element">
          {owner}
        </ItemLink>
      </Field>
      <ShownOn d={d} />
      <Field label="Stereotypes">
        <StereotypeChips target={d.guid} names={d.stereotypes} metaclass="Attribute" run={run} />
      </Field>
      <Tags target={d.guid} tags={d.tags} stereotypes={d.stereotypes} run={run} />
      <GeneratedIdl guid={d.guid} />
      {author && (
        <div className="actions">
          <button type="button" onClick={() => setConfirming(true)}>
            Delete {literal ? "literal" : "attribute"}
          </button>
        </div>
      )}
      {confirming &&
        (() => {
          const c = deleteChoices(d);
          return (
            <Confirm
              message={c.message}
              choices={c.choices.map((x, i) => ({
                label: x.label,
                primary: i === 0,
                act: () => remove(x.op),
              }))}
              onCancel={() => setConfirming(false)}
            />
          );
        })()}
      <FieldError error={action.error} />
    </>
  );
}
