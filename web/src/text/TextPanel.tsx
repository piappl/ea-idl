import Editor, { type OnMount } from "@monaco-editor/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, getItem } from "../api/client";
import {
  applyText,
  getText,
  planText,
  refusalErrors,
  type TextError,
  type TextScope,
  type TextView,
} from "../api/edit";
import { messageOf } from "../panels/fields";
import { useUi } from "../state";
import { type Monaco, monaco } from "./monaco";
import { PlanPanel } from "./PlanPanel";
import {
  appliedSummary,
  createPlanner,
  EMPTY,
  type PlanItem,
  type PlanResult,
  type Shown,
  shownPlan,
  toggleFlip,
} from "./planner";

type CodeEditor = Parameters<OnMount>[0];

const OWNER = "eaedit";
export const MODEL_CHANGED = "model changed; Reload to see it";

/** Monaco markers for the server's errors and warnings: 1-based lines and UTF-16 columns, exclusive end. */
function markers(errors: TextError[], severity: number) {
  return errors.map((e) => ({
    severity,
    message: e.message,
    startLineNumber: e.line,
    startColumn: e.col,
    endLineNumber: e.end_line,
    // an empty span still marks a character
    endColumn: e.end_line === e.line && e.end_col <= e.col ? e.col + 1 : e.end_col,
  }));
}

const dark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;

/**
 * A package or diagram as text: the editor, and beside it what the edited text would change (planned by the
 * server a moment after each edit), applied as one change on Apply or Ctrl/Cmd+Enter. The text is never synced
 * live: a change in the model reloads an unedited text, and only notes it over an edited one.
 */
export function TextPanel({ scope, guid }: { scope: TextScope; guid: string }) {
  const model = useUi((s) => s.model) as string;
  const qc = useQueryClient();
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
  /** What the editor edits: the text and fingerprints it was loaded with. */
  const [loaded, setLoaded] = useState<TextView | null>(null);
  const [value, setValue] = useState("");
  const [flips, setFlips] = useState<string[]>([]);
  const [shown, setShown] = useState<Shown>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  /** The conflicts the last apply refused (its text is reloaded, so they are no longer in the plan). */
  const [refused, setRefused] = useState<PlanItem[]>([]);
  /** An apply or reload is running (a ref: a second Ctrl+Enter may come before the next render). */
  const busyRef = useRef(false);
  const dirty = loaded !== null && value !== loaded.text;

  const mark = useCallback((errors: TextError[], warnings: TextError[]) => {
    const m = editorRef.current?.getModel();
    if (!m) return;
    monaco.editor.setModelMarkers(m, OWNER, [
      ...markers(errors, monaco.MarkerSeverity.Error),
      ...markers(warnings, monaco.MarkerSeverity.Warning),
    ]);
  }, []);

  const show = useCallback(
    (result: PlanResult) => {
      setShown((previous) => shownPlan(previous, result));
      mark(result.errors, result.warnings);
    },
    [mark],
  );

  const planner = useMemo(
    () =>
      createPlanner(
        (body) => planText(model, scope, guid, body),
        (result) => {
          setFailure(null);
          show(result);
        },
        (e) => setFailure(messageOf(e)),
      ),
    [model, scope, guid, show],
  );
  useEffect(() => () => planner.cancel(), [planner]);

  /** Show `view` in the editor as the new base: edits, flips and the plan go. */
  const load = useCallback(
    (view: TextView) => {
      planner.cancel();
      setLoaded(view);
      setValue(view.text);
      setFlips([]);
      setShown(EMPTY);
      setNotice(null);
      mark([], []);
      const editor = editorRef.current;
      if (editor && editor.getValue() !== view.text) editor.setValue(view.text);
    },
    [planner, mark],
  );

  // The model's text changed (an apply here, another actor, a reconnect): reload an unedited text; over an
  // edited one only say so (its base stays, so Apply still refuses what changed under it as conflicts).
  useEffect(() => {
    const view = latest.data;
    if (!view) return;
    if (loaded === null) {
      load(view);
      return;
    }
    if (view.text === loaded.text && JSON.stringify(view.base) === JSON.stringify(loaded.base)) {
      return;
    }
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
      mark([], []);
      return;
    }
    setRefused([]);
    planner.schedule({ text: value, base: loaded.base, flips });
  }, [value, flips, loaded, planner, mark, modelVersion]);

  /** The latest text from the server, made the editor's base. */
  const reloadFromModel = useCallback(async () => {
    const view = await qc.fetchQuery({
      queryKey,
      queryFn: () => getText(model, scope, guid),
      staleTime: 0,
    });
    load(view);
  }, [qc, queryKey, model, scope, guid, load]);

  const focus = scope === "package" ? guid : (item.data?.refs.package ?? []);

  const apply = useCallback(async () => {
    if (busyRef.current || loaded === null || shown.errors.length > 0 || shown.stale) return;
    const text = editorRef.current?.getValue() ?? value;
    if (text === loaded.text && flips.length === 0) return;
    busyRef.current = true;
    setBusy(true);
    setFailure(null);
    setSummary(null);
    setRefused([]);
    const items = shown.items;
    try {
      const out = await applyText(model, scope, guid, { text, base: loaded.base, flips }, focus);
      await reloadFromModel();
      setSummary(appliedSummary(out.applied, out.conflicts.length, items, scope));
      setRefused(out.conflicts);
    } catch (e) {
      const errors = refusalErrors(e);
      if (errors.length > 0) show({ items: [], conflicts: [], errors, warnings: [] });
      else setFailure(messageOf(e));
      // a refused session open (changes saved from an earlier session): the top bar offers Resume / Discard
      if (e instanceof ApiError && e.status === 409) {
        qc.invalidateQueries({ queryKey: ["session", model] });
      }
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [loaded, shown, value, flips, model, scope, guid, focus, reloadFromModel, show, qc]);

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
    setRefused([]);
    try {
      await reloadFromModel();
    } catch (e) {
      setFailure(messageOf(e));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [dirty, reloadFromModel]);

  const onMount: OnMount = (editor, m: Monaco) => {
    editorRef.current = editor;
    editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.Enter, () => void applyRef.current());
    if (loaded && editor.getValue() !== value) editor.setValue(value);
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
            }}
          />
        )}
      </div>
      <PlanPanel
        shown={
          refused.length > 0 ? { ...shown, conflicts: [...shown.conflicts, ...refused] } : shown
        }
        flips={flips}
        onFlip={(id) => setFlips((f) => toggleFlip(f, id))}
        onApply={() => void apply()}
        onReload={() => void reload()}
        busy={busy}
        summary={summary}
        notice={notice}
        failure={failure}
      />
    </div>
  );
}
