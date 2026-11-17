import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";
import { mcpClient } from "./mcp-client";
import { modelCopy } from "./serve";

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

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("an agent's rename shows live: tree, chip, review actor; its commit is refused", async ({
  page,
}) => {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await expect(row(page, "Store", "struct")).toBeVisible();

  const agent = await mcpClient("e2e-agent");
  expect(await agent.call("open_session", { focus: ["Model::core"] })).not.toMatch(/^error/);
  const reply = await agent.call("edit", {
    op: "update_element",
    args: { el: STORE, name: "Depot" },
  });
  expect(reply).not.toMatch(/^error/);

  // no reload: the tree follows the event
  await expect(row(page, "Depot", "struct")).toBeVisible();
  const chip = page.locator(".bar .chip", { hasText: "agent e2e-agent edited" });
  await expect(chip).toBeVisible();
  await expect(chip).toContainText("edited 1 item"); // Store itself, not its neighbours

  await chip.click();
  const review = page.locator(".review");
  await expect(review).toBeVisible();
  await expect(review.locator(".rv-op")).toHaveCount(1);
  await expect(review).toContainText("mcp:e2e-agent");

  // an author UI is attached: only a person commits
  expect(await agent.call("commit")).toContain("awaiting review in the UI");

  await expect(chip).toBeHidden({ timeout: 10_000 });
});

test("a model an agent opens appears in the model switcher", async ({ page }) => {
  const { model } = modelCopy();
  await page.goto(`/?token=${TOKEN}`);
  const select = page.locator("select[aria-label=Model]");
  await expect(select).toBeVisible();
  await expect(select.locator("option")).toHaveCount(1);

  const agent = await mcpClient("e2e-agent");
  try {
    const reply = await agent.call("open_model", { path: model, name: "opened_by_agent" });
    expect(reply).not.toMatch(/^error/);
    await select.click(); // opening the switcher refetches the list
    await expect(select.locator("option")).toHaveCount(2);
    await expect(select.locator("option", { hasText: "opened_by_agent" })).toHaveCount(1);
  } finally {
    await agent.call("close_model", { name: "opened_by_agent" });
  }
});
