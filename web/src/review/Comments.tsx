import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { type Comment, errorMessage, getComments, postComment } from "../api/client";
import { messageOf } from "../panels/fields";
import { useUi } from "../state";

export type { Comment };
export type CommentTarget = Comment["target"];

/** Where the browser keeps the commenter's display name (no logins: it is asked for once). */
export const NAME_KEY = "eaedit.commentName";

type NameStore = Pick<Storage, "getItem" | "setItem">;

const storage = (): NameStore | null => {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null; // storage blocked: the name is asked for on every post
  }
};

/** The display name given before, if the browser kept it. */
export function storedName(store: NameStore | null = storage()): string | null {
  try {
    const name = store?.getItem(NAME_KEY)?.trim();
    return name ? name : null;
  } catch {
    return null;
  }
}

/**
 * The commenter's display name: the one kept, else asked for (`ask`, `window.prompt` by default) and kept.
 * Null when the user gives none.
 */
export function commenterName(
  ask: (question: string) => string | null = (q) => window.prompt(q),
  store: NameStore | null = storage(),
): string | null {
  const known = storedName(store);
  if (known) return known;
  const given = ask("Your name, shown with your comments:")?.trim();
  if (!given) return null;
  try {
    store?.setItem(NAME_KEY, given);
  } catch {
    // not kept: asked again next time
  }
  return given;
}

/** Whether a comment is about `target` (a change by serial and session, or an item by GUID). */
export function isAbout(comment: Comment, target: CommentTarget): boolean {
  const t = comment.target;
  if ("guid" in target) return "guid" in t && t.guid === target.guid;
  return "serial" in t && t.serial === target.serial && t.session_id === target.session_id;
}

/** The number of comments on each change of session `sessionId`, by serial. */
export function countsBySerial(
  comments: Comment[],
  sessionId: string | null,
): Record<number, number> {
  const counts: Record<number, number> = {};
  for (const c of comments) {
    const t = c.target;
    if ("serial" in t && t.session_id === sessionId) counts[t.serial] = (counts[t.serial] ?? 0) + 1;
  }
  return counts;
}

const stamp = (at: string) =>
  new Date(at).toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** The comments, oldest first: author, time and text. */
export function CommentList({ comments }: { comments: Comment[] }) {
  if (comments.length === 0) return <div className="muted cm-none">No comments yet.</div>;
  return (
    <ul className="cm-list">
      {comments.map((c) => (
        <li key={c.id} className="cm-item">
          <div className="cm-head">
            <span className="cm-author">{c.author}</span>
            <span className="muted">{stamp(c.at)}</span>
          </div>
          <div className="cm-text">{c.text}</div>
        </li>
      ))}
    </ul>
  );
}

/** The model's comments (one query for all; the server tells every browser of a new one). */
export function useComments() {
  const model = useUi((s) => s.model);
  return useQuery({
    queryKey: ["comments", model],
    queryFn: ({ signal }) => getComments(model as string, signal),
    enabled: model !== null,
  });
}

/** The comments on one change or item, and a box to add one: the author and the reviewer alike may. */
export function Comments({ target, title }: { target: CommentTarget; title: string }) {
  const model = useUi((s) => s.model);
  const qc = useQueryClient();
  const { data, error } = useComments();
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const post = useMutation({
    mutationFn: (body: { name: string; text: string }) =>
      postComment(model as string, { target, ...body }),
    onSuccess: () => {
      setText("");
      void qc.invalidateQueries({ queryKey: ["comments", model] });
    },
    onError: (e) => setProblem(messageOf(e)),
  });
  const submit = () => {
    setProblem(null);
    if (!text.trim()) return;
    const name = commenterName();
    if (!name) {
      setProblem("A comment needs your name.");
      return;
    }
    post.mutate({ name, text });
  };
  const mine = (data ?? []).filter((c) => isAbout(c, target));
  return (
    <section className="rv-section cm-box" aria-label={title}>
      <h3>{title}</h3>
      {error ? (
        <div className="field-error" role="alert">
          {errorMessage(error)}
        </div>
      ) : (
        <CommentList comments={mine} />
      )}
      <textarea
        className="cm-input"
        aria-label={`Add a comment: ${title}`}
        placeholder="Add a comment…"
        rows={2}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            submit();
          }
        }}
      />
      <div className="cm-actions">
        {problem && (
          <span className="field-error" role="alert">
            {problem}
          </span>
        )}
        <span className="spacer" />
        <button
          type="button"
          className="small"
          disabled={post.isPending || !text.trim()}
          onClick={submit}
        >
          Comment
        </button>
      </div>
    </section>
  );
}
