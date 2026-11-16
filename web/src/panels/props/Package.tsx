import { useQuery } from "@tanstack/react-query";
import { type Details, getTree } from "../../api/client";
import { useUi } from "../../state";
import { Field, NotesBox, StereotypeChips, Tags, TextField, useOp } from "../fields";
import { KindIcon } from "../KindIcon";
import { focusOf, ItemLink } from "./shared";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** What the package holds directly, from the tree's own query. */
function Contents({ guid }: { guid: string }) {
  const model = useUi((s) => s.model);
  const { data } = useQuery({
    queryKey: ["tree", model, guid],
    queryFn: ({ signal }) => getTree(model as string, guid, signal),
    enabled: model !== null,
  });
  if (!data) return <span className="muted">…</span>;
  const n = (kind: string) => data.filter((c) => c.kind === kind).length;
  return (
    <span>
      {plural(n("package"), "package")}, {plural(n("element"), "element")},{" "}
      {plural(n("diagram"), "diagram")}
    </span>
  );
}

export function Package({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  const update = (field: string) => (value: string) =>
    run("update_package", { pkg: d.guid, [field]: value });
  // A root package (the model itself) has no element twin: no stereotypes or tags to edit there.
  const root = !d.refs.package;
  const openText = useUi((s) => s.openText);
  const author = useUi((s) => s.author);
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} />
        <TextField label="Name" className="title" value={d.name} save={update("name")} />
      </div>
      <NotesBox label="Package notes" value={d.notes} save={update("notes")} />
      <Field label="Path">
        <span>{d.qualified_name}</span>
      </Field>
      {d.package && (
        <Field label="Parent">
          <ItemLink guid={d.refs.package} kind="package">
            {d.package}
          </ItemLink>
        </Field>
      )}
      <Field label="Stereotype">
        <StereotypeChips
          target={d.guid}
          names={d.stereotypes}
          metaclass="Package"
          run={run}
          readOnly={root}
        />
      </Field>
      <Field label="Contents">
        <Contents guid={d.guid} />
      </Field>
      <Field label="Text">
        <button
          type="button"
          className="small"
          title={
            author ? "Edit the package's classes as text" : "Show the package's classes as text"
          }
          onClick={() => openText("package", d.guid)}
        >
          Open package text
        </button>
      </Field>
      {!root && <Tags target={d.guid} tags={d.tags} stereotypes={d.stereotypes} run={run} />}
    </>
  );
}
