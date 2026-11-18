import { describe, expect, test } from "vitest";
import type { Tool } from "../api/client";
import {
  cancelTool,
  clickWithTool,
  createOp,
  handleOp,
  hintText,
  IDLE,
  linkOp,
  NOTE_ONLY_LINKED,
  pickTool,
  placeAt,
} from "./connect";

const struct: Tool = {
  id: "idl:struct",
  label: "Struct",
  icon: "struct",
  kind: "element",
  op: "create_and_place",
  args: {
    diagram: "{D}",
    package: "{P}",
    type: "Class",
    stereotypes: ["DataElement", "idlStruct"],
  },
  verified: true,
  warns: [],
};
const note: Tool = {
  id: "note",
  label: "Note",
  icon: "note",
  kind: "note",
  op: "add_note",
  args: { diagram: "{D}" },
  verified: true,
  warns: [],
};
const assoc: Tool = {
  id: "connector:Association",
  label: "Association",
  icon: "other",
  kind: "connector",
  op: "connect",
  args: { type: "Association" },
  verified: true,
  warns: [],
};
const reply: Tool = {
  id: "message:reply",
  label: "Reply",
  icon: "other",
  kind: "connector",
  op: "create_message",
  args: { diagram: "{D}", kind: "reply" },
  verified: true,
  warns: [],
};
const A = { element: "{A}", note: false };
const B = { element: "{B}", note: false };
const N = { element: "{N}", note: true };
const O = { x: 0, y: 0 };

describe("tool state", () => {
  test("idle → armed → idle again on the same tool; Esc cancels", () => {
    const armed = pickTool(IDLE, struct);
    expect(armed).toEqual({ step: "armed", tool: struct });
    expect(pickTool(armed, struct)).toEqual(IDLE);
    expect(pickTool(armed, note)).toEqual({ step: "armed", tool: note });
    expect(cancelTool()).toEqual(IDLE);
  });

  test("an element tool places once at the click, then the tool is done", () => {
    const r = clickWithTool(pickTool(IDLE, struct), null, { x: 40, y: 50 });
    expect(r.state).toEqual(IDLE);
    expect(r.action).toEqual({ kind: "create", tool: struct, at: { x: 40, y: 50 } });
  });

  test("idle: a click does nothing", () => {
    expect(clickWithTool(IDLE, A, O)).toEqual({ state: IDLE, action: null });
  });

  test("connector tool: source, then target → one connect; empty canvas and the source itself wait", () => {
    const armed = pickTool(IDLE, assoc);
    expect(clickWithTool(armed, null, O)).toEqual({ state: armed, action: null });
    const picked = clickWithTool(armed, A, O);
    expect(picked).toEqual({ state: { step: "source", tool: assoc, source: A }, action: null });
    expect(clickWithTool(picked.state, A, O).action).toBeNull();
    expect(clickWithTool(picked.state, null, O).action).toBeNull();
    const done = clickWithTool(picked.state, B, O);
    expect(done.state).toEqual(IDLE);
    expect(done.action).toEqual({
      kind: "connect",
      op: { op: "connect", args: { source: "{A}", target: "{B}", type: "Association" } },
    });
  });

  test("connector tool onto a note links the note", () => {
    const picked = clickWithTool(pickTool(IDLE, assoc), A, O);
    expect(clickWithTool(picked.state, N, O).action).toEqual({
      kind: "connect",
      op: { op: "link_note", args: { note: "{N}", target: "{A}" } },
      notice: NOTE_ONLY_LINKED,
    });
  });

  test("the NoteLink tool onto a note: no notice", () => {
    const noteLink = { ...assoc, id: "connector:NoteLink", args: { type: "NoteLink" } };
    const picked = clickWithTool(pickTool(IDLE, noteLink), A, O);
    expect(clickWithTool(picked.state, N, O).action).toEqual({
      kind: "connect",
      op: { op: "link_note", args: { note: "{N}", target: "{A}" } },
    });
  });
});

describe("a connector tool with its own op (a sequence message)", () => {
  test("source, then target → one run of the tool's op with its args, the ends added", () => {
    const picked = clickWithTool(pickTool(IDLE, reply), A, O);
    expect(picked.state).toEqual({ step: "source", tool: reply, source: A });
    const done = clickWithTool(picked.state, B, O);
    expect(done.state).toEqual(IDLE);
    expect(done.action).toEqual({
      kind: "connect",
      op: {
        op: "create_message",
        args: { diagram: "{D}", kind: "reply", source: "{A}", target: "{B}" },
      },
    });
  });
  test("the same shape twice is a self message; a note is eaedit's to refuse; nothing waits", () => {
    const picked = clickWithTool(pickTool(IDLE, reply), A, O).state;
    expect(clickWithTool(picked, A, O).action).toEqual({
      kind: "connect",
      op: {
        op: "create_message",
        args: { diagram: "{D}", kind: "reply", source: "{A}", target: "{A}" },
      },
    });
    expect(linkOp(reply.args, A, N, reply.op)).toEqual({
      op: "create_message",
      args: { diagram: "{D}", kind: "reply", source: "{A}", target: "{N}" },
    });
    expect(clickWithTool(picked, null, O).action).toBeNull();
  });
  test("its hint names no class", () => {
    expect(hintText(pickTool(IDLE, reply), "p6")).toBe("Click the source.");
    expect(hintText({ step: "source", tool: reply, source: A }, "p6")).toBe(
      "Now click the target (Esc cancels).",
    );
  });
});

describe("handle", () => {
  test("release: Association; Shift: Generalization; onto a note: NoteLink", () => {
    expect(handleOp(A, B, false)).toEqual({
      op: "connect",
      args: { source: "{A}", target: "{B}", type: "Association" },
    });
    expect(handleOp(A, B, true)).toEqual({
      op: "connect",
      args: { source: "{A}", target: "{B}", type: "Generalization" },
    });
    expect(handleOp(A, N, true)).toEqual({
      op: "link_note",
      args: { note: "{N}", target: "{A}" },
    });
    expect(handleOp(N, A, false)).toEqual({
      op: "link_note",
      args: { note: "{N}", target: "{A}" },
    });
  });
  test("onto itself, onto nothing, or note to note: nothing", () => {
    expect(handleOp(A, A, false)).toBeNull();
    expect(handleOp(A, null, false)).toBeNull();
    expect(linkOp({ type: "Association" }, N, { element: "{M}", note: true })).toBeNull();
  });
});

describe("create", () => {
  test("an element tool's op: the tool's args and the point (snapped); eaedit names it", () => {
    expect(createOp(struct, { x: 41.3, y: -7 })).toEqual({
      op: "create_and_place",
      args: { ...struct.args, at: [40, -8] },
    });
  });
  test("a note tool's op: empty text at the point", () => {
    expect(createOp(note, { x: 10, y: 22 })).toEqual({
      op: "add_note",
      args: { diagram: "{D}", text: "", at: [12, 24] },
    });
  });
  test("placeAt snaps; past the corner stays past it (withRoom makes room)", () => {
    expect(placeAt({ x: -3, y: 9 })).toEqual([-4, 8]);
  });
});

describe("hint", () => {
  test("per tool state", () => {
    expect(hintText(IDLE, "data")).toBeNull();
    expect(hintText(pickTool(IDLE, struct), "data")).toBe(
      'Click on the canvas to place a new Struct in package "data".',
    );
    expect(hintText(pickTool(IDLE, assoc), "data")).toBe("Click the source class.");
    expect(hintText({ step: "source", tool: assoc, source: A }, "data")).toBe(
      "Now click the target class (Esc cancels).",
    );
  });
});
