import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { REVIEW_TOKEN, TOKEN, WRITE } from "./constants";
import { mcpClient } from "./mcp-client";

const API = "/api/models/nafv4";
const STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}";

const row = (page: Page, name: string, kind = "package") =>
  page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: new RegExp(`^${name}$`) }) })
    .filter({ has: page.locator(`.ico.${kind}`) })
    .first();

async function expand(page: Page, name: string) {
  const item = row(page, name);
  await expect(item).toBeVisible();
  if ((await item.getAttribute("aria-expanded")) !== "true") {
    await item.locator(".twisty").click();
    await expect(item).toHaveAttribute("aria-expanded", "true");
  }
}

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => {
  await discard(request);
  // the author renames Store: a pending change for the reviewer to look at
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

test("the review link: browse, read and review, but no toolbox, no Commit, read-only properties", async ({
  page,
}) => {
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/") && r.method() !== "GET") writes.push(`${r.method()} ${r.url()}`);
  });
  const me = page.waitForResponse((r) => r.url().endsWith("/api/me") && r.ok());
  await page.goto(`/?token=${REVIEW_TOKEN}`);
  expect(await (await me).json()).toEqual({ role: "reviewer" });
  const bar = page.locator(".bar:not(.bottom)");
  await expect(bar).toContainText("review link · read-only");
  await expect(bar).toContainText("1 pending");
  await expect(bar.getByRole("button", { name: "Commit" })).toHaveCount(0);
  await expect(bar.getByRole("button", { name: "Discard" })).toHaveCount(0);

  // the properties of the renamed struct: shown, not editable
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Shop", "struct").click();
  const name = page.locator(".props .ptitle input[aria-label='Name']");
  await expect(name).toHaveValue("Shop");
  await expect(name).toHaveAttribute("readonly", "");
  await expect(page.locator(".props textarea").first()).toHaveAttribute("readonly", "");
  await expect(page.locator(".props").getByRole("button", { name: "+ row" })).toHaveCount(0);
  await expect(
    page.locator(".props").getByRole("button", { name: /Delete from model/ }),
  ).toHaveCount(0);
  await expect(page.locator(".props").getByRole("button", { name: "Add stereotype" })).toHaveCount(
    0,
  );
  await expect(page.locator(".props .grid input").first()).toHaveAttribute("readonly", "");
  // an element in the tree is not dragged onto a diagram
  await expect(row(page, "Shop", "struct")).toHaveAttribute("draggable", "false");

  // a diagram opens on the canvas, without the toolbox
  await row(page, "identifier", "diagram").dblclick();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await expect(page.locator(".dg-toolbox")).toHaveCount(0);

  // the review screen: the change, no Revert, no Commit or Discard
  await bar.getByRole("button", { name: "Review…" }).click();
  const review = page.locator(".review");
  await expect(review.locator(".rv-op")).toHaveCount(1);
  await expect(review.getByRole("button", { name: "Revert" })).toHaveCount(0);
  await expect(review.getByRole("button", { name: "Commit" })).toHaveCount(0);
  await expect(review.getByRole("button", { name: "Discard" })).toHaveCount(0);

  expect(writes).toEqual([]);
});

test("the review link's writes are refused by the server", async ({ request }) => {
  const r = await request.post(`${API}/ops?token=${REVIEW_TOKEN}`, {
    headers: WRITE,
    data: { op: "update_element", args: { el: STORE, name: "Hijack" } },
  });
  expect(r.status()).toBe(403);
  expect(await r.json()).toEqual({ detail: "read-only review link" });
  const commit = await request.post(`${API}/session/commit?token=${REVIEW_TOKEN}`, {
    headers: WRITE,
    data: {},
  });
  expect(commit.status()).toBe(403);
});

test("an author tab turns read-only as soon as its browser opens the review link in another tab", async ({
  page,
  context,
}) => {
  await page.goto(`/?token=${TOKEN}`);
  const bar = page.locator(".bar:not(.bottom)");
  await expect(bar.getByRole("button", { name: "Commit" })).toBeVisible();
  await bar.getByRole("button", { name: "Review…" }).click();
  const foot = page.locator(".review .rv-foot");
  await expect(foot.getByRole("button", { name: "Commit" })).toBeVisible();
  await expect(foot.getByRole("button", { name: "Revert all" })).toBeVisible();
  const agent = await mcpClient("e2e-agent");
  expect(await agent.call("discard")).toContain("awaiting review in the UI"); // this tab's author stream

  // the review link in another tab of the same browser: the author cookie is gone, and this tab hears of it
  // without a write of its own: it asks its role again, then reconnects its event stream as the reviewer
  const asked = page.waitForResponse((r) => r.url().endsWith("/api/me") && r.ok());
  const reconnected = page.waitForRequest((r) => r.url().endsWith(`${API}/events`));
  const other = await context.newPage();
  await other.goto(`/?token=${REVIEW_TOKEN}`);
  await expect(other.locator(".bar:not(.bottom)")).toContainText("review link · read-only");
  expect(await (await asked).json()).toEqual({ role: "reviewer" });
  await reconnected;
  await expect(bar).toContainText("review link · read-only");
  await expect(bar.getByRole("button", { name: "Commit" })).toHaveCount(0);
  await expect(foot).toHaveCount(0);

  // no author stream is left: once the dropped one's grace period is over, an agent may end the session
  await expect
    .poll(async () => agent.call("discard"), { timeout: 30_000, intervals: [1_000] })
    .not.toContain("awaiting review in the UI");
});
