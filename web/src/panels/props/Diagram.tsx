import type { Details } from "../../api/client";
import { useViewSettings } from "../../diagram/viewSettings";
import { Field, NotesBox, TextField, useOp } from "../fields";
import { KindIcon } from "../KindIcon";
import { focusOf, ItemLink, text } from "./shared";

export function Diagram({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const f = d.fields;
  const view = useViewSettings(d.guid);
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
      <label className="toggle">
        <input
          type="checkbox"
          checked={view.settings.notes_on_shapes}
          onChange={(e) => {
            const on = e.currentTarget.checked;
            void view.save((v) => ({ ...v, notes_on_shapes: on }));
          }}
        />
        Show element notes on shapes
      </label>
      <div className="muted footnote">
        EA shows notes only on shapes set to show them; this is a view option of this UI.
      </div>
      <Field label="Page">
        <span>
          {text(f.page_width)} x {text(f.page_height)}
        </span>
      </Field>
    </>
  );
}
