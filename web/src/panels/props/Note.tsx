import type { Details } from "../../api/client";
import { NotesBox, useOp } from "../fields";
import { KindIcon } from "../KindIcon";
import { focusOf } from "./shared";

/** A diagram note: its text is all there is to edit. */
export function Note({ d }: { d: Details }) {
  const run = useOp(focusOf(d));
  return (
    <>
      <div className="ptitle">
        <KindIcon icon={d.icon} /> <b>Diagram note</b>
      </div>
      <NotesBox
        label="Note text"
        value={d.notes}
        save={(t) => run("set_note_text", { note: d.guid, text: t })}
      />
    </>
  );
}
