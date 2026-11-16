import Editor, { type OnMount } from "@monaco-editor/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getItem } from "../api/client";
import {
  applyText,
  getText,
  planText,
  refusalErrors,
  type TextError,
  type TextScope,
  type TextView,
} from "../api/edit";
import { messageOf, noteRefusedOpen } from "../panels/fields";
import { textKey, useUi } from "../state";
import { CompareDialog } from "./CompareDialog";
import { toMarkers } from "./markers";
import { type Monaco, monaco } from "./monaco";
import { PlanPanel } from "./PlanPanel";
import {
  appliedSummary,
  comparison,
  conflictNotice,
  createPlanner,
  EMPTY,
  type PlanItem,
  type PlanRequest,
  type PlanResult,
  type Shown,
  shownPlan,
  toggleFlip,
} from "./planner";

type CodeEditor = Parameters<OnMount>[0];

const OWNER = "eaedit";
export const MODEL_CHANGED = "model changed; Reload to see it";

const dark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;

/** What a plan was made for: the text and the flips. */
const planned = (body: Pick<PlanRequest, "text" | "flips">) =>
  `${body.flips.join("\u0000")}\u0001${body.text}`;

/**
 * A package or diagram as text: the editor, and beside it what the edited text would change (planned by the
 * server a moment after each edit), applied as one change on Apply or Ctrl/Cmd+Enter. The text is never synced
 * live: a change in the model reloads an unedited text, and only notes it over an edited one.
 */
export function TextPanel({ scope, guid }: { scope: TextScope; guid: string }) {
  const model = useUi((s) => s.model) as string;
  const setTextEdited = useUi((s) => s.setTextEdited);
  // a reviewer (the read-only review link) reads the text: the editor takes no typing and nothing applies
  const author = useUi((s) => s.author);
  const qc = useQueryClient();
  const key = textKey(scope, guid);
  const queryKey = useMemo(() => ["text", model, scope, guid], [model, scope, guid]);
  const latest = useQuery({
    queryKey,
    queryFn: ({ signal }) => getText(model, scope, guid, signal),
  });
  const item = useQuery({
    queryKey: ["item", model, guid],
    queryFn: ({ signal }) => getItem(model, guid, signal),
  });

  const editorRef = useRef<CodeEditor | null>(null);
  /** What the editor edits against: the model's text and the fingerprints Apply sends with the edited text. */
  const [loaded, setLoaded] = useState<TextView | null>(null);
  const [value, setValue] = useState("");
  const [flips, setFlips] = useState<string[]>([]);
  const [shown, setShown] = useState<Shown>(EMPTY);
  /** What `shown` was planned for (`planned`): Apply plans afresh when the text changed since. */
  const [plannedFor, setPlannedFor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** An apply or reload is running (a ref: a second Ctrl+Enter may come before the next render). */
  const busyRef = useRef(false);
  const [summary, setSummary] = useState<string | null>(null);
  const [applyWarnings, setApplyWarnings] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  /** The refused item being compared, and what the plan was made for (its lines are valid for that text only). */
  const [comparing, setComparing] = useState<{ item: PlanItem; for: string } | null>(null);
  const dirty = loaded !== null && value !== loaded.text;

  // the tab shows the edited mark, and closing it (or switching models) asks first
  useEffect(() => setTextEdited(key, dirty), [key, dirty, setTextEdited]);
  useEffect(() => () => setTextEdited(key, false), [key, setTextEdited]);

  const mark = useCallback((errors: TextError[], warnings: TextError[]) => {
    const m = editorRef.current?.getModel();
    if (!m) return;
    monaco.editor.setModelMarkers(m, OWNER, [
      ...toMarkers(errors, monaco.MarkerSeverity.Error),
      ...toMarkers(warnings, monaco.MarkerSeverity.Warning),
    ]);
  }, []);

  const show = useCallback(
    (result: PlanResult, body: PlanRequest | null) => {
      setShown((previous) => shownPlan(previous, result));
      setPlannedFor(body ? planned(body) : null);
      mark(result.errors, result.warnings);
    },
    [mark],
  );

  const planner = useMemo(
    () =>
      createPlanner(
        (body) => planText(model, scope, guid, body),
        (result, body) => {
          setFailure(null);
          show(result, body);
        },
        (e) => setFailure(messageOf(e)),
      ),
    [model, scope, guid, show],
  );
  useEffect(() => () => planner.cancel(), [planner]);

  /** Put `text` in the editor as an edit of its own: undo and redo keep working across it. */
  const replaceText = useCallback((text: string) => {
    const editor = editorRef.current;
    const m = editor?.getModel();
    if (!editor || !m || m.getValue() === text) return;
    editor.pushUndoStop();
    editor.executeEdits(OWNER, [{ range: m.getFullModelRange(), text }]);
    editor.pushUndoStop();
  }, []);

  /** Replace the user's lines of the compared item with the model's: one undoable edit. */
  const takeModels = useCallback(() => {
    const editor = editorRef.current;
    const m = editor?.getModel();
    const c = comparing ? comparison(comparing.item) : null;
    if (!editor || !m || !comparing || !c) return;
    if (comparing.for !== planned({ text: m.getValue(), flips })) return;
    if (c.start < 1 || c.end < c.start || c.end > m.getLineCount()) return;
    editor.pushUndoStop();
    editor.executeEdits(OWNER, [
      { range: new monaco.Range(c.start, 1, c.end, m.getLineMaxColumn(c.end)), text: c.model },
    ]);
    editor.pushUndoStop();
    setComparing(null);
  }, [comparing, flips]);

  /** Show `view` in the editor as the new base: edits, flips and the plan go. */
  const load = useCallback(
    (view: TextView) => {
      planner.cancel();
      setLoaded(view);
      setValue(view.text);
      setFlips([]);
      setShown(EMPTY);
      setPlannedFor(null);
      setNotice(null);
      mark([], []);
      replaceText(view.text);
    },
    [planner, mark, replaceText],
  );

  // The model's text changed (another actor, an undo, a reconnect): reload an unedited text; over an edited one
  // only say so (its base stays, so Apply refuses what changed under the edits as conflicts).
  useEffect(() => {
    const view = latest.data;
    if (!view) return;
    if (loaded === null) {
      load(view);
      return;
    }
    if (view.text === loaded.text) return;
    if (dirty) setNotice(MODEL_CHANGED);
    else load(view);
  }, [latest.data, loaded, dirty, load]);

  // Plan the edited text (and again on a flip, and when the model changes: what it changed under the edits
  // shows as conflicts before Apply); an unedited text plans nothing.
  const modelVersion = latest.dataUpdatedAt;
  useEffect(() => {
    void modelVersion;
    if (loaded === null) return;
    if (value === loaded.text && flips.length === 0) {
      planner.cancel();
      setShown((s) => (s.errors.length || s.items.length || s.conflicts.length ? EMPTY : s));
      setPlannedFor(null);
      mark([], []);
      return;
    }
    planner.schedule({ text: value, base: loaded.base, flips });
  }, [value, flips, loaded, planner, mark, modelVersion]);

  // A diagram text's session opens on the diagram's package: Apply waits until it is known.
  const ready = scope === "package" || item.data !== undefined;
  const focus = scope === "package" ? guid : (item.data?.refs.package ?? []);

  const apply = useCallback(async () => {
    if (!author || busyRef.current || loaded === null || !ready) return;
    const text = editorRef.current?.getValue() ?? value;
    if (text === loaded.text && flips.length === 0) return;
    const body = { text, base: loaded.base, flips };
    busyRef.current = true;
    setBusy(true);
    setFailure(null);
    setSummary(null);
    setApplyWarnings([]);
    try {
      // apply only what the panel shows: a text changed since its plan (Ctrl+Enter right after typing) is
      // planned first
      const errors =
        plannedFor === planned(body) ? shown.errors : (await planner.flush(body)).errors;
      if (errors.length > 0) return;
      const out = await applyText(model, scope, guid, body, focus);
      setSummary(appliedSummary(out.applied, out.created, scope));
      setApplyWarnings(out.outcome?.warnings ?? []);
      const view = { ...loaded, text: out.model_text, base: out.base };
      // the model's text is known now: an older copy arriving late would look like another change
      qc.setQueryData(queryKey, view);
      if (out.conflicts.length > 0) {
        // the editor shows the model, but the refused items as the user wrote them (against a base that refuses
        // them again): another actor's changes show, applied `del` lines go
        planner.cancel();
        setLoaded(view);
        setFlips([]);
        setValue(out.text);
        replaceText(out.text);
        setNotice(conflictNotice(out.conflicts.length));
      } else {
        load(view);
      }
    } catch (e) {
      const errors = refusalErrors(e);
      if (errors.length > 0) show({ items: [], conflicts: [], errors, warnings: [] }, body);
      else setFailure(messageOf(e));
      noteRefusedOpen(qc, model, e);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [
    author,
    loaded,
    ready,
    value,
    flips,
    plannedFor,
    shown,
    planner,
    model,
    scope,
    guid,
    focus,
    load,
    show,
    qc,
    queryKey,
    replaceText,
  ]);

  const applyRef = useRef(apply);
  applyRef.current = apply;

  const reload = useCallback(async () => {
    if (
      dirty &&
      !window.confirm("Throw away your edits to the text and reload it from the model?")
    ) {
      return;
    }
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setFailure(null);
    setSummary(null);
    setApplyWarnings([]);
    try {
      load(
        await qc.fetchQuery({ queryKey, queryFn: () => getText(model, scope, guid), staleTime: 0 }),
      );
    } catch (e) {
      setFailure(messageOf(e));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [dirty, qc, queryKey, model, scope, guid, load]);

  const onMount: OnMount = (editor, m: Monaco) => {
    editorRef.current = editor;
    editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.Enter, () => void applyRef.current());
    if (editor.getValue() !== value) editor.setValue(value);
  };

  if (latest.error && loaded === null) {
    return <div className="panel error">{messageOf(latest.error)}</div>;
  }
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: Ctrl+Enter from the plan panel applies as well
    <div
      className="textview"
      onKeyDown={(e) => {
        // the editor handles its own Ctrl+Enter (and prevents the default)
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !e.defaultPrevented) {
          e.preventDefault();
          void applyRef.current();
        }
      }}
    >
      <div className="txted" data-dirty={dirty ? "true" : "false"}>
        {loaded === null ? (
          <div className="pad muted">Loading...</div>
        ) : (
          <Editor
            defaultLanguage="python"
            defaultValue={loaded.text}
            theme={dark() ? "vs-dark" : "vs"}
            onMount={onMount}
            onChange={(v) => setValue(v ?? "")}
            options={{
              minimap: { enabled: false },
              fontSize: 13,
              tabSize: 4,
              insertSpaces: true,
              scrollBeyondLastLine: false,
              automaticLayout: true,
              renderWhitespace: "boundary",
              readOnly: !author,
              readOnlyMessage: { value: "Read-only: opened from the review link" },
            }}
          />
        )}
      </div>
      {comparing && comparison(comparing.item) && (
        <CompareDialog
          title={comparing.item.summary}
          model={comparison(comparing.item)?.model ?? ""}
          user={comparison(comparing.item)?.user ?? ""}
          outdated={comparing.for !== planned({ text: value, flips })}
          onTake={takeModels}
          onClose={() => setComparing(null)}
        />
      )}
      <PlanPanel
        shown={shown}
        onFlip={(id) => setFlips((f) => toggleFlip(f, id))}
        onApply={() => void apply()}
        onReload={() => void reload()}
        onCompare={(item) => plannedFor !== null && setComparing({ item, for: plannedFor })}
        busy={busy}
        ready={ready}
        summary={summary}
        applyWarnings={applyWarnings}
        notice={notice}
        failure={failure}
        kindWords={loaded?.kind_words ?? []}
        readOnly={!author}
      />
    </div>
  );
}
