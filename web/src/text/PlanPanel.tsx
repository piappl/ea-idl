import { CHEAT_FOOTER, CHEAT_TITLE, cheatRows } from "./cheatsheet";
import { comparison, flipAction, itemClass, type PlanItem, type Shown } from "./planner";

export type PlanPanelProps = {
  shown: Shown;
  onFlip: (id: string) => void;
  onApply: () => void;
  onReload: () => void;
  /** Open the side-by-side of a refused item with the model's current version. */
  onCompare: (item: PlanItem) => void;
  /** An apply or reload is running. */
  busy: boolean;
  /** What Apply needs is known (for a diagram text: the package a session opens on). */
  ready: boolean;
  /** The line after the last apply. */
  summary: string | null;
  /** eaedit's warnings from the last apply. */
  applyWarnings: string[];
  /** The model changed under an edited text. */
  notice: string | null;
  /** Why the last apply or load failed. */
  failure: string | null;
  /** The kind words of the model's text profile, for the cheat sheet (`TextView.kind_words`). */
  kindWords: string[];
  /** The viewer is a reviewer (the read-only review link): no Apply, the text is only shown. */
  readOnly?: boolean;
};

function Item({ item, onFlip }: { item: PlanItem; onFlip: (id: string) => void }) {
  const flip = flipAction(item);
  return (
    <div className={`pi ${itemClass(item)}`}>
      {item.summary}
      {flip && (
        <button
          type="button"
          className="small flip"
          title="Plan this differently"
          onClick={() => onFlip(flip.id)}
        >
          {flip.label}
        </button>
      )}
    </div>
  );
}

/** "Changes from text": what Apply would do, the text's errors, the conflicts it would refuse, and the notation. */
export function PlanPanel({
  shown,
  onFlip,
  onApply,
  onReload,
  onCompare,
  busy,
  ready,
  summary,
  applyWarnings,
  notice,
  failure,
  kindWords,
  readOnly = false,
}: PlanPanelProps) {
  const canApply = ready && !busy && shown.errors.length === 0 && shown.items.length > 0;
  return (
    <div className="txtside">
      <div className="h4">
        Changes from text <span className="spacer" />
        <button
          type="button"
          className="small"
          title="Throw away edits, reload from the model"
          disabled={busy}
          onClick={onReload}
        >
          Reload
        </button>
        {!readOnly && (
          <button
            type="button"
            className="primary"
            title="Apply (Ctrl+Enter)"
            disabled={!canApply}
            onClick={onApply}
          >
            Apply
          </button>
        )}
      </div>
      <div className="scroll">
        {readOnly && (
          <div className="pi notice" role="status">
            Read-only: opened from the review link.
          </div>
        )}
        {notice && (
          <div className="pi notice" role="status">
            {notice}
          </div>
        )}
        {failure && (
          <div className="pi err" role="alert">
            {failure}
          </div>
        )}
        {summary && <div className="pi add summary">{summary}</div>}
        {applyWarnings.map((w) => (
          <div key={w} className="pi chg">
            ⚠ {w}
          </div>
        ))}
        {shown.errors.map((e) => (
          <div key={`${e.line}:${e.col}:${e.message}`} className="pi err">
            ✕ line {e.line}: {e.message}
          </div>
        ))}
        {shown.conflicts.length > 0 && (
          <div className="conflicts">
            <div className="pi err">
              Not applied – changed in the model since you opened the text:
            </div>
            {shown.conflicts.map((c) => (
              <div key={`${c.target}:${c.summary}`} className="pi err">
                {c.summary}
                {comparison(c) && (
                  <button
                    type="button"
                    className="small flip"
                    title="Compare the model's version with yours"
                    onClick={() => onCompare(c)}
                  >
                    Compare
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        <div className={shown.stale ? "plan stale" : "plan"}>
          {shown.items.length === 0 && shown.conflicts.length === 0 ? (
            <div className="muted">
              No changes.{readOnly ? "" : " Type to add classes, attributes or notes."}
            </div>
          ) : (
            shown.items.map((item) => (
              <Item
                key={`${item.kind}:${item.target}:${item.summary}`}
                item={item}
                onFlip={onFlip}
              />
            ))
          )}
        </div>
        {shown.warnings.map((w) => (
          <div key={`${w.line}:${w.col}:${w.message}`} className="pi chg">
            ⚠ line {w.line}: {w.message}
          </div>
        ))}
        <div className="cheat">
          <b>{CHEAT_TITLE}</b>
          <table>
            <tbody>
              {cheatRows(kindWords).map(([text, meaning]) => (
                <tr key={text}>
                  <td className="cx">{text}</td>
                  <td className="cm">{meaning}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {CHEAT_FOOTER} <kbd>Ctrl+Enter</kbd> applies.
        </div>
      </div>
    </div>
  );
}
