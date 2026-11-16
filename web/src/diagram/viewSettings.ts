import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { getViewSettings, putViewSettings, type ViewSettings } from "../api/client";
import { flash, messageOf } from "../panels/fields";
import { useUi } from "../state";

export const DEFAULT_VIEW: ViewSettings = { separate: [], notes_on_shapes: false };

/** The settings with bundle pair `pair` (see `pairKey`) drawn separately, or bundled again. */
export function toggleSeparate(v: ViewSettings, pair: string): ViewSettings {
  const separate = v.separate.includes(pair)
    ? v.separate.filter((k) => k !== pair)
    : [...v.separate, pair];
  return { ...v, separate };
}

/**
 * One diagram's view settings, kept by the server next to the model (shared by every tab; a `view` event
 * refreshes them), and `save` to change them: shown at once, then the server's answer, or back on failure.
 */
export function useViewSettings(diagram: string | undefined) {
  const model = useUi((s) => s.model);
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ["view", model, diagram],
    queryFn: ({ signal }) => getViewSettings(model as string, diagram as string, signal),
    enabled: model !== null && !!diagram,
  });
  const save = useCallback(
    async (change: (v: ViewSettings) => ViewSettings) => {
      if (model === null || !diagram) return;
      const queryKey = ["view", model, diagram];
      const next = change(qc.getQueryData<ViewSettings>(queryKey) ?? DEFAULT_VIEW);
      qc.setQueryData(queryKey, next);
      // a reviewer's change stays in this page: the server keeps the author's settings only
      if (!useUi.getState().author) return;
      try {
        qc.setQueryData(queryKey, await putViewSettings(model, diagram, next));
      } catch (e) {
        flash(`view settings not saved: ${messageOf(e)}`);
        qc.invalidateQueries({ queryKey });
      }
    },
    [model, diagram, qc],
  );
  return { settings: data ?? DEFAULT_VIEW, save };
}
