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
 * A ref for an element and whether it has been on screen: IDL generation takes a second or two, so it is asked
 * for only once its block can be seen (and kept asking for while mounted).
 */
export function useVisible<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (seen || !el) return;
    if (typeof IntersectionObserver === "undefined") {
      setSeen(true);
      return;
    }
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setSeen(true);
    });
    io.observe(el);
    return () => io.disconnect();
  }, [seen]);
  return [ref, seen];
}

/** The "Generated IDL" block of an element or attribute, from the model's eaidl config; nothing without one. */
export function GeneratedIdl({ guid }: { guid: string }) {
  const layer = useIdlLayer();
  if (!layer) return null;
  return <IdlBlock guid={guid} />;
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
