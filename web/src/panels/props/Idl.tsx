import { useQuery } from "@tanstack/react-query";
import { type RefObject, useEffect, useRef, useState } from "react";
import { errorMessage, getItemIdl, getModels } from "../../api/client";
import { useUi } from "../../state";
import { Section } from "../fields";

/** Whether the model has an eaidl config attached (the IDL layer): without one there is no IDL to show. */
export function useIdlLayer() {
  const model = useUi((s) => s.model);
  const { data } = useQuery({ queryKey: ["models"], queryFn: ({ signal }) => getModels(signal) });
  return data?.find((x) => x.name === model)?.layers.includes("IDL") ?? false;
}

/**
 * A ref for an element and whether it is on screen now: IDL generation takes a second or two, so it is asked for
 * (and asked again after a change) only while its block can be seen.
 */
export function useVisible<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const io = new IntersectionObserver((entries) => {
      const last = entries[entries.length - 1];
      if (last) setVisible(last.isIntersecting);
    });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return [ref, visible];
}

/** The "Generated IDL" block of an element or attribute, from the model's eaidl config; nothing without one. */
export function GeneratedIdl({ guid }: { guid: string }) {
  const layer = useIdlLayer();
  if (!layer) return null;
  // keyed by item: a new item starts unseen, with its own visibility
  return <IdlBlock key={guid} guid={guid} />;
}

function IdlBlock({ guid }: { guid: string }) {
  const model = useUi((s) => s.model);
  const [ref, visible] = useVisible<HTMLDivElement>();
  const { data, error } = useQuery({
    queryKey: ["idl", model, guid],
    queryFn: ({ signal }) => getItemIdl(model as string, guid, signal),
    enabled: model !== null && visible,
  });
  if (data && !data.available) return null;
  return (
    <div ref={ref} className="idl-block">
      <Section title="Generated IDL">
        {data?.config && <span className="muted idl-config">{data.config}</span>}
      </Section>
      {error ? (
        <div className="error">{errorMessage(error)}</div>
      ) : !data ? (
        <div className="idl muted">Generating IDL…</div>
      ) : data.error ? (
        <div className="error idl-error">{data.error}</div>
      ) : data.text ? (
        <div className="idl">{data.text}</div>
      ) : (
        <div className="muted">No IDL of its own.</div>
      )}
    </div>
  );
}
