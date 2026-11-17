import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { ApiError, api, errorMessage } from "../api/client";
import { type Previewed, previewOp, runOp } from "../api/edit";
import type { components } from "../api/types";
import { useUi } from "../state";

export type Catalogue = components["schemas"]["Catalogue"];
export type StereotypeInfo = components["schemas"]["StereotypeInfo"];
export type TypeOption = components["schemas"]["TypeOption"];

// ---------------------------------------------------------------- pure rules (tested in fields.test.tsx)

/** An edit in progress: `text` null = showing the model value; `saved` = sent, waiting for the model to move. */
export type Draft = { text: string | null; error: string | null; saved: boolean };
export const IDLE: Draft = { text: null, error: null, saved: false };

export const typeDraft = (_d: Draft, text: string): Draft => ({ text, error: null, saved: false });
export const display = (d: Draft, current: string) => d.text ?? current;
export const revertDraft = (): Draft => IDLE;
/** The model value moved: a saved draft has landed; an unsaved (or failed) one is the user's and stays. */
export const onValue = (d: Draft): Draft => (d.saved ? IDLE : d);

/** The message to show under a field: eaedit's own text, without the HTTP status. */
export const messageOf = (e: unknown) => (e instanceof ApiError ? e.detail : errorMessage(e));

/** Thrown by a save the user called off (a confirm answered Cancel): the draft is dropped, with no error. */
export class Cancelled extends Error {
  constructor() {
    super("cancelled");
    this.name = "Cancelled";
  }
}

/**
 * Commit a draft: nothing when untouched or equal to the model value; a `validate` refusal or a failed save
 * keeps the typed text and carries the message; a save the user cancelled shows the model value again.
 */
export async function commitDraft(
  d: Draft,
  current: string,
  save: (text: string) => Promise<unknown>,
  validate?: (text: string) => string | null,
  same: (text: string, current: string) => boolean = (a, b) => a === b,
): Promise<Draft> {
  if (d.text === null) return IDLE;
  if (d.saved) return d;
  if (same(d.text, current)) return IDLE;
  const refusal = validate?.(d.text) ?? null;
  if (refusal) return { ...d, error: refusal };
  try {
    await save(d.text);
    return { text: d.text, error: null, saved: true };
  } catch (e) {
    if (e instanceof Cancelled) return IDLE;
    return { text: d.text, error: messageOf(e), saved: false };
  }
}

/** The draft once a commit of `sent` answered `result`: text typed meanwhile (a newer draft) wins. */
export const settle = (current: Draft, sent: Draft, result: Draft): Draft =>
  current === sent ? result : current;

/** What a key does in a field: Enter commits (Ctrl/Cmd+Enter in notes, where Enter is a new line), Esc reverts. */
export function keyAction(
  key: string,
  { multiline, mod }: { multiline: boolean; mod: boolean },
): "commit" | "revert" | null {
  if (key === "Escape") return "revert";
  if (key === "Enter" && (!multiline || mod)) return "commit";
  return null;
}

export type Multiplicity = { lower: string; upper: string } | { error: string };

/** One multiplicity field: `""`/`1` → 1..1, `n` → n..n, `*` → 0..*, `l..u` with u a number or `*`. */
export function parseMultiplicity(text: string): Multiplicity {
  const t = text.trim();
  if (t === "") return { lower: "1", upper: "1" };
  if (t === "*") return { lower: "0", upper: "*" };
  if (/^\d+$/.test(t)) return { lower: t, upper: t };
  const m = /^(\d+)\.\.(\d+|\*)$/.exec(t);
  if (m && (m[2] === "*" || Number(m[1]) <= Number(m[2]))) return { lower: m[1], upper: m[2] };
  return { error: `not a multiplicity: ${JSON.stringify(t)} (use 1, 0..1, 0..*, 1..5 or *)` };
}

/** The typed multiplicity equals the stored bounds (so there is nothing to send). */
export function sameMultiplicity(text: string, lower: unknown, upper: unknown): boolean {
  const m = parseMultiplicity(text);
  return !("error" in m) && m.lower === lower && m.upper === upper;
}

/** A connector end's multiplicity in EA's card form (`1`, `0..1`, `0..*`); empty clears it. */
export function cardText(text: string): { card: string } | { error: string } {
  if (text.trim() === "") return { card: "" };
  const m = parseMultiplicity(text);
  if ("error" in m) return m;
  return { card: m.lower === m.upper ? m.lower : `${m.lower}..${m.upper}` };
}

/** Two card texts mean the same multiplicity (unparsable stored text compares as written). */
export function sameCard(text: string, stored: string): boolean {
  const a = cardText(text);
  const b = cardText(stored);
  return "card" in a && ("card" in b ? a.card === b.card : a.card === stored);
}

/**
 * A multiplicity field's rules over the stored bounds: refuse what does not parse, send nothing for the same
 * bounds written differently, else `update` the bounds.
 */
export function multiplicityField(
  lower: unknown,
  upper: unknown,
  update: (bounds: { lower: string; upper: string }) => Promise<unknown>,
) {
  return {
    value: formatMultiplicity(lower, upper),
    validate: (t: string) => {
      const m = parseMultiplicity(t);
      return "error" in m ? m.error : null;
    },
    same: (t: string) => sameMultiplicity(t, lower, upper),
    save: (t: string) => {
      const m = parseMultiplicity(t);
      return "error" in m ? Promise.reject(new Error(m.error)) : update(m);
    },
  };
}

export function formatMultiplicity(lower: unknown, upper: unknown): string {
  if (lower == null && upper == null) return "";
  if (lower === upper) return String(lower);
  return `${lower ?? ""}..${upper ?? ""}`;
}

/**
 * Retype attribute `a` (as the server shows it) to the text typed (eaedit links it: the server resolves a plain
 * name). A linked attribute's retype is previewed first; when it would delete anything (the association), the user
 * confirms. Cancel lets go of the preview (a session it opened) and throws `Cancelled`; nothing is sent.
 */
export async function retype<T>(
  a: { guid: string; name: string | null; type?: string | null; link?: string | null },
  typed: string,
  preview: (args: Record<string, unknown>) => Promise<Previewed>,
  update: (fields: Record<string, unknown>) => Promise<T>,
): Promise<T> {
  const type = typed.trim();
  if (a.link === "linked") {
    const p = await preview({ attr: a.guid, type });
    const name = a.name || "the attribute";
    const target = a.type || "its type";
    if (
      p.deletes.length > 0 &&
      !window.confirm(`Retyping ${name} to ${type} deletes its association to ${target}. Continue?`)
    ) {
      await p.cancel();
      throw new Cancelled();
    }
  }
  return update({ type });
}

// ---------------------------------------------------------------- data

export const getCatalogue = (model: string, signal?: AbortSignal) =>
  api<Catalogue>(`/api/models/${encodeURIComponent(model)}/catalogue`, signal);

export function useCatalogue() {
  const model = useUi((s) => s.model);
  return useQuery({
    queryKey: ["catalogue", model],
    queryFn: ({ signal }) => getCatalogue(model as string, signal),
    enabled: model !== null,
    staleTime: 60_000,
  });
}

let noticeTimer: ReturnType<typeof setTimeout> | undefined;
/** A transient status-bar message (e.g. eaedit's warnings for an op that went through). */
export function flash(message: string) {
  const { setNotice } = useUi.getState();
  setNotice(message);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => useUi.getState().setNotice(null), 5000);
}

/**
 * Run ops on the current model; `focus` is the package a new session opens on (see `runOp`). Warnings go to
 * the status bar; failures are thrown for the caller to show next to its field.
 */
export function useOp(focus: string | string[]) {
  const model = useUi((s) => s.model);
  const queryClient = useQueryClient();
  return useCallback(
    async (op: string, args: Record<string, unknown>) => {
      if (model === null) throw new Error("no model");
      try {
        const r = await runOp(model, op, args, focus);
        if (r.warnings.length > 0) flash(r.warnings.join("; "));
        return r;
      } catch (e) {
        noteRefusedOpen(queryClient, model, e);
        throw e;
      }
    },
    [model, focus, queryClient],
  );
}

/**
 * After an edit failed with `e`: a 409 may be a refused session open (changes saved from an earlier session), so
 * the session is fetched again and the top bar offers Resume / Discard.
 */
export function noteRefusedOpen(queryClient: QueryClient, model: string, e: unknown) {
  if (e instanceof ApiError && e.status === 409) {
    queryClient.invalidateQueries({ queryKey: ["session", model] });
  }
}

/** Preview ops on the current model (see `previewOp`); `focus` as for `useOp`. */
export function usePreview(focus: string) {
  const model = useUi((s) => s.model);
  return useCallback(
    (op: string, args: Record<string, unknown>) => {
      if (model === null) return Promise.reject(new Error("no model"));
      return previewOp(model, op, args, focus);
    },
    [model, focus],
  );
}

/** Whether the viewer may edit: false on the read-only review link, where every field below shows, not edits. */
export const useAuthor = () => useUi((s) => s.author);

/** An action's error, shown under it until the next try. */
export function useAction() {
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    }
  }, []);
  return { error, run, clear: () => setError(null) };
}

// ---------------------------------------------------------------- components

/** The edit state of one field over model value `value`; `save` runs the op. */
export function useDraft(
  value: string,
  save: (text: string) => Promise<unknown>,
  validate?: (text: string) => string | null,
  same?: (text: string, current: string) => boolean,
) {
  const [draft, setDraft] = useState<Draft>(IDLE);
  const busy = useRef(false);
  const seen = useRef(value);
  useEffect(() => {
    if (seen.current !== value) {
      seen.current = value;
      setDraft(onValue);
    }
  }, [value]);
  /** Commit; resolves to the outcome (null when a commit was already running). */
  const commit = async (): Promise<Draft | null> => {
    if (busy.current) return null;
    busy.current = true;
    try {
      const sent = draft;
      const result = await commitDraft(sent, value, save, validate, same);
      setDraft((current) => settle(current, sent, result));
      return result;
    } finally {
      busy.current = false;
    }
  };
  return {
    draft,
    text: display(draft, value),
    change: (text: string) => setDraft((d) => typeDraft(d, text)),
    commit,
    revert: () => setDraft(revertDraft()),
  };
}

export function FieldError({ error }: { error: string | null | undefined }) {
  return error ? (
    <div className="field-error" role="alert">
      {error}
    </div>
  ) : null;
}

type TextProps = {
  value: string | null | undefined;
  save: (text: string) => Promise<unknown>;
  validate?: (text: string) => string | null;
  /** The typed text means the stored value (nothing to send); default: equal text. */
  same?: (text: string, current: string) => boolean;
  label: string;
  placeholder?: string;
  list?: string;
  className?: string;
  readOnly?: boolean;
};

/** One-line field: commits on blur and Enter, Esc reverts; a failure keeps the text and shows the message. */
export function TextField({
  value,
  save,
  validate,
  same,
  label,
  placeholder,
  list,
  className,
  readOnly,
}: TextProps) {
  const author = useAuthor();
  const f = useDraft(value ?? "", save, validate, same);
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    const action = keyAction(e.key, { multiline: false, mod: e.ctrlKey || e.metaKey });
    if (action === "commit") {
      e.preventDefault();
      void f.commit();
    } else if (action === "revert") {
      e.preventDefault();
      f.revert();
    }
  };
  return (
    <span className="fld">
      <input
        aria-label={label}
        value={f.text}
        placeholder={placeholder}
        list={list}
        readOnly={readOnly || !author}
        className={[className, f.draft.error ? "invalid" : ""].filter(Boolean).join(" ")}
        onChange={(e) => f.change(e.target.value)}
        onBlur={() => void f.commit()}
        onKeyDown={onKeyDown}
      />
      <FieldError error={f.draft.error} />
    </span>
  );
}

/** The prominent notes box; Enter is a new line, Ctrl/Cmd+Enter or leaving the box commits, Esc reverts. */
export function NotesBox({
  value,
  save,
  label = "Notes",
}: {
  value: string | null | undefined;
  save: (text: string) => Promise<unknown>;
  label?: string;
}) {
  const author = useAuthor();
  const f = useDraft(value ?? "", save);
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const action = keyAction(e.key, { multiline: true, mod: e.ctrlKey || e.metaKey });
    if (action === "commit") {
      e.preventDefault();
      void f.commit();
    } else if (action === "revert") {
      e.preventDefault();
      f.revert();
    }
  };
  return (
    <div className="notesbox">
      <div className="lab">¶ {label}</div>
      <textarea
        aria-label={label}
        value={f.text}
        readOnly={!author}
        placeholder={author ? "Add notes – they go to EA notes, IDL comments and docs" : undefined}
        onChange={(e) => f.change(e.target.value)}
        onBlur={() => void f.commit()}
        onKeyDown={onKeyDown}
      />
      <FieldError error={f.draft.error} />
    </div>
  );
}

/** A select committing on change; a failure shows the message and the select returns to the model value. */
export function SelectField({
  value,
  options,
  save,
  label,
}: {
  value: string;
  options: { value: string; label: string }[];
  save: (value: string) => Promise<unknown>;
  label: string;
}) {
  const author = useAuthor();
  const action = useAction();
  // The choice being saved, shown until the model value moves away from `base` (or the save fails).
  const [picked, setPicked] = useState<{ choice: string; base: string } | null>(null);
  // Once the model value moved the choice has landed (or was overtaken): forget it, so a later return to `base`
  // (an undo) shows the model value again.
  if (picked && picked.base !== value) setPicked(null);
  return (
    <span className="fld">
      <select
        aria-label={label}
        disabled={!author}
        value={picked && picked.base === value ? picked.choice : value}
        onChange={async (e) => {
          const next = e.target.value;
          setPicked({ choice: next, base: value });
          if (!(await action.run(() => save(next)))) setPicked(null);
        }}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <FieldError error={action.error} />
    </span>
  );
}

/** A labelled row of the properties grid. */
export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="field">
      <span className="flabel">{label}</span>
      <div className="fval">{children}</div>
    </div>
  );
}

export function Section({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <div className="sec">
      {title}
      {children && <span className="spacer" />}
      {children}
    </div>
  );
}

/** The short name of a stereotype as eaedit lists it (`Profile::Name` or `Name`). */
export const shortName = (s: string) => {
  const i = s.lastIndexOf("::");
  return i < 0 ? s : s.slice(i + 2);
};

/** What to send to add_stereotype for a catalogue entry: a stereotype without a known profile goes by name. */
export const stereotypeArg = (s: StereotypeInfo) =>
  s.fqname.startsWith("(unknown)::") ? s.name : s.fqname;

/**
 * Stereotype chips with ✕ (remove) and a "+" picker from the catalogue, filtered by what applies to
 * `metaclass` (an entry naming no metaclass applies anywhere).
 */
export function StereotypeChips({
  target,
  names,
  metaclass,
  run,
  readOnly: locked,
}: {
  target: string;
  names: string[];
  metaclass: string | null | undefined;
  run: (op: string, args: Record<string, unknown>) => Promise<unknown>;
  readOnly?: boolean;
}) {
  const author = useAuthor();
  const readOnly = locked || !author;
  const { data: cat } = useCatalogue();
  const [picking, setPicking] = useState(false);
  const action = useAction();
  const applied = new Set(names.flatMap((n) => [n, shortName(n)]));
  const choices = (cat?.stereotypes ?? []).filter(
    (s) =>
      !applied.has(s.fqname) &&
      !applied.has(s.name) &&
      (s.applies_to.length === 0 || (metaclass != null && s.applies_to.includes(metaclass))),
  );
  return (
    <div>
      <div className="stchips">
        {names.length === 0 && readOnly && <span className="muted">none</span>}
        {names.map((n) => (
          <span key={n} className="chip st" title={n}>
            «{shortName(n)}»
            {!readOnly && (
              <button
                type="button"
                className="chip-x"
                aria-label={`Remove stereotype ${n}`}
                title="Remove this stereotype"
                onClick={() => action.run(() => run("remove_stereotype", { target, name: n }))}
              >
                ✕
              </button>
            )}
          </span>
        ))}
        {!readOnly &&
          (picking ? (
            <select
              // biome-ignore lint/a11y/noAutofocus: the picker opens on request and takes the keyboard
              autoFocus
              aria-label="Add stereotype"
              value=""
              onBlur={() => setPicking(false)}
              onKeyDown={(e) => e.key === "Escape" && setPicking(false)}
              onChange={async (e) => {
                const name = e.target.value;
                setPicking(false);
                if (name) await action.run(() => run("add_stereotype", { target, name }));
              }}
            >
              <option value="">Pick a stereotype…</option>
              {choices.map((s) => (
                <option key={s.fqname} value={stereotypeArg(s)}>
                  {s.fqname}
                </option>
              ))}
            </select>
          ) : (
            <button
              type="button"
              className="chip add"
              title="Pick from the catalogue"
              aria-label="Add stereotype"
              onClick={() => {
                action.clear();
                setPicking(true);
              }}
            >
              +
            </button>
          ))}
      </div>
      <FieldError error={action.error} />
    </div>
  );
}

type TagInfo = components["schemas"]["TagInfo"];

/**
 * What the tag editor shows: `rows`, the tags the item has (in its order); `offer`, the other tags its stereotypes
 * know, to add (the catalogue's order); `defs`, every known tag of its stereotypes by name (type, values, default).
 */
export function tagSuggestions(
  catalogue: { fqname: string; name: string; tags: TagInfo[] }[],
  stereotypes: string[],
  tags: Record<string, unknown>,
): { rows: string[]; offer: TagInfo[]; defs: Map<string, TagInfo> } {
  const defs = new Map<string, TagInfo>();
  for (const s of catalogue) {
    if (!stereotypes.some((n) => n === s.fqname || n === s.name)) continue;
    for (const t of s.tags) if (!defs.has(t.name)) defs.set(t.name, t);
  }
  const rows = Object.keys(tags);
  return { rows, offer: [...defs.values()].filter((t) => !(t.name in tags)), defs };
}

/**
 * Tagged values as typed fields: only the tags the item has (enumeration tags as a select); ✕ deletes one. "+ tag"
 * adds one by name, offering the other tags its stereotypes know; a new tag starts empty, with the known default as
 * the hint.
 */
export function Tags({
  target,
  tags,
  stereotypes,
  run,
}: {
  target: string;
  tags: Record<string, unknown>;
  stereotypes: string[];
  run: (op: string, args: Record<string, unknown>) => Promise<unknown>;
}) {
  const author = useAuthor();
  const { data: cat } = useCatalogue();
  const action = useAction();
  const [adding, setAdding] = useState(false);
  const { rows, offer, defs } = tagSuggestions(cat?.stereotypes ?? [], stereotypes, tags);
  const save = (name: string) => (value: string) => run("set_tag", { target, name, value });
  const listId = `tag-names-${target}`;
  return (
    <>
      <Section title="Tagged values">
        {author && (
          <button
            type="button"
            className="small"
            onClick={() => {
              action.clear();
              setAdding(true);
            }}
          >
            + tag
          </button>
        )}
      </Section>
      {rows.length === 0 && !adding && <div className="muted">none</div>}
      <div className="tags">
        {rows.map((name) => {
          const def = defs.get(name);
          const value = tags[name] == null ? "" : String(tags[name]);
          return (
            <div key={name} className="tagrow">
              <span className="tname" title={def?.type ?? undefined}>
                {name}
              </span>
              {def?.enum ? (
                <SelectField
                  label={`Tag ${name}`}
                  value={value}
                  options={[
                    ...(def.enum.includes(value) ? [] : [{ value, label: value || "—" }]),
                    ...def.enum.map((v) => ({ value: v, label: v })),
                  ]}
                  save={save(name)}
                />
              ) : (
                <TextField
                  label={`Tag ${name}`}
                  value={value}
                  placeholder={def?.default || undefined}
                  save={save(name)}
                />
              )}
              {author ? (
                <button
                  type="button"
                  className="x"
                  aria-label={`Delete tag ${name}`}
                  title="Delete this tag"
                  onClick={() => action.run(() => run("delete_tag", { target, name }))}
                >
                  ✕
                </button>
              ) : (
                <span />
              )}
            </div>
          );
        })}
        {adding && (
          <div className="tagrow">
            <input
              // biome-ignore lint/a11y/noAutofocus: opened by "+ tag" to type the new name
              autoFocus
              aria-label="New tag name"
              placeholder={offer.length ? "tag name (pick or type), Enter" : "tag name, Enter"}
              list={offer.length ? listId : undefined}
              onBlur={() => setAdding(false)}
              onKeyDown={async (e) => {
                if (e.key === "Escape") setAdding(false);
                if (e.key !== "Enter") return;
                const name = e.currentTarget.value.trim();
                setAdding(false);
                if (name) await action.run(() => run("set_tag", { target, name, value: "" }));
              }}
            />
            {offer.length > 0 && (
              <datalist id={listId}>
                {offer.map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.default ? `suggested: ${t.default}` : (t.enum?.join(" | ") ?? "")}
                  </option>
                ))}
              </datalist>
            )}
          </div>
        )}
      </div>
      <FieldError error={action.error} />
    </>
  );
}

/** An in-panel confirmation with any number of choices (window.confirm has only OK and Cancel). */
export function Confirm({
  message,
  choices,
  onCancel,
}: {
  message: string;
  choices: { label: string; primary?: boolean; act: () => void }[];
  onCancel: () => void;
}) {
  return (
    <div className="confirm" role="alertdialog" aria-label={message}>
      <div>{message}</div>
      <div className="confirm-buttons">
        {choices.map((c) => (
          <button
            key={c.label}
            type="button"
            className={c.primary ? "primary" : undefined}
            onClick={c.act}
          >
            {c.label}
          </button>
        ))}
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
