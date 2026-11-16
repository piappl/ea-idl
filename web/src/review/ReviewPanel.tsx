import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { IDockviewPanelProps } from "dockview-react";
import { useEffect, useState } from "react";
import { errorMessage, getDiagrams, getReview, type Review } from "../api/client";
import { revert } from "../api/edit";
import { messageOf } from "../panels/fields";
import { KindIcon } from "../panels/KindIcon";
import { ItemLink } from "../panels/props/shared";
import { useSessionActions } from "../panels/TopBar";
import { useUi } from "../state";
import { BeforeAfter } from "./BeforeAfter";
import { Comments, countsBySerial, useComments } from "./Comments";
import { IdlDiff } from "./IdlDiff";

export type { Review };

type Group = Review["groups"][number];
type Change = Group["changes"][number];

/** The glyph and colour class of a change, by its op: added, removed (from the model or a diagram), changed. */
export function glyph(op: string): { g: string; cls: "add" | "del" | "chg" } {
  if (op === "create_and_place") return { g: "⊕", cls: "add" };
  if (op.startsWith("create_") || op.startsWith("add_")) return { g: "+", cls: "add" };
  if (op === "remove_from_diagram" || op === "hide_connector") return { g: "⊖", cls: "del" };
  if (op.startsWith("delete_") || op.startsWith("remove_")) return { g: "−", cls: "del" };
  if (op.startsWith("move_") || op === "set_bounds") return { g: "↔", cls: "chg" };
  return { g: "~", cls: "chg" };
}

/** Revert one change as the review lists it: its serial and the review's session go along (a stale list is a 409). */
export const revertChange = (model: string, change: Change, sessionId: string) =>
  revert(model, { index: change.index, serial: change.serial, session_id: sessionId });

const time = (at: string) =>
  new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const EMPTY_TEXT =
  "Edits from the diagram, the properties panel, the text views and agents (MCP) all land in the same session and show up here before commit.";

/** The changes grouped by item, each with its glyph, summary, actor, time and (for the author) Revert. */
export function ChangeList({
  review,
  author,
  selected,
  errors,
  comments = {},
  onSelect,
  onRevert,
}: {
  review: Review;
  author: boolean;
  /** The serial of the picked change. */
  selected: number | null;
  /** A refused revert's message, by the change's serial. */
  errors: Record<number, string>;
  /** How many comments each change has, by serial. */
  comments?: Record<number, number>;
  onSelect: (group: Group, change: Change) => void;
  onRevert: (change: Change) => void;
}) {
  // a revert names the change by its session: none, nothing to revert
  const canRevert = author && !!review.session_id;
  if (review.pending === 0) {
    return (
      <>
        <h2>No pending changes</h2>
        <p className="muted">{EMPTY_TEXT}</p>
      </>
    );
  }
  return (
    <>
      <h2>{review.pending} pending change(s)</h2>
      <p className="muted rv-intro">
        Grouped by element, in the order they ran. Pick a change to see the diagrams it affects.
        {canRevert && " Revert undoes one change as if it had never run."}
      </p>
      {review.groups.length === 0 && <p className="muted">No item to show for these changes.</p>}
      {review.groups.map((g) => (
        <div key={g.guid || g.name} className="rv-group">
          <div className="rv-grp" data-guid={g.guid}>
            <KindIcon icon={g.icon} />
            <span className="rv-name">{g.name ?? "(unnamed)"}</span>
            <span className={`chip rv-${g.change}`}>{g.change}</span>
          </div>
          {g.changes.map((c) => {
            const k = glyph(c.op);
            return (
              <div
                key={c.serial}
                className={`rv-op${selected === c.serial ? " selected" : ""}`}
                data-serial={c.serial}
              >
                <span className={`k ${k.cls}`}>{k.g}</span>
                <button type="button" className="rv-pick" onClick={() => onSelect(g, c)}>
                  <span className="rv-sum">{c.summary}</span>
                  <span className="d">
                    {c.actor ?? "?"} · {time(c.at)}
                    {comments[c.serial] ? (
                      <span className="rv-cc" title="Comments on this change">
                        {" "}
                        · {comments[c.serial]} comment{comments[c.serial] === 1 ? "" : "s"}
                      </span>
                    ) : null}
                  </span>
                </button>
                {canRevert && (
                  <button type="button" className="small" onClick={() => onRevert(c)}>
                    Revert
                  </button>
                )}
                {errors[c.serial] && (
                  <div className="field-error rv-error" role="alert">
                    {errors[c.serial]}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </>
  );
}

/** A review-only session's package, and the operation that did not replay (the ones before it are reviewed). */
export function PackageBanner({ review }: { review: Review }) {
  if (!review.package) return null;
  const name = review.package.split(/[\\/]/).slice(-2).join("/");
  return (
    <>
      <div className="rv-pkg" title={review.package}>
        Change package <b>{name}</b>: review only, nothing is applied
      </div>
      {review.failing && (
        <div className="rv-failing" role="alert">
          Not every change in the package applies to this model: {review.failing}. The changes
          before it are shown.
        </div>
      )}
    </>
  );
}

/** Integrity issues the changes would add, eaedit's warnings, and packages reached outside the focus. */
function Problems({ review }: { review: Review }) {
  if (review.issues.length + review.warnings.length + review.outside_focus.length === 0) {
    return null;
  }
  return (
    <section className="rv-section">
      <h3>Integrity issues and warnings</h3>
      {review.issues.map((i) => (
        <div key={`${i.rule}:${i.message}`} className="rv-issue">
          <span className={`chip rv-sev-${i.severity}`}>{i.severity}</span>{" "}
          {i.item ? (
            <ItemLink guid={i.item} kind="element">
              {i.message}
            </ItemLink>
          ) : (
            i.message
          )}{" "}
          <span className="muted">{i.rule}</span>
        </div>
      ))}
      {review.warnings.map((w) => (
        <div key={w} className="rv-issue warn">
          {w}
        </div>
      ))}
      {review.outside_focus.length > 0 && (
        <div className="rv-issue warn">Outside the focus: {review.outside_focus.join(", ")}</div>
      )}
    </section>
  );
}

/** The review tab: the session's changes, the diagrams a picked change affects before and after, the IDL diff. */
export function ReviewPanel({ api }: IDockviewPanelProps) {
  const model = useUi((s) => s.model);
  const author = useUi((s) => s.author);
  const setRing = useUi((s) => s.setReviewRing);
  const openDiagram = useUi((s) => s.openDiagram);
  const qc = useQueryClient();
  const { pending, commit, discard } = useSessionActions();
  const { data: review, error } = useQuery({
    queryKey: ["review", model],
    queryFn: ({ signal }) => getReview(model as string, signal),
    enabled: model !== null,
  });
  const { data: diagrams } = useQuery({
    queryKey: ["diagrams", model],
    queryFn: ({ signal }) => getDiagrams(model as string, signal),
    enabled: model !== null,
  });
  const [picked, setPicked] = useState<number | null>(null);
  const [diagram, setDiagram] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<number, string>>({});
  const { data: comments } = useComments();

  useEffect(() => api.setTitle(`Δ Review ${review?.pending ?? ""}`.trim()), [api, review?.pending]);
  // the ring goes with the review tab
  useEffect(() => () => setRing([]), [setRing]);

  const groups = review?.groups ?? [];
  const found = groups.flatMap((g) => g.changes.map((c) => ({ g, c })));
  const current = found.find((x) => x.c.serial === picked) ?? null;
  // a picked change gone (reverted, committed): nothing picked
  useEffect(() => {
    if (review && picked !== null && !current) {
      setPicked(null);
      setDiagram(null);
      setRing([]);
    }
  }, [review, picked, current, setRing]);

  if (error) return <div className="panel error">{errorMessage(error)}</div>;
  if (!review || model === null) return <div className="panel pad muted">Loading...</div>;

  const select = (g: Group, c: Change) => {
    setPicked(c.serial);
    setDiagram(c.diagrams[0] ?? null);
    setRing(g.guid ? [g.guid] : []);
  };
  const onRevert = async (c: Change) => {
    setErrors(({ [c.serial]: _, ...rest }) => rest);
    try {
      if (!review.session_id) return;
      await revertChange(model, c, review.session_id);
    } catch (e) {
      setErrors((x) => ({ ...x, [c.serial]: messageOf(e) }));
    }
    void qc.invalidateQueries();
  };
  const nameOf = (guid: string) =>
    diagrams?.find((d) => d.guid === guid)?.name ?? "(not in the model now)";

  return (
    <div className="panel review">
      <div className="rv-body">
        <div className="rv-list">
          <PackageBanner review={review} />
          <ChangeList
            review={review}
            author={author}
            selected={picked}
            errors={errors}
            comments={countsBySerial(comments ?? [], review.session_id ?? null)}
            onSelect={select}
            onRevert={(c) => void onRevert(c)}
          />
          <Problems review={review} />
        </div>
        <div className="rv-detail">
          {current ? (
            <section className="rv-section">
              <h3>Diagrams affected</h3>
              {current.c.diagrams.length === 0 ? (
                <div className="muted">None: the change shows on no diagram.</div>
              ) : (
                <div className="rv-diagrams">
                  {current.c.diagrams.map((d) => (
                    <div key={d} className={`rv-dia${d === diagram ? " on" : ""}`}>
                      <button type="button" className="rv-pick" onClick={() => setDiagram(d)}>
                        <KindIcon icon="diagram" /> {nameOf(d)}
                      </button>
                      <button
                        type="button"
                        className="small"
                        title="Open the diagram, the change's item ringed"
                        onClick={() => openDiagram(d)}
                      >
                        Open
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          ) : (
            review.pending > 0 && (
              <p className="muted">
                Pick a change to see the diagrams it affects, before and after.
              </p>
            )
          )}
          {current && review.session_id && (
            <Comments
              key={`c:${current.c.serial}`}
              title="Comments on this change"
              target={{ serial: current.c.serial, session_id: review.session_id }}
            />
          )}
          {current?.g.guid && (
            <Comments
              key={`g:${current.g.guid}`}
              title={`Comments on ${current.g.name ?? "this item"}`}
              target={{ guid: current.g.guid }}
            />
          )}
          {current && diagram && (
            <section className="rv-section">
              <h3>Before / after: {nameOf(diagram)}</h3>
              <BeforeAfter diagram={diagram} change={current.c.serial} />
            </section>
          )}
          {review.pending > 0 && <IdlDiff />}
        </div>
      </div>
      {author && review.session_id !== null && (
        <div className="rv-foot">
          <span className="muted">{pending} pending</span>
          <span className="spacer" />
          <button type="button" onClick={discard} disabled={pending === 0}>
            Discard
          </button>
          <button type="button" className="primary" onClick={commit}>
            Commit
          </button>
        </div>
      )}
    </div>
  );
}
