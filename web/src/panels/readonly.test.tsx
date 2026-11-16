import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useUi } from "../state";
import { NotesBox, SelectField, TextField } from "./fields";

// A server render reads a zustand store's initial state; this one reads the current state, so a test can set it.
vi.mock("../state", async (importOriginal) => {
  const real = await importOriginal<typeof import("../state")>();
  const store = real.useUi;
  const hook = <T,>(selector: (s: ReturnType<typeof store.getState>) => T) =>
    selector(store.getState());
  return { ...real, useUi: Object.assign(hook, store) };
});

const save = () => Promise.resolve();

const fields = () =>
  renderToStaticMarkup(
    <>
      <TextField label="Name" value="Store" save={save} />
      <NotesBox value="n" save={save} />
      <SelectField label="Kind" value="a" options={[{ value: "a", label: "A" }]} save={save} />
    </>,
  );

describe("fields on the review link", () => {
  afterEach(() => useUi.getState().setAuthor(false));

  it("are read-only until the server names the viewer the author", () => {
    expect(useUi.getState().author).toBe(false);
    const out = fields();
    expect(out).toMatch(/<input[^>]*aria-label="Name"[^>]*readOnly=""/);
    expect(out).toMatch(/<textarea[^>]*readOnly=""/);
    expect(out).toMatch(/<select[^>]*aria-label="Kind"[^>]*disabled=""/);
  });

  it("edit for the author", () => {
    useUi.getState().setAuthor(true);
    const out = fields();
    expect(out).not.toContain("readOnly");
    expect(out).not.toContain("disabled");
  });
});
