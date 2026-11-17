import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = `/api/models/nafv4`;
const MESSAGE_PKG = "{3522A830-8853-4c52-9908-40871435BB3B}";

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

/** Open the page with Store (core::data) selected; `acceptDialogs` answers every confirm with OK. */
async function openStore(page: Page, acceptDialogs = true) {
  if (acceptDialogs) page.on("dialog", (d) => d.accept());
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Store", "struct").click();
  await expect(nameField(page)).toHaveValue("Store");
}

const nameField = (page: Page) => page.locator(".props .ptitle input[aria-label='Name']");
const pending = (page: Page) => page.locator(".bar .pending");

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("rename in properties, then undo", async ({ page }) => {
  await openStore(page);
  const name = nameField(page);
  await name.fill("Shop");
  await name.press("Enter");
  const renamed = row(page, "Shop", "struct");
  await expect(renamed).toBeVisible();
  await expect(renamed).toHaveClass(/\bmod\b/);
  await expect(pending(page)).toHaveText("● 1 pending");
  await name.blur();
  await page.keyboard.press("Control+z");
  await expect(row(page, "Store", "struct")).toBeVisible();
  await expect(name).toHaveValue("Store");
  await expect(pending(page)).toHaveCount(0);
});

test("a refused edit shows eaedit's message under the field and keeps the text", async ({
  page,
  request,
}) => {
  // a session focused on core::message refuses (connected policy) an edit to core::data::Store
  const r = await request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [MESSAGE_PKG], policy: "connected" },
  });
  expect(r.ok()).toBe(true);
  // no dialog handler: the offer to widen the focus is declined, so the refusal stands
  await openStore(page, false);
  const name = nameField(page);
  await name.fill("Shop");
  await name.press("Enter");
  const error = page.locator(".props .ptitle .field-error");
  await expect(error).toContainText("outside the focus");
  await expect(name).toHaveValue("Shop");
  await expect(row(page, "Store", "struct")).toBeVisible();
  // Esc goes back to the model value and clears the message
  await name.press("Escape");
  await expect(name).toHaveValue("Store");
  await expect(error).toHaveCount(0);
});

test("widening the focus keeps pending changes and lets a refused edit through", async ({
  page,
  request,
}) => {
  const r = await request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [MESSAGE_PKG], policy: "connected" },
  });
  expect(r.ok()).toBe(true);
  const op = await request.post(`${API}/ops?token=${TOKEN}`, {
    headers: WRITE,
    data: { op: "update_element", args: { el: "Model::core::message::Message", alias: "e2e" } },
  });
  expect(op.ok()).toBe(true);
  // the offer to widen is declined here (no dialog handler): this widens from the top bar instead
  await openStore(page, false);
  await expect(pending(page)).toHaveText("● 1 pending");
  const name = nameField(page);
  await name.fill("Shop");
  await name.press("Enter");
  const error = page.locator(".props .ptitle .field-error");
  await expect(error).toContainText("widen the focus in the top bar");
  await page.locator(".bar button.chip.focus").click();
  await expect(page.locator(".bar .chip", { hasText: "whole model" })).toBeVisible();
  await expect(pending(page)).toHaveText("● 1 pending");
  await name.press("Enter");
  await expect(row(page, "Shop", "struct")).toBeVisible();
  await expect(pending(page)).toHaveText("● 2 pending");
});

test("add and remove a stereotype chip", async ({ page }) => {
  await openStore(page);
  const chips = page.locator(".props .stchips");
  await chips.getByRole("button", { name: "Add stereotype" }).click();
  await chips
    .getByRole("combobox", { name: "Add stereotype" })
    .selectOption("NAFv4-Core::InformationElement");
  const chip = chips.locator(".chip.st", { hasText: "«InformationElement»" });
  await expect(chip).toBeVisible();
  await expect(pending(page)).toHaveText("● 1 pending");
  await chip.getByRole("button", { name: /Remove stereotype/ }).click();
  await expect(chip).toHaveCount(0);
  // removing the stereotype just added takes that change back: nothing is pending
  await expect(pending(page)).toHaveCount(0);
});

test("commit writes and the counter returns to 0", async ({ page }) => {
  await openStore(page);
  const alias = page.locator(".props input[aria-label='Alias']");
  await alias.fill("e2e alias");
  await alias.press("Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  const commit = page.getByRole("button", { name: "Commit" });
  // the primary button wears the accent colour (not the plain bar button's)
  const accent = await page.evaluate(() => {
    const probe = document.body.appendChild(document.createElement("div"));
    probe.style.background = "var(--accent)";
    const colour = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return colour;
  });
  await expect(commit).toHaveCSS("background-color", accent);
  await commit.click();
  await expect(pending(page)).toHaveCount(0);
  await expect(alias).toHaveValue("e2e alias");
  // put the copy back as it was for the other specs
  await alias.fill("");
  await alias.press("Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  await page.getByRole("button", { name: "Commit" }).click();
  await expect(pending(page)).toHaveCount(0);
});

test("attribute panel: multiplicity, association row, type link", async ({ page }) => {
  await openStore(page);
  await page.locator(".props table.grid tr.arow td.go").first().click();
  await expect(page.locator(".props .ptitle .owner-prefix")).toHaveText("Store.");
  const mult = page.locator(".props input[aria-label='Multiplicity']");
  await mult.fill("a..b");
  await mult.press("Enter");
  await expect(page.locator(".props .field-error")).toContainText("not a multiplicity");
  await mult.fill("0..*");
  await mult.press("Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(mult).toHaveValue("0..*");
  await expect(page.locator(".props .assoc")).toContainText("to Identifier (role one)");
  // nafv4 types by name only: "Link type" retypes by the element's GUID
  await page.getByRole("button", { name: "Link type" }).click();
  await expect(page.locator(".props .field", { hasText: "Type link" })).toContainText(
    "resolved to class Identifier",
  );
  await expect(pending(page)).toHaveText("● 2 pending");
  // an unchanged multiplicity, typed differently, sends nothing
  await mult.fill("*");
  await mult.press("Enter");
  await mult.blur();
  await expect(page.locator(".props .field-error")).toHaveCount(0);
  await expect(pending(page)).toHaveText("● 2 pending");
});

test("the IDL kind changes in one op and one undo", async ({ page }) => {
  await openStore(page);
  const kind = page.locator(".props select[aria-label='IDL kind']");
  await expect(kind).toHaveValue("IDL::idlStruct");
  await kind.selectOption({ label: "union  «idlUnion»" });
  await expect(row(page, "Store", "union")).toBeVisible();
  await expect(pending(page)).toHaveText("● 1 pending");
  await kind.blur();
  await page.keyboard.press("Control+z");
  await expect(row(page, "Store", "struct")).toBeVisible();
  await expect(kind).toHaveValue("IDL::idlStruct");
  await expect(pending(page)).toHaveCount(0);
});

test("retyping a linked attribute asks before deleting its association", async ({ page }) => {
  const asked: string[] = [];
  let answer = false;
  page.on("dialog", (d) => {
    asked.push(d.message());
    void (answer ? d.accept() : d.dismiss());
  });
  await openStore(page, false);
  await page.locator(".props table.grid tr.arow td.go").first().click();
  await expect(page.locator(".props .assoc")).toContainText("to Identifier (role one)");
  const type = page.locator(".props input[aria-label='Type']");
  await type.fill("long");
  await type.press("Enter");
  await expect
    .poll(() => asked)
    .toEqual(["Retyping one to long deletes its association to Identifier. Continue?"]);
  // Cancel: nothing sent, the field shows the model's type again
  await expect(type).toHaveValue("Identifier");
  await expect(pending(page)).toHaveCount(0);
  answer = true;
  await type.fill("long");
  await type.press("Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(page.locator(".props .assoc")).toContainText("primitive");
  await expect(type).toHaveValue("long");
  expect(asked).toHaveLength(2);
});
