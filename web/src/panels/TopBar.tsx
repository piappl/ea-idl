import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import {
  commitSession,
  discardSession,
  errorMessage,
  getItem,
  getModels,
  getSession,
} from "../api/client";
import { type AgentEdit, useUi } from "../state";
import { nextChoice, type ThemeChoice, useTheme } from "../theme";
import { changes, resume, StaleAlert } from "./StaleAlert";
import { widenFocus } from "./widen";

const LAYER_TIPS: Record<string, string> = {
  NAFv4: "NAFv4 MDG detected in model",
  IDL: "An eaidl config is attached: IDL views and shorthands enabled",
};

/**
 * Commit and Discard of the open session, each confirmed with the change count shown (the server refuses when the
 * count moved since): the top bar's and the review screen's.
 */
export function useSessionActions() {
  const model = useUi((s) => s.model);
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ["models"],
    queryFn: ({ signal }) => getModels(signal),
  });
  const { data: session } = useQuery({
    queryKey: ["session", model],
    queryFn: ({ signal }) => getSession(model as string, signal),
    enabled: model !== null,
  });
  const file =
    data
      ?.find((m) => m.name === model)
      ?.path.split(/[\\/]/)
      .pop() ?? "";
  const pending = session?.pending ?? 0;
  const refresh = () => queryClient.invalidateQueries();
  const fail = (e: unknown) => window.alert(errorMessage(e));

  const commit = async () => {
    if (model === null) return;
    if (pending === 0) return window.alert("Nothing to commit.");
    if (!window.confirm(`Commit ${changes(pending)} to ${file}?`)) return;
    try {
      await commitSession(model, pending);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  const discard = async () => {
    if (model === null || pending === 0) return;
    if (!window.confirm(`Discard ${changes(pending)}?`)) return;
    try {
      await discardSession(model, pending);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  // changes saved by an earlier server run, not resumed yet: resume them or drop them (the author decides)
  const author = useUi((s) => s.author);
  const saved = author && session && !session.open ? session.saved : 0;
  const resumeSaved = async () => {
    if (model === null) return;
    try {
      await resume(model);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  const discardSaved = async () => {
    if (model === null || saved === 0) return;
    if (!window.confirm(`Discard ${changes(saved)} saved from an earlier session?`)) return;
    try {
      await discardSession(model, saved);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  return { pending, commit, discard, refresh, fail, saved, resumeSaved, discardSaved };
}

/** The agent chip's text: how many items its latest edit touched, or that it took its last edit back. */
export function agentText(agent: AgentEdit): string {
  const { client, count } = agent;
  if (count === 0) return `agent ${client} took back its last edit`;
  if (count === null) return `agent ${client} edited the model`;
  return `agent ${client} edited ${count} item${count === 1 ? "" : "s"}`;
}

export function TopBar() {
  const queryClient = useQueryClient();
  const model = useUi((s) => s.model);
  const setModel = useUi((s) => s.setModel);
  const { data, error } = useQuery({
    queryKey: ["models"],
    queryFn: ({ signal }) => getModels(signal),
  });
  const { data: session } = useQuery({
    queryKey: ["session", model],
    queryFn: ({ signal }) => getSession(model as string, signal),
    enabled: model !== null,
  });
  const focusGuid = session?.open ? session.focus[0] : undefined;
  const { data: focusItem } = useQuery({
    queryKey: ["item", model, focusGuid],
    queryFn: ({ signal }) => getItem(model as string, focusGuid as string, signal),
    enabled: model !== null && focusGuid !== undefined,
  });

  useEffect(() => {
    if (data && data.length > 0 && !data.some((m) => m.name === model)) {
      setModel((data.find((m) => m.default) ?? data[0]).name);
    }
  }, [data, model, setModel]);

  const current = data?.find((m) => m.name === model);
  const file = current?.path.split(/[\\/]/).pop() ?? "";
  const { pending, commit, discard, refresh, fail, saved, resumeSaved, discardSaved } =
    useSessionActions();
  const openReview = useUi((s) => s.openReview);
  const agent = useUi((s) => s.agent);
  // a reviewer (the read-only review link) sees the session but neither commits, discards, resumes nor widens it
  const author = useUi((s) => s.author);
  // changes saved by a session that is not open (the server restarted): resume or discard them
  // A session's scope is fixed when it opens, so widening re-opens it, replaying its changes (see widenFocus).
  const widen = async () => {
    if (model === null) return;
    try {
      await widenFocus(model);
    } catch (e) {
      fail(e);
    }
    refresh();
  };
  const focused = session?.open && session.focus.length > 0;
  return (
    <div className="bar">
      <span className="brand">eaedit</span>
      {data && (
        <select
          value={model ?? ""}
          onChange={(e) => {
            const edited = useUi.getState().editedTexts.length;
            if (
              edited > 0 &&
              !window.confirm(
                `${edited} text tab(s) hold edits not applied; switching models loses them. Switch?`,
              )
            ) {
              return;
            }
            setModel(e.target.value);
          }}
          aria-label="Model"
          // an agent may have opened a model since the list was fetched
          onMouseDown={() => void queryClient.refetchQueries({ queryKey: ["models"] })}
          onFocus={() => void queryClient.refetchQueries({ queryKey: ["models"] })}
        >
          {data.map((m) => (
            <option key={m.name} value={m.name}>
              {m.name}
            </option>
          ))}
        </select>
      )}
      {error && <span className="error">{errorMessage(error)}</span>}
      {current && (
        <b className="file" title={current.path}>
          {file}
        </b>
      )}
      {current?.layers.map((l) => (
        <span key={l} className="chip on" title={LAYER_TIPS[l] ?? l}>
          {l}
        </span>
      ))}
      {author ? (
        <span className="chip">local · single user</span>
      ) : (
        <span
          className="chip"
          title="Opened from the review link: you can look at everything, change nothing"
        >
          review link · read-only
        </span>
      )}
      {session?.open &&
        (focused && !author ? (
          <span className="chip focus" title="The session's edits are limited to this package">
            focus: {focusItem?.name ?? "…"} · {session.policy ?? "connected"}
          </span>
        ) : focused ? (
          <button
            type="button"
            className="chip focus"
            title="Edits are limited to this package. Click to widen to the whole model (pending changes are kept)."
            onClick={widen}
          >
            focus: {focusItem?.name ?? "…"} · {session.policy ?? "connected"}
          </button>
        ) : (
          <span className="chip" title="Edits are allowed anywhere in the model">
            whole model
          </span>
        ))}
      {session?.open && session.follow_ons === 0 && (
        <span
          className="chip"
          title="This session was resumed from a change file written before linked associations followed their attributes: renaming, retyping or deleting a linked attribute leaves its association as it is, and renaming a class leaves the type text of the attributes it types as it is."
        >
          old change file: follow-ons off
        </span>
      )}
      {session?.open && session.follow_ons === 1 && (
        <span
          className="chip"
          title="This session was resumed from a change file written before a class rename followed into the type text of the attributes it types: renaming a class leaves their type text as it is."
        >
          old change file: rename follow-on off
        </span>
      )}
      <span className="spacer" />
      {agent && (
        <button
          type="button"
          className="chip on"
          title="An agent changed the model: open the review"
          onClick={openReview}
        >
          {agentText(agent)}
        </button>
      )}
      {pending > 0 && (
        <button
          type="button"
          className="pending"
          title="Open the review of the pending changes"
          onClick={openReview}
        >
          ● {pending} pending
        </button>
      )}
      <StaleAlert />
      {/* when stale, the alert's Replay button sits next to Discard: the two ways on */}
      {saved > 0 && (
        <>
          <button type="button" className="primary" onClick={resumeSaved}>
            Resume {changes(saved).replace(" ", " saved ")}
          </button>
          <button type="button" onClick={discardSaved}>
            Discard them
          </button>
        </>
      )}
      <ThemeSwitch />
      <button type="button" onClick={openReview} title="Review the pending changes">
        Review…
      </button>
      {author && (
        <>
          <button type="button" onClick={discard} disabled={pending === 0}>
            Discard
          </button>
          <button type="button" className="primary" onClick={commit}>
            Commit
          </button>
        </>
      )}
    </div>
  );
}

const THEME_LABEL: Record<ThemeChoice, string> = {
  auto: "◐ Auto",
  light: "☀ Light",
  dark: "☾ Dark",
};
const THEME_TIP: Record<ThemeChoice, string> = {
  auto: "Theme: follows the system",
  light: "Theme: light",
  dark: "Theme: dark",
};

/** Auto / Light / Dark: one click moves to the next; the browser remembers the choice. */
function ThemeSwitch() {
  const choice = useTheme((s) => s.choice);
  const setChoice = useTheme((s) => s.setChoice);
  const next = nextChoice(choice);
  return (
    <button
      type="button"
      className="theme-switch"
      aria-label={`${THEME_TIP[choice]}. Switch to ${next}`}
      title={`${THEME_TIP[choice]}. Click for ${next}.`}
      onClick={() => setChoice(next)}
    >
      {THEME_LABEL[choice]}
    </button>
  );
}
