import { DiffEditor } from "@monaco-editor/react";
import { createPortal } from "react-dom";

export type CompareDialogProps = {
  /** The refused item's summary, for the title. */
  title: string;
  /** The model's current text of the item, and the user's. */
  model: string;
  user: string;
  /** The user's text changed since the plan: its lines are not where the plan says. */
  outdated: boolean;
  onTake: () => void;
  onClose: () => void;
};

const dark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;

/**
 * A read-only side-by-side of the model's current version of a refused item and the user's. Shown over the whole
 * page (a portal): the text tab alone is too narrow for two editors next to each other.
 */
export function CompareDialog({
  title,
  model,
  user,
  outdated,
  onTake,
  onClose,
}: CompareDialogProps) {
  return createPortal(
    <div className="cmp" role="dialog" aria-label="Compare with the model">
      <div className="cmp-h">
        <b>{title}</b>
        <span className="muted">model now (left) – your text (right)</span>
        <span className="spacer" />
        <button
          type="button"
          className="small"
          title={
            outdated
              ? "The text changed since this was planned – close and compare again"
              : "Replace your text of this item with the model's (undo restores it)"
          }
          disabled={outdated}
          onClick={onTake}
        >
          Take model's
        </button>
        <button type="button" className="small" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="cmp-b">
        <DiffEditor
          language="python"
          original={model}
          modified={user}
          theme={dark() ? "vs-dark" : "vs"}
          options={{
            readOnly: true,
            originalEditable: false,
            renderSideBySide: true,
            minimap: { enabled: false },
            fontSize: 13,
            scrollBeyondLastLine: false,
            automaticLayout: true,
            // Monaco shows one inline diff under 900 px; the dialog's two sides are what it promises
            useInlineViewWhenSpaceIsLimited: false,
          }}
        />
      </div>
    </div>,
    document.body,
  );
}
