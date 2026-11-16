import { useQuery } from "@tanstack/react-query";
import { errorMessage, getReviewIdl, type IdlReview } from "../api/client";
import { useIdlLayer, useVisible } from "../panels/props/Idl";
import { useUi } from "../state";

type Diff = IdlReview["diffs"][number];

/** A unified diff line's class: added, removed, a hunk header, or context (the file headers count as context). */
function lineClass(line: string): string | undefined {
  if (line.startsWith("+++") || line.startsWith("---")) return "file";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  if (line.startsWith("@@")) return "hunk";
  return undefined;
}

/** The IDL diff per eaidl config, unified, added lines green and removed ones red; eaidl's error when it failed. */
export function IdlDiffView({ diffs }: { diffs: Diff[] }) {
  return (
    <>
      {diffs.map((d) => (
        <div key={d.config} className="rv-idl">
          <div className="rv-idl-config muted">{d.config}</div>
          {d.error ? (
            <div className="error idl-error">{d.error}</div>
          ) : d.unified.trim() === "" ? (
            <div className="idl muted">(no IDL change)</div>
          ) : (
            <div className="idl diff">
              {d.unified
                .replace(/\n$/, "")
                .split("\n")
                .map((line, i) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: lines of a fixed text, never reordered
                  <div key={i} className={lineClass(line)}>
                    {line || " "}
                  </div>
                ))}
            </div>
          )}
        </div>
      ))}
    </>
  );
}

/** The review's IDL diff section: only with an eaidl config attached, generated once the section is seen. */
export function IdlDiff() {
  const layer = useIdlLayer();
  if (!layer) return null;
  return <IdlDiffSection />;
}

function IdlDiffSection() {
  const model = useUi((s) => s.model);
  const [ref, visible] = useVisible<HTMLElement>();
  const { data, error } = useQuery({
    queryKey: ["idl", model, "review"],
    queryFn: ({ signal }) => getReviewIdl(model as string, signal),
    enabled: model !== null && visible,
  });
  if (data && !data.available) return null;
  return (
    <section ref={ref} className="rv-section">
      <h3>IDL diff</h3>
      {error ? (
        <div className="error">{errorMessage(error)}</div>
      ) : !data ? (
        <div className="idl muted">Generating IDL…</div>
      ) : data.diffs.length === 0 ? (
        <div className="muted">No session open.</div>
      ) : (
        <IdlDiffView diffs={data.diffs} />
      )}
    </section>
  );
}
