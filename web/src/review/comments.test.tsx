import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import {
  type Comment,
  CommentList,
  commenterName,
  countsBySerial,
  isAbout,
  NAME_KEY,
  storedName,
} from "./Comments";
import { ChangeList, PackageBanner, type Review } from "./ReviewPanel";

const memory = (init: Record<string, string> = {}) => {
  const data = { ...init };
  return {
    data,
    getItem: (k: string) => data[k] ?? null,
    setItem: (k: string, v: string) => {
      data[k] = v;
    },
  };
};

const blocked = {
  getItem: () => {
    throw new Error("blocked");
  },
  setItem: () => {
    throw new Error("blocked");
  },
};

const comment = (id: string, target: Comment["target"], text = "hm", author = "Ada"): Comment => ({
  id,
  target,
  author,
  at: "2026-11-16T10:00:00Z",
  text,
});

describe("commenterName", () => {
  it("asks once and keeps the name", () => {
    const store = memory();
    const ask = vi.fn(() => "  Ada ");
    expect(commenterName(ask, store)).toBe("Ada");
    expect(store.data[NAME_KEY]).toBe("Ada");
    expect(commenterName(ask, store)).toBe("Ada");
    expect(ask).toHaveBeenCalledTimes(1);
  });
  it("gives null when no name is given, and keeps nothing", () => {
    const store = memory();
    expect(commenterName(() => null, store)).toBeNull();
    expect(commenterName(() => "   ", store)).toBeNull();
    expect(store.data).toEqual({});
  });
  it("works with storage blocked: asks every time", () => {
    const ask = vi.fn(() => "Bob");
    expect(storedName(blocked)).toBeNull();
    expect(commenterName(ask, blocked)).toBe("Bob");
    expect(commenterName(ask, blocked)).toBe("Bob");
    expect(ask).toHaveBeenCalledTimes(2);
  });
});

describe("comment targets", () => {
  const onChange = comment("1", { serial: 3, session_id: "s1" });
  const onOther = comment("2", { serial: 3, session_id: "s0" });
  const onItem = comment("3", { guid: "{A}" });
  it("tells a change's comments from an item's", () => {
    expect(isAbout(onChange, { serial: 3, session_id: "s1" })).toBe(true);
    expect(isAbout(onOther, { serial: 3, session_id: "s1" })).toBe(false);
    expect(isAbout(onItem, { serial: 3, session_id: "s1" })).toBe(false);
    expect(isAbout(onItem, { guid: "{A}" })).toBe(true);
    expect(isAbout(onChange, { guid: "{A}" })).toBe(false);
  });
  it("counts the comments per change of the session only", () => {
    expect(countsBySerial([onChange, onOther, onItem, onChange], "s1")).toEqual({ 3: 2 });
    expect(countsBySerial([onChange], null)).toEqual({});
  });
});

describe("CommentList", () => {
  it("shows author, text (escaped) in order, or says there are none", () => {
    const out = renderToStaticMarkup(
      <CommentList
        comments={[
          comment("1", { guid: "{A}" }, "first <b>"),
          comment("2", { guid: "{A}" }, "second", "Bob"),
        ]}
      />,
    );
    expect(out).toContain("Ada");
    expect(out).toContain("first &lt;b&gt;");
    expect(out.indexOf("first")).toBeLessThan(out.indexOf("second"));
    expect(renderToStaticMarkup(<CommentList comments={[]} />)).toContain("No comments yet.");
  });
});

const review = (extra: Partial<Review> = {}): Review => ({
  groups: [
    {
      guid: "{S}",
      kind: "element",
      name: "Shop",
      icon: "struct",
      layout: false,
      change: "modified",
      changes: [
        {
          index: 0,
          serial: 1,
          actor: "ui",
          at: "2026-11-16T10:00:00Z",
          summary: "rename",
          op: "update_element",
          kind: "change",
          diagrams: [],
          effects: [],
        },
      ],
    },
  ],
  issues: [],
  warnings: [],
  outside_focus: [],
  pending: 1,
  session_id: "s1",
  ...extra,
});

describe("PackageBanner", () => {
  it("shows nothing for a live session", () => {
    expect(renderToStaticMarkup(<PackageBanner review={review()} />)).toBe("");
  });
  it("names the package under review", () => {
    const out = renderToStaticMarkup(
      <PackageBanner review={review({ package: "/tmp/x/rename-store/changes.yaml" })} />,
    );
    expect(out).toContain("rename-store/changes.yaml");
    expect(out).toContain("review only");
    expect(out).not.toContain('role="alert"');
  });
  it("names the operation that did not replay, as an alert", () => {
    const out = renderToStaticMarkup(
      <PackageBanner
        review={review({
          package: "c.yaml",
          failing: "op 2 update_element(el='{X}') failed: no element",
        })}
      />,
    );
    expect(out).toContain('role="alert"');
    expect(out).toContain("op 2 update_element");
  });
});

describe("ChangeList comments", () => {
  it("shows how many comments a change has", () => {
    const props = {
      review: review(),
      author: false,
      selected: null,
      errors: {},
      onSelect: () => {},
      onRevert: () => {},
    };
    expect(renderToStaticMarkup(<ChangeList {...props} comments={{ 1: 2 }} />)).toContain(
      "2 comments",
    );
    expect(renderToStaticMarkup(<ChangeList {...props} />)).not.toContain("comment");
  });
});
