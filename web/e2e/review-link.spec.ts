import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { REVIEW_TOKEN, TOKEN, WRITE } from "./constants";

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

test("an author tab whose browser opened the review link since turns read-only on its next write", async ({
  page,
  context,
}) => {
  await page.goto(`/?token=${TOKEN}`);
  const bar = page.locator(".bar:not(.bottom)");
  await expect(bar.getByRole("button", { name: "Commit" })).toBeVisible();
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Shop", "struct").click();
  const name = page.locator(".props .ptitle input[aria-label='Name']");
  await expect(name).toHaveValue("Shop");

  // the review link in another tab of the same browser: the author cookie is gone
  const other = await context.newPage();
  await other.goto(`/?token=${REVIEW_TOKEN}`);
  await expect(other.locator(".bar:not(.bottom)")).toContainText("review link · read-only");

  await name.fill("Shop2");
  await name.press("Enter");
  await expect(page.locator(".props")).toContainText("read-only review link");
  await expect(bar).toContainText("review link · read-only");
  await expect(bar.getByRole("button", { name: "Commit" })).toHaveCount(0);
  await expect(name).toHaveAttribute("readonly", "");
});
