import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import {
  Cancelled,
  cardText,
  commitDraft,
  type Draft,
  display,
  formatMultiplicity,
  IDLE,
  keyAction,
  onValue,
  parseMultiplicity,
  retype,
  revertDraft,
  sameCard,
  sameMultiplicity,
  settle,
  tagSuggestions,
  typeDraft,
} from "./fields";

describe("multiplicity", () => {
  it.each([
    ["", "1", "1"],
    ["1", "1", "1"],
    ["0..1", "0", "1"],
    ["*", "0", "*"],
    ["0..*", "0", "*"],
    ["1..5", "1", "5"],
    [" 2 ", "2", "2"],
    ["1..*", "1", "*"],
  ])("parses %j", (text, lower, upper) => {
    expect(parseMultiplicity(text)).toEqual({ lower, upper });
  });

  it.each(["a..b", "1..", "..2", "x", "5..1", "*..1", "1..2..3"])("refuses %j", (text) => {
    const r = parseMultiplicity(text);
    expect("error" in r && r.error).toMatch(/multiplicity/);
  });

  it("formats as EA shows it", () => {
    expect(formatMultiplicity("1", "1")).toBe("1");
    expect(formatMultiplicity("0", "*")).toBe("0..*");
    expect(formatMultiplicity(null, null)).toBe("");
    expect(formatMultiplicity("0", null)).toBe("0..");
  });
});

describe("keys", () => {
  it("Enter commits a line, Esc reverts", () => {
    expect(keyAction("Enter", { multiline: false, mod: false })).toBe("commit");
    expect(keyAction("Escape", { multiline: false, mod: false })).toBe("revert");
    expect(keyAction("a", { multiline: false, mod: false })).toBeNull();
  });
  it("Enter is a new line in notes; Ctrl+Enter commits them", () => {
    expect(keyAction("Enter", { multiline: true, mod: false })).toBeNull();
    expect(keyAction("Enter", { multiline: true, mod: true })).toBe("commit");
    expect(keyAction("Escape", { multiline: true, mod: false })).toBe("revert");
  });
});

describe("field commit", () => {
  const typed = (text: string): Draft => typeDraft(IDLE, text);

  it("shows the model value until typed", () => {
    expect(display(IDLE, "Store")).toBe("Store");
    expect(display(typed("Shop"), "Store")).toBe("Shop");
  });

  it("does not save an unchanged value", async () => {
    const save = vi.fn();
    expect(await commitDraft(IDLE, "Store", save)).toEqual(IDLE);
    expect(await commitDraft(typed("Store"), "Store", save)).toEqual(IDLE);
    expect(save).not.toHaveBeenCalled();
  });

  it("saves, keeps the typed text until the model value moves", async () => {
    const save = vi.fn().mockResolvedValue(undefined);
    const d = await commitDraft(typed("Shop"), "Store", save);
    expect(save).toHaveBeenCalledWith("Shop");
    expect(d.error).toBeNull();
    expect(display(d, "Store")).toBe("Shop");
    expect(onValue(d)).toEqual(IDLE);
    expect(display(onValue(d), "Shop")).toBe("Shop");
  });

  it("keeps the typed text and shows eaedit's message on failure", async () => {
    const save = vi.fn().mockRejectedValue(new ApiError(400, "outside the focus"));
    const d = await commitDraft(typed("Shop"), "Store", save);
    expect(display(d, "Store")).toBe("Shop");
    expect(d.error).toBe("outside the focus");
    // a model refresh does not throw the user's text away
    expect(onValue(d)).toBe(d);
  });

  it("Esc reverts to the model value and clears the error", async () => {
    const save = vi.fn().mockRejectedValue(new ApiError(400, "no"));
    const d = await commitDraft(typed("Shop"), "Store", save);
    const r = revertDraft();
    expect(r).toEqual(IDLE);
    expect(display(r, "Store")).toBe("Store");
    expect(d.error).toBe("no");
  });

  it("a local refusal (validate) is shown without saving", async () => {
    const save = vi.fn();
    const d = await commitDraft(typed("a..b"), "1", save, (t) =>
      "error" in parseMultiplicity(t) ? "bad multiplicity" : null,
    );
    expect(save).not.toHaveBeenCalled();
    expect(d.error).toBe("bad multiplicity");
    expect(display(d, "1")).toBe("a..b");
  });
});

describe("retype", () => {
  const linked = { guid: "{A}", name: "store", type: "Store", link: "linked" as const };
  const answer = (deletes: string[]) => {
    const cancel = vi.fn(async () => undefined);
    return { cancel, preview: vi.fn(async () => ({ warnings: [], touched: [], deletes, cancel })) };
  };
  const setup = (ok = true) => {
    const confirm = vi.fn(() => ok);
    vi.stubGlobal("window", { confirm, alert: vi.fn() });
    const update = vi.fn(async (_: Record<string, unknown>) => "ok");
    return { confirm, update };
  };
  afterEach(() => vi.unstubAllGlobals());

  it("sends the typed text (trimmed): the server resolves it", async () => {
    const { confirm, update } = setup();
    const { preview } = answer([]);
    await retype({ ...linked, link: "unlinked" }, " Identifier ", preview, update);
    expect(preview).not.toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
    expect(update).toHaveBeenCalledWith({ type: "Identifier" });
  });

  it("asks before a retype that deletes the association", async () => {
    const { confirm, update } = setup();
    const { preview, cancel } = answer(["{C}"]);
    await retype(linked, "long", preview, update);
    expect(preview).toHaveBeenCalledWith({ attr: "{A}", type: "long" });
    expect(confirm).toHaveBeenCalledWith(
      "Retyping store to long deletes its association to Store. Continue?",
    );
    expect(update).toHaveBeenCalledWith({ type: "long" });
    expect(cancel).not.toHaveBeenCalled();
  });

  it("names what the server knows, never null", async () => {
    const { confirm } = setup();
    await retype({ ...linked, name: null, type: null }, "long", answer(["{C}"]).preview, vi.fn());
    expect(confirm).toHaveBeenCalledWith(
      "Retyping the attribute to long deletes its association to its type. Continue?",
    );
  });

  it("does nothing when the user cancels, and lets go of a session the preview opened", async () => {
    const { update } = setup(false);
    const { preview, cancel } = answer(["{C}"]);
    await expect(retype(linked, "long", preview, update)).rejects.toBeInstanceOf(Cancelled);
    expect(update).not.toHaveBeenCalled();
    expect(cancel).toHaveBeenCalledOnce();
  });

  it("does not ask when nothing would be deleted", async () => {
    const { confirm, update } = setup();
    await retype(linked, "X", answer([]).preview, update);
    expect(confirm).not.toHaveBeenCalled();
    expect(update).toHaveBeenCalledWith({ type: "X" });
  });

  it("a cancelled save drops the draft, with no error", async () => {
    const d = await commitDraft(typeDraft(IDLE, "long"), "Store", async () => {
      throw new Cancelled();
    });
    expect(d).toEqual(IDLE);
  });
});

describe("review fixes", () => {
  it("an answer does not overwrite text typed while the op was in flight", () => {
    const sent = typeDraft(IDLE, "Shop");
    const result: Draft = { text: "Shop", error: null, saved: true };
    expect(settle(sent, sent, result)).toBe(result);
    const later = typeDraft(sent, "Shopping");
    expect(settle(later, sent, result)).toBe(later);
  });

  it("an equal value by the field's own rule sends nothing", async () => {
    const save = vi.fn();
    const same = (t: string) => sameMultiplicity(t, "0", "*");
    expect(await commitDraft(typeDraft(IDLE, " * "), "0..*", save, undefined, same)).toEqual(IDLE);
    expect(save).not.toHaveBeenCalled();
    expect(sameMultiplicity("1", "1", "1")).toBe(true);
    expect(sameMultiplicity("", "1", "1")).toBe(true);
    expect(sameMultiplicity("1", null, null)).toBe(false);
    expect(sameMultiplicity("a..b", "1", "1")).toBe(false);
  });

  it("connector cards use the attribute parser; empty clears", () => {
    expect(cardText("0..*")).toEqual({ card: "0..*" });
    expect(cardText("*")).toEqual({ card: "0..*" });
    expect(cardText("1..1")).toEqual({ card: "1" });
    expect(cardText("")).toEqual({ card: "" });
    expect("error" in cardText("x..y")).toBe(true);
    expect(sameCard("1", "1..1")).toBe(true);
    expect(sameCard("0..1", "1")).toBe(false);
  });
});

describe("tag suggestions", () => {
  const tag = (name: string, extra = {}) => ({
    name,
    default: null,
    enum: null,
    type: null,
    ...extra,
  });
  const cat = [
    {
      fqname: "P::S",
      name: "S",
      tags: [tag("kind", { default: "a" }), tag("ref"), tag("mode", { enum: ["x", "y"] })],
    },
    { fqname: "P::Other", name: "Other", tags: [tag("elsewhere")] },
  ];
  it("lists only the tags the item has; offers its stereotypes' other tags to add, with their suggestions", () => {
    const { rows, offer, defs } = tagSuggestions(cat, ["P::S"], { ref: "r", own: "o" });
    expect(rows).toEqual(["ref", "own"]);
    expect(offer.map((t) => t.name)).toEqual(["kind", "mode"]);
    expect(defs.get("kind")?.default).toBe("a");
    expect(defs.has("elsewhere")).toBe(false);
  });
  it("matches a stereotype by its bare name too", () => {
    expect(tagSuggestions(cat, ["S"], {}).offer.map((t) => t.name)).toEqual([
      "kind",
      "ref",
      "mode",
    ]);
  });
});
