import {
  type ClipboardEvent,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import type { Details } from "../../api/client";
import type { OpOutcome } from "../../api/edit";
import { useUi } from "../../state";
import {
  Confirm,
  FieldError,
  keyAction,
  multiplicityField,
  retype,
  Section,
  useAction,
  useAuthor,
  useDraft,
  usePreview,
} from "../fields";
import { deleteChoices, TYPES_LIST, TypeOptions } from "./Attribute";
import { addAll, isRowPaste, pastedArgs, UNNAMED } from "./paste";
import { type Attr, focusOf } from "./shared";

type OpRun = (op: string, args: Record<string, unknown>) => Promise<OpOutcome>;
type Op = { op: string; args: Record<string, unknown> };
type Ask = { message: string; choices: { label: string; op: Op }[] };

/** One grid row: an attribute, or an enumeration literal (no type, multiplicity or link). */
type Row = Pick<Attr, "guid" | "name" | "notes"> &
  Partial<Pick<Attr, "type" | "lower" | "upper">> & { link: Attr["link"] | null };

const FOOTNOTE =
  "Enter moves down; Enter on the last row adds one. ¶ opens notes inline, › opens the attribute. ● = association to the type exists (click to remove), ○ = missing (click to add). Paste rows from a spreadsheet (name⇥type⇥mult⇥notes). Esc on an empty new row removes it.";

/** A row just added and not filled in yet: "(unnamed)", no type, the default multiplicity, no notes. */
export const untouched = (a: Row) =>
  a.name === UNNAMED && !a.type && !a.notes && (a.lower ?? "1") === "1" && (a.upper ?? "1") === "1";

type CellProps = {
  field: "name" | "type" | "mult";
  label: string;
  value: string;
  save: (text: string) => Promise<unknown>;
  validate?: (text: string) => string | null;
  same?: (text: string, current: string) => boolean;
  list?: string;
  bad?: string;
  placeholder?: string;
  /** After Enter: `committed` says whether the cell sent (or was still sending) a change. */
  onEnter: (committed: boolean) => void;
  /** Esc: true when the row handled it (the cell then just drops its draft). */
  onEscape?: () => boolean;
  onPasteRows: (text: string) => void;
};

/** A grid cell: commits on blur and Enter (then `onEnter`), Esc reverts; a row paste goes to `onPasteRows`. */
function Cell({
  field,
  label,
  value,
  save,
  validate,
  same,
  list,
  bad,
  placeholder,
  onEnter,
  onEscape,
  onPasteRows,
}: CellProps) {
  const author = useAuthor();
  const f = useDraft(value, save, validate, same);
  const onKeyDown = async (e: KeyboardEvent<HTMLInputElement>) => {
    const action = keyAction(e.key, { multiline: false, mod: e.ctrlKey || e.metaKey });
    if (action === "revert") {
      e.preventDefault();
      f.revert();
      onEscape?.();
    } else if (action === "commit") {
      e.preventDefault();
      const result = await f.commit();
      if (!result?.error) onEnter(result === null || result.saved);
    }
  };
  const onPaste = (e: ClipboardEvent<HTMLInputElement>) => {
    const text = e.clipboardData.getData("text/plain");
    if (!isRowPaste(text)) return;
    e.preventDefault();
    onPasteRows(text);
  };
  return (
    <td>
      <input
        data-f={field}
        aria-label={label}
        value={f.text}
        list={list}
        placeholder={placeholder}
        readOnly={!author}
        title={[f.text, bad].filter(Boolean).join(" – ")}
        className={[bad ? "bad" : "", f.draft.error ? "invalid" : ""].filter(Boolean).join(" ")}
        onChange={(e) => f.change(e.target.value)}
        onBlur={() => void f.commit()}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
      />
      <FieldError error={f.draft.error} />
    </td>
  );
}

/** A clickable marker cell; the button is skipped by Tab so Tab moves between the text cells. */
function Mark({
  className,
  title,
  label,
  onClick,
  children,
}: {
  className: string;
  title: string;
  label: string;
  onClick?: () => void;
  children?: ReactNode;
}) {
  return (
    <td className={className} title={title}>
      {onClick && (
        <button type="button" className="cell" tabIndex={-1} aria-label={label} onClick={onClick}>
          {children}
        </button>
      )}
    </td>
  );
}

function NotesRow({
  row,
  span,
  save,
}: {
  row: Row;
  span: number;
  save: (notes: string) => Promise<unknown>;
}) {
  const author = useAuthor();
  const f = useDraft(row.notes ?? "", save);
  return (
    <tr className="nrow">
      <td colSpan={span}>
        <textarea
          // biome-ignore lint/a11y/noAutofocus: ¶ opens the row to type the notes
          autoFocus
          aria-label={`Notes for ${row.name ?? ""}`}
          placeholder={`Notes for ${row.name ?? ""}`}
          readOnly={!author}
          value={f.text}
          onChange={(e) => f.change(e.target.value)}
          onBlur={() => void f.commit()}
          onKeyDown={(e) => {
            const action = keyAction(e.key, { multiline: true, mod: e.ctrlKey || e.metaKey });
            if (action === null) return;
            e.preventDefault();
            if (action === "commit") void f.commit();
            else f.revert();
          }}
        />
        <FieldError error={f.draft.error} />
      </td>
    </tr>
  );
}

function linkMark(a: Row): { className: string; title: string; mark: string } {
  if (a.link === "linked")
    return {
      className: "lk on",
      title: `linked: association to ${a.type} with role ${a.name} – click to remove`,
      mark: "●",
    };
  if (a.link === "unlinked")
    return { className: "lk miss", title: `no association to ${a.type} – click to add`, mark: "○" };
  return {
    className: "lk",
    title: a.link === "unknown" ? "unknown type" : a.type ? "primitive – no association" : "",
    mark: "",
  };
}

/**
 * The element's attributes (or an enumeration's literals) as a keyboard-first grid: every cell commits its own
 * op; Enter walks down and adds a row at the end; spreadsheet rows paste as one add per row.
 */
export function AttributeGrid({ d, run }: { d: Details; run: OpRun }) {
  const literals = d.type === "Enumeration" || d.literals.length > 0;
  const rows: Row[] = literals
    ? d.literal_rows.map((l) => ({ guid: l.guid, name: l.name, notes: l.notes, link: null }))
    : d.attributes;
  const select = useUi((s) => s.select);
  // a reviewer sees the grid, opens notes and rows, and changes nothing
  const author = useAuthor();
  const preview = usePreview(focusOf(d));
  const action = useAction();
  const [notesOpen, setNotesOpen] = useState<ReadonlySet<string>>(new Set());
  const [focusNew, setFocusNew] = useState<string | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const body = useRef<HTMLTableSectionElement>(null);
  const span = literals ? 4 : 7;

  const focusName = useCallback((guid: string) => {
    const input = body.current?.querySelector<HTMLInputElement>(
      `tr[data-guid="${CSS.escape(guid)}"] input[data-f="name"]`,
    );
    if (!input) return false;
    input.focus();
    input.select();
    return true;
  }, []);
  // A row just added shows once the details refetch: focus its name then.
  useEffect(() => {
    if (focusNew && focusName(focusNew)) setFocusNew(null);
  });

  const update = (guid: string) => (fields: Record<string, unknown>) =>
    run("update_attribute", { attr: guid, ...fields });
  const addRow = () =>
    action.run(async () => {
      const r = await run("add_attribute", { el: d.guid, name: UNNAMED });
      if (r.guid) setFocusNew(r.guid);
    });
  const pasteRows = (text: string) =>
    author &&
    action.run(async () => {
      const all = pastedArgs(text, d.guid, literals);
      await addAll(all, (args) => run("add_attribute", args));
    });
  const enter = (i: number) => (committed: boolean) => {
    if (i + 1 < rows.length) focusName(rows[i + 1].guid);
    else if (!author) return;
    // an empty new row at the end is where the next one would go: stay on it
    else if (!committed && untouched(rows[i])) focusName(rows[i].guid);
    else void addRow();
  };
  /** Esc in the name of an empty new row removes it (one op) and goes back to the row above. */
  const escapeName = (i: number) => () => {
    const a = rows[i];
    if (!author || !untouched(a)) return false;
    if (i > 0) focusName(rows[i - 1].guid);
    void action.run(() => run("delete_attribute", { attr: a.guid }));
    return true;
  };
  const unlinked = rows.filter((a) => a.link === "unlinked");
  const linkAll = () =>
    action.run(async () => {
      for (const a of unlinked) await run("link_attribute", { attr: a.guid });
    });
  const toggleLink = (a: Row) => {
    if (a.link === "unlinked") void action.run(() => run("link_attribute", { attr: a.guid }));
    else if (a.link === "linked")
      setAsk({
        message: `Remove the association ${d.name} → ${a.type} (role ${a.name})? The attribute stays.`,
        choices: [{ label: "OK", op: { op: "unlink_attribute", args: { attr: a.guid } } }],
      });
  };
  const toggleNotes = (guid: string) =>
    setNotesOpen((open) => {
      const next = new Set(open);
      if (!next.delete(guid)) next.add(guid);
      return next;
    });

  return (
    <>
      <Section
        title={
          <>
            {literals ? "Literals" : "Attributes"} <span className="badge">{rows.length}</span>
          </>
        }
      >
        {author && unlinked.length > 0 && (
          <button
            type="button"
            className="small"
            title="Create the missing associations"
            onClick={() => void linkAll()}
          >
            ● link {unlinked.length}
          </button>
        )}
        {author && (
          <button type="button" className="small" onClick={() => void addRow()}>
            + row
          </button>
        )}
      </Section>
      {!literals && <TypeOptions />}
      <table className="grid">
        <thead>
          <tr>
            <th className="name">name</th>
            {!literals && (
              <>
                <th className="type">type</th>
                <th className="mult">mult</th>
                <th className="lk" title="association to the type (role = attribute name)">
                  ●
                </th>
              </>
            )}
            <th className="n" title="notes">
              ¶
            </th>
            <th className="go" />
            <th className="x" />
          </tr>
        </thead>
        <tbody ref={body}>
          {rows.map((a, i) => {
            const save = update(a.guid);
            const link = linkMark(a);
            const name = a.name ?? "";
            return [
              <tr key={a.guid} className="arow" data-guid={a.guid} data-name={name}>
                <Cell
                  field="name"
                  label={literals ? "Literal name" : "Attribute name"}
                  value={name}
                  save={(v) => save({ name: v })}
                  onEnter={enter(i)}
                  onEscape={escapeName(i)}
                  onPasteRows={pasteRows}
                />
                {!literals && (
                  <>
                    <Cell
                      field="type"
                      label="Attribute type"
                      value={a.type ?? ""}
                      list={TYPES_LIST}
                      bad={
                        a.link === "unknown"
                          ? "unknown type – not a primitive and no class of this name"
                          : undefined
                      }
                      save={(t) => retype(a, t, (args) => preview("update_attribute", args), save)}
                      onEnter={enter(i)}
                      onPasteRows={pasteRows}
                    />
                    <Cell
                      field="mult"
                      label="Attribute multiplicity"
                      placeholder="1"
                      {...multiplicityField(a.lower, a.upper, save)}
                      onEnter={enter(i)}
                      onPasteRows={pasteRows}
                    />
                    <Mark
                      className={link.className}
                      title={link.title}
                      label={`Association of ${name}`}
                      onClick={
                        author && (a.link === "linked" || a.link === "unlinked")
                          ? () => toggleLink(a)
                          : undefined
                      }
                    >
                      {link.mark}
                    </Mark>
                  </>
                )}
                <Mark
                  className={a.notes ? "n has" : "n"}
                  title={a.notes || "add notes"}
                  label={`Notes of ${name}`}
                  onClick={() => toggleNotes(a.guid)}
                >
                  ¶
                </Mark>
                <Mark
                  className="go"
                  title={literals ? "open literal" : "open attribute"}
                  label={`Open ${name}`}
                  onClick={() => select({ guid: a.guid, kind: "attribute" })}
                >
                  ›
                </Mark>
                <Mark
                  className="x"
                  title="remove"
                  label={`Delete ${name}`}
                  onClick={
                    author ? () => setAsk(deleteChoices({ ...a, type: a.type ?? null })) : undefined
                  }
                >
                  ✕
                </Mark>
              </tr>,
              notesOpen.has(a.guid) && (
                <NotesRow
                  key={`${a.guid}-notes`}
                  row={a}
                  span={span}
                  save={(notes) => save({ notes })}
                />
              ),
            ];
          })}
        </tbody>
      </table>
      {rows.length === 0 && (
        <div className="muted">
          No {literals ? "literals" : "attributes"}
          {author ? " – “+ row” adds one" : ""}
        </div>
      )}
      {ask && (
        <Confirm
          message={ask.message}
          choices={ask.choices.map((c, i) => ({
            label: c.label,
            primary: i === 0,
            act: () => {
              setAsk(null);
              void action.run(() => run(c.op.op, c.op.args));
            },
          }))}
          onCancel={() => setAsk(null)}
        />
      )}
      <FieldError error={action.error} />
      {author && <div className="muted footnote">{FOOTNOTE}</div>}
    </>
  );
}
