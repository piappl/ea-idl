import type { Details } from "../../api/client";
import { Field, NotesBox, TextField, useOp } from "../fields";
import { KindIcon } from "../KindIcon";
import { focusOf, ItemLink, text } from "./shared";

export function Diagram({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const f = d.fields;
  const update = (field: string) => (value: string) =>
    run("update_diagram", { diagram: d.guid, [field]: value });
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} />
        <TextField label="Name" className="title" value={d.name} save={update("name")} />
      </div>
      <NotesBox label="Diagram notes" value={d.notes} save={update("notes")} />
      <Field label="Package">
        <ItemLink guid={d.refs.package} kind="package">
          {d.package}
        </ItemLink>
      </Field>
      <Field label="Type">
        <span>
          {d.type}
          {d.stereotypes.map((s) => (
            <span key={s} className="chip st">
              «{s}»
            </span>
          ))}
        </span>
      </Field>
      <Field label="Shows">
        <span>{text(f.objects) || "0"} objects</span>
      </Field>
      <Field label="Page">
        <span>
          {text(f.page_width)} x {text(f.page_height)}
        </span>
      </Field>
    </>
  );
}
