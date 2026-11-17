import { ViewportPortal } from "@xyflow/react";
import type { MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent } from "react";
import { type DrawnMessage, messagePath, SELF_LOOP_H } from "./sequence";

/** What a message lets the user do on the canvas; without it (the review) the messages are only drawn. */
export type MessageEdit = {
  pick: (guid: string) => void;
  menu: (guid: string, e: ReactMouseEvent) => void;
  /** The message was pressed: a vertical drag moves it in the order. */
  startDrag: (guid: string, e: ReactPointerEvent) => void;
  /** The message being dragged, drawn faded. */
  dragging: string | null;
};

/** The closed head the server renderer draws on every message (12 x 8), its tip at (x, y), pointing `dir`. */
const head = (x: number, y: number, dir: number) =>
  `${x},${y} ${x - dir * 12},${y - 4} ${x - dir * 12},${y + 4}`;

/**
 * A sequence diagram's messages, over the lifelines: each a horizontal arrow (a reply dashed, a self message a
 * small loop) with its label above and its return value below, as the server renderer draws them.
 */
export function SequenceMessages({
  messages,
  edit,
}: {
  messages: readonly DrawnMessage[];
  edit?: MessageEdit | null;
}) {
  if (messages.length === 0) return null;
  return (
    <ViewportPortal>
      <svg className="dg-messages" aria-label="Messages" role="img">
        {messages.map((m) => {
          const { msg } = m;
          const endY = m.self ? m.y + SELF_LOOP_H : m.y;
          const dir = m.self ? -1 : m.x2 >= m.x1 ? 1 : -1;
          const mid = (m.x1 + m.x2) / 2;
          const d = messagePath(m);
          const cls = [
            "dg-message",
            msg.kind,
            m.selected ? "selected" : "",
            edit?.dragging === msg.guid ? "dragging" : "",
            m.className ?? "",
            "nodrag nopan",
          ]
            .filter(Boolean)
            .join(" ");
          return (
            <g
              key={msg.guid}
              className={cls}
              data-guid={msg.guid}
              data-order={msg.order}
              data-y={m.y}
            >
              <title>{`${msg.order}: ${msg.label || msg.name || "message"}`}</title>
              <path className="dg-message-line" d={d} />
              <polygon className="dg-message-head" points={head(m.x2, endY, dir)} />
              {msg.label && (
                <text
                  x={m.self ? m.x1 + 4 : mid}
                  y={m.y - 4}
                  textAnchor={m.self ? "start" : "middle"}
                >
                  {msg.label}
                </text>
              )}
              {msg.returns && (
                <text x={mid} y={m.y + 11} textAnchor="middle">
                  {msg.returns}
                </text>
              )}
              {edit && (
                // biome-ignore lint/a11y/noStaticElementInteractions: a mouse shortcut; the properties pane shows the same message
                <path
                  className="dg-message-hit"
                  d={d}
                  onPointerDown={(e) => {
                    if (e.button !== 0) return;
                    e.stopPropagation();
                    edit.startDrag(msg.guid, e);
                  }}
                  onClick={(e) => {
                    e.stopPropagation();
                    edit.pick(msg.guid);
                  }}
                  onContextMenu={(e) => {
                    e.stopPropagation();
                    edit.menu(msg.guid, e);
                  }}
                />
              )}
            </g>
          );
        })}
      </svg>
    </ViewportPortal>
  );
}
