import type { ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { type APIRequestContext, type Browser, expect, type Page, test } from "@playwright/test";
import { REVIEW_TOKEN, TOKEN, WRITE } from "./constants";
import { kill, modelCopy, serve } from "./serve";

const API = "/api/models/nafv4";
const STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}";
const FLEX_NAME = "{94C34A94-F3BE-4b45-93DA-124E424CDD55}";
const MISSING = "{00000000-0000-0000-0000-000000000000}";

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

/** A page of its own browser context (its own cookie: one role per browser), answering the name prompt. */
async function open(browser: Browser, url: string, name: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  page.on("dialog", (d) => d.accept(name));
  const me = page.waitForResponse((r) => r.url().endsWith("/api/me") && r.ok());
  await page.goto(url);
  await me;
  return page;
}

/** Open the review tab and pick the first change. */
async function pickChange(page: Page) {
  await page.locator(".bar:not(.bottom)").getByRole("button", { name: "Review…" }).click();
  const review = page.locator(".review");
  await expect(review).toBeVisible();
  await review.locator(".rv-op .rv-pick").first().click();
  return review;
}

async function comment(page: Page, title: string, text: string) {
  const box = page.getByRole("region", { name: title });
  await box.getByRole("textbox").fill(text);
  await box.getByRole("button", { name: "Comment" }).click();
  await expect(box.locator(".cm-item", { hasText: text })).toBeVisible();
  return box;
}

test.describe("comments on the shared server", () => {
  test.beforeEach(async ({ request }) => {
    await discard(request);
    const s = await request.post(`${API}/session?token=${TOKEN}`, {
      headers: WRITE,
      data: { focus: [], policy: "connected" },
    });
    expect(s.ok()).toBe(true);
    const r = await request.post(`${API}/ops?token=${TOKEN}`, {
      headers: WRITE,
      data: { op: "update_element", args: { el: STORE, name: "Shop" } },
    });
    expect(r.ok(), await r.text()).toBe(true);
  });
  test.afterEach(async ({ request }) => discard(request));

  test("author and reviewer comment on a change and an element; each sees the other's live", async ({
    browser,
  }) => {
    const stamp = Date.now();
    const author = await open(browser, `/?token=${TOKEN}`, "Ada");
    const reviewer = await open(browser, `/?token=${REVIEW_TOKEN}`, "Rev");
    await pickChange(author);
    await pickChange(reviewer);

    const asked = `Why Shop? ${stamp}`;
    await comment(reviewer, "Comments on this change", asked);
    // the author's review shows it without a reload (event `comment`), with the reviewer's name
    const onChange = author.getByRole("region", { name: "Comments on this change" });
    await expect(onChange.locator(".cm-item", { hasText: asked })).toContainText("Rev");
    await expect(author.locator(".rv-op .rv-cc")).toContainText("1 comment");

    const answered = `Shops sell things ${stamp}`;
    await comment(author, "Comments on Shop", answered);
    const onShop = reviewer.getByRole("region", { name: "Comments on Shop" });
    await expect(onShop.locator(".cm-item", { hasText: answered })).toContainText("Ada");
    // the name was asked once and kept: a second comment needs no prompt
    let prompted = 0;
    reviewer.on("dialog", () => prompted++);
    await comment(reviewer, "Comments on Shop", `Fair ${stamp}`);
    expect(prompted).toBe(0);
    await author.context().close();
    await reviewer.context().close();
  });
});

/** A server of its own, on a review-only session of a change package. */
const PORT = 8801;
const BASE = `http://127.0.0.1:${PORT}`;

/** A package made on another copy of the model: op 2 names an element this model does not have. */
function writePackage(dir: string): string {
  const folder = join(dir, "rename-store");
  mkdirSync(folder);
  const op = (serial: number, el: string, args: string) =>
    `- op: update_element\n  serial: ${serial}\n  at: '2026-11-16 10:00:0${serial}'\n  args: {el: '${el}', ${args}}\n  created: []\n  actor: ui\n`;
  const changes = join(folder, "changes.yaml");
  writeFileSync(
    changes,
    "eaedit: 1\nsource: nafv4.qea\nauthor: colleague\nfollow_ons: 2\nnext_serial: 4\nsession_id: e2e-package\nops:\n" +
      op(1, STORE, "name: Shop") +
      op(2, MISSING, "name: Gone") +
      op(3, FLEX_NAME, "notes: later"),
  );
  return changes;
}

test("--review: the package's ops replay read-only, the failing op is named, comments go beside it", async ({
  browser,
  request,
}) => {
  test.setTimeout(150_000);
  const { dir, model } = modelCopy();
  let server: ChildProcess | undefined;
  try {
    const changes = writePackage(dir);
    const before = readFileSync(model);
    server = await serve(model, PORT, ["--review", changes]);
    const page = await open(browser, `${BASE}/?token=${TOKEN}`, "Colleague");
    const bar = page.locator(".bar:not(.bottom)");
    await expect(bar).toContainText("read-only");
    await expect(bar.getByRole("button", { name: "Commit" })).toHaveCount(0);

    const review = await pickChange(page);
    await expect(review.locator(".rv-pkg")).toContainText("rename-store/changes.yaml");
    await expect(review.locator(".rv-failing")).toContainText("op 2 update_element");
    await expect(review.locator(".rv-grp")).toHaveCount(1);
    await expect(review.locator(".rv-grp").first()).toContainText("Shop");
    await expect(review.getByRole("button", { name: "Revert" })).toHaveCount(0);
    await comment(page, "Comments on this change", "Looks right");

    const side = join(dir, "rename-store", "changes.comments.yaml");
    expect(readFileSync(side, "utf-8")).toContain("Looks right");
    // the holder of the first token is a reviewer too: no commit, no edit
    const commit = await request.post(`${BASE}${API}/session/commit?token=${TOKEN}`, {
      headers: WRITE,
    });
    expect(commit.status()).toBe(403);
    const edit = await request.post(`${BASE}${API}/ops?token=${TOKEN}`, {
      headers: WRITE,
      data: { op: "update_element", args: { el: STORE, name: "X" } },
    });
    expect(edit.status()).toBe(403);
    expect(existsSync(join(dir, "eaedit-out", "working.yaml"))).toBe(false);
    expect(readFileSync(model).equals(before)).toBe(true);
    await page.context().close();
  } finally {
    if (server && server.exitCode === null) {
      const exited = new Promise((r) => server?.once("exit", r));
      kill(server);
      await exited;
    }
    rmSync(dir, { recursive: true, force: true });
  }
});
