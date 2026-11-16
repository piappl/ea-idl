import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = `/api/models/nafv4`;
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

const pending = (page: Page) => page.locator(".bar .pending");
const panel = (page: Page) => page.locator(".textview .txtside");
const editor = (page: Page) => page.locator(".textview .monaco-editor");
const applyButton = (page: Page) => panel(page).getByRole("button", { name: "Apply" });
const attr = (page: Page, name: string) =>
  page.locator(`.props table.grid tr.arow[data-name="${name}"]`);

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

/** Open core::data's package text from its properties. */
async function openDataText(page: Page, acceptDialogs = true) {
  if (acceptDialogs) page.on("dialog", (d) => d.accept());
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await row(page, "data").click();
  await page.locator(".props").getByRole("button", { name: "Open package text" }).click();
  await expect(page.locator(".dv-tab", { hasText: "data · text" })).toBeVisible();
  await expect(editor(page)).toBeVisible();
  await expect(page.locator(".textview .view-lines")).toContainText("# package core.data");
}

/** Put the cursor at the end of the (shown) line `text`. */
async function cursorAfter(page: Page, text: string) {
  await editor(page).locator(".view-line", { hasText: text }).first().click();
  await page.keyboard.press("End");
}

const DATA = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}";

/** The GUID of a class of core::data. */
async function guidOf(page: Page, name: string): Promise<string> {
  const r = await page.request.get(`${API}/tree?parent=${encodeURIComponent(DATA)}&token=${TOKEN}`);
  const found = ((await r.json()) as { name: string; guid: string }[]).find((n) => n.name === name);
  expect(found).toBeTruthy();
  return found?.guid as string;
}

async function storeAttributes(page: Page) {
  const r = await page.request.get(`${API}/items/${encodeURIComponent(STORE)}?token=${TOKEN}`);
  expect(r.ok()).toBe(true);
  return (await r.json()).attributes as { guid: string; name: string }[];
}

test("add an attribute in the package text, apply with Ctrl+Enter, undo it", async ({ page }) => {
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  await expect(applyButton(page)).toBeEnabled();

  const applies: string[] = [];
  // the first apply finds no session (409) and opens one; one more runs it
  page.on("response", (r) => {
    if (r.request().method() === "POST" && r.url().includes("/apply"))
      applies.push(String(r.status()));
  });
  await page.keyboard.press("Control+Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(panel(page).locator(".summary")).toContainText("Applied 2 change(s).");
  expect(applies).toEqual(["409", "200"]);
  // reloaded from the model: nothing left to change
  await expect(panel(page)).toContainText("No changes.");
  await expect(page.locator(".textview .view-lines")).toContainText("extra: long");

  await expand(page, "data");
  await row(page, "Store", "struct").click();
  await expect(attr(page, "extra")).toBeVisible();
  // Ctrl+Z outside the editor undoes the apply in the model; the unedited text follows
  await page.keyboard.press("Control+z");
  await expect(attr(page, "extra")).toHaveCount(0);
  await expect(pending(page)).toHaveCount(0);
  await page.locator(".dv-tab", { hasText: "data · text" }).click();
  await expect(page.locator(".textview .view-lines")).not.toContainText("extra: long");
});

test("rename an attribute in the text keeps its GUID", async ({ page }) => {
  const before = (await storeAttributes(page)).find((a) => a.name === "one");
  expect(before).toBeTruthy();
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Home");
  await page.keyboard.press("Control+Shift+ArrowRight");
  await page.keyboard.type("uno");
  const rename = panel(page).locator(".pi.chg", { hasText: "~ Store.one → Store.uno" });
  await expect(rename).toBeVisible();
  // flipped: planned as delete + add; flipped back: a rename again
  await rename.getByRole("button", { name: "as delete + add" }).click();
  await expect(panel(page).locator(".pi.del", { hasText: "− Store.one" })).toBeVisible();
  await panel(page).locator(".pi.del").getByRole("button", { name: "as rename" }).click();
  await expect(rename).toBeVisible();

  await applyButton(page).click();
  await expect(pending(page)).toHaveText("● 1 pending");
  const after = (await storeAttributes(page)).find((a) => a.name === "uno");
  expect(after?.guid).toBe(before?.guid);
});

test("a class rename offers the flip the server names", async ({ page }) => {
  await openDataText(page);
  const header = editor(page).locator(".view-line", { hasText: "class FlexibleName(Struct):" });
  await header.click();
  await page.keyboard.press("Home");
  await page.keyboard.press("Control+ArrowRight");
  await page.keyboard.press("Control+ArrowRight");
  await page.keyboard.press("Control+Shift+ArrowLeft");
  await page.keyboard.type("Flex");
  const rename = panel(page).locator(".pi.chg", { hasText: "~ rename FlexibleName → Flex" });
  await expect(rename).toBeVisible();
  await rename.getByRole("button", { name: "as new class (old stays)" }).click();
  const created = panel(page).locator(".pi.add", { hasText: "+ struct Flex in core.data" });
  await expect(created).toBeVisible();
  await created.getByRole("button", { name: "as rename" }).click();
  await expect(rename).toBeVisible();
});

test("a syntax error is marked in the editor and disables Apply", async ({ page }) => {
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.type("class (");
  await expect(panel(page).locator(".pi.err").first()).toContainText("✕ line");
  await expect(editor(page).locator(".squiggly-error").first()).toBeAttached();
  await expect(applyButton(page)).toBeDisabled();
  // the last valid plan stays, greyed
  await expect(panel(page).locator(".plan.stale")).toContainText("+ Store.extra: long");
  await page.keyboard.press("Control+Enter");
  await expect(pending(page)).toHaveCount(0);
});

test("a model change keeps an edited text and says so; Reload shows it", async ({ page }) => {
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  // another change to the model (as an agent would make it)
  const session = await page.request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [], policy: "connected" },
  });
  expect(session.ok()).toBe(true);
  const op = await page.request.post(`${API}/ops?token=${TOKEN}`, {
    headers: WRITE,
    data: { op: "add_attribute", args: { el: STORE, name: "agent_attr", type: "long" } },
  });
  expect(op.ok(), await op.text()).toBe(true);
  await expect(panel(page)).toContainText("model changed; Reload to see it");
  await expect(page.locator(".textview .view-lines")).toContainText("extra: long");
  await expect(page.locator(".textview .view-lines")).not.toContainText("agent_attr");
  // Reload (confirmed: the edits go) shows the model's text
  await panel(page).getByRole("button", { name: "Reload" }).click();
  await expect(page.locator(".textview .view-lines")).toContainText("agent_attr");
  await expect(page.locator(".textview .view-lines")).not.toContainText("extra: long");
  await expect(panel(page)).not.toContainText("model changed");
});

test("Apply refuses what the model changed under the edits and applies the rest", async ({
  page,
}) => {
  // a class Brand to delete in the text
  const open = await page.request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [], policy: "connected" },
  });
  expect(open.ok()).toBe(true);
  const textUrl = `${API}/text/package/${encodeURIComponent(DATA)}`;
  const view = await (await page.request.get(`${textUrl}?token=${TOKEN}`)).json();
  const made = await page.request.post(`${textUrl}/apply?token=${TOKEN}`, {
    headers: WRITE,
    data: { text: `${view.text}\nclass Brand(Struct):\n    a: long\n`, base: view.base, flips: [] },
  });
  expect(made.ok(), await made.text()).toBe(true);

  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await cursorAfter(page, "class FlexibleName(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("other: long");
  await editor(page).locator(".view-line", { hasText: "class Brand(Struct):" }).click();
  await page.keyboard.press("Home");
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.press("Shift+ArrowDown");
  await page.keyboard.type("del Brand");
  await expect(panel(page).locator(".pi.del", { hasText: "Brand" })).toBeVisible();
  await expect(
    panel(page).locator(".pi.add", { hasText: "+ FlexibleName.other: long" }),
  ).toBeVisible();
  // meanwhile an agent changes Store (edited in the text too) and IdentifierOrName (not edited)
  const agent = async (el: string, name: string) => {
    const op = await page.request.post(`${API}/ops?token=${TOKEN}`, {
      headers: WRITE,
      data: { op: "add_attribute", args: { el, name, type: "long" } },
    });
    expect(op.ok(), await op.text()).toBe(true);
  };
  await agent(STORE, "agent_attr");
  await agent(await guidOf(page, "IdentifierOrName"), "agent_y");
  const conflicts = panel(page).locator(".conflicts");
  await expect(conflicts).toContainText("changed in the model since you opened the text");
  await expect(conflicts).toContainText("Store");
  await page.keyboard.press("Control+Enter");
  const notice =
    "1 item(s) not applied (changed in the model). Your edits for them are still in the editor. Reload to see the model's version.";
  await expect(panel(page)).toContainText(notice);
  await expect(panel(page).locator(".summary")).toContainText("Applied 3 change(s).");
  // the editor: the refused Store edit kept; FlexibleName applied; the agent's IdentifierOrName shown; the
  // applied del gone
  const lines = page.locator(".textview .view-lines");
  await expect(lines).toContainText("extra: long");
  await expect(lines).toContainText("other: long");
  await expect(lines).toContainText("agent_y: long");
  await expect(lines).not.toContainText("Brand");
  // planned again: only the refused Store (no error for the del, nothing for the agent's change)
  await expect(conflicts).toContainText("Store");
  // the conflict list (heading and Store) is all that is red: no error
  await expect(panel(page).locator(".pi.err")).toHaveCount(2);
  await expect(panel(page).locator(".plan .pi")).toHaveCount(0);
  await expect(page.locator(".dv-tab", { hasText: "● data · text" })).toBeVisible();
  await expect(panel(page)).not.toContainText("model changed");
  // applied again: refused again, the agent's changes are never overwritten
  await page.keyboard.press("Control+Enter");
  await expect(panel(page)).toContainText(notice);
  await expect(panel(page).locator(".summary")).toContainText("Nothing applied.");
  const names = (await storeAttributes(page)).map((a) => a.name);
  expect(names).toContain("agent_attr");
  expect(names).not.toContain("extra");
  await expect(lines).toContainText("agent_y: long");
  // Brand made, two agent changes, the partial apply
  await expect(pending(page)).toHaveText("● 4 pending");
});

test("Ctrl+Z in the editor undoes text, not the model", async ({ page }) => {
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  await page.keyboard.press("Control+Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(panel(page)).toContainText("No changes.");
  await editor(page).locator(".view-line", { hasText: "class Store(Struct):" }).click();
  await page.keyboard.press("Control+z");
  // the editor's own undo: the text loses (part of) what was typed, the model keeps the attribute
  await expect(page.locator(".textview .view-lines")).not.toContainText("extra: long");
  await expect(pending(page)).toHaveText("● 1 pending");
  expect((await storeAttributes(page)).map((a) => a.name)).toContain("extra");
  // and redo brings it back: the apply's reload did not cut the editor's history
  await page.keyboard.press("Control+Shift+z");
  await expect(page.locator(".textview .view-lines")).toContainText("extra: long");
  await expect(panel(page).locator(".pi.err")).toHaveCount(0);
  await expect(panel(page)).toContainText("No changes.");
});

test("closing an edited text tab asks first; the tab shows it is edited", async ({ page }) => {
  await openDataText(page, false);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  const tab = page.locator(".dv-tab", { hasText: "● data · text" });
  await expect(tab).toBeVisible();
  page.once("dialog", (d) => d.dismiss());
  await tab.getByRole("button", { name: "Close" }).click();
  await expect(tab).toBeVisible();
  page.once("dialog", (d) => d.accept());
  await tab.getByRole("button", { name: "Close" }).click();
  await expect(page.locator(".dv-tab", { hasText: "data · text" })).toHaveCount(0);
});

test("leaving the page with an edited text asks first", async ({ page }) => {
  await openDataText(page, false);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(page.locator(".dv-tab", { hasText: "● data · text" })).toBeVisible();
  const asked = page.waitForEvent("dialog");
  await page.close({ runBeforeUnload: true });
  const dialog = await asked;
  expect(dialog.type()).toBe("beforeunload");
  await dialog.dismiss();
  expect(page.isClosed()).toBe(false);
});

test("the editor works offline: nothing is fetched from another host", async ({ page }) => {
  const outside: string[] = [];
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.hostname === "127.0.0.1" || url.protocol === "data:" || url.protocol === "blob:") {
      return route.continue();
    }
    outside.push(url.href);
    return route.abort();
  });
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  // Python highlighting (a lazily loaded tokenizer) works too
  await expect(
    editor(page).locator(".view-line", { hasText: "class Store" }).locator("span span").first(),
  ).toHaveAttribute("class", /mtk\d+/);
  expect(outside).toEqual([]);
});

test("a diagram's text opens from its tab", async ({ page }) => {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "identifier", "diagram").dblclick();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await page.getByRole("button", { name: "Diagram text" }).click();
  await expect(page.locator(".dv-tab", { hasText: "identifier · text" })).toBeVisible();
  await expect(page.locator(".textview .view-lines")).toContainText("# %% core.data");
  await expect(panel(page)).toContainText("No changes.");
});

test("compare a refused item with the model's, take the model's, undo", async ({ page }) => {
  const open = await page.request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [], policy: "connected" },
  });
  expect(open.ok()).toBe(true);
  await openDataText(page);
  await cursorAfter(page, "class Store(Struct):");
  await page.keyboard.press("Enter");
  await page.keyboard.type("extra: long");
  await expect(panel(page).locator(".pi.add", { hasText: "+ Store.extra: long" })).toBeVisible();
  // meanwhile an agent changes Store
  const op = await page.request.post(`${API}/ops?token=${TOKEN}`, {
    headers: WRITE,
    data: { op: "add_attribute", args: { el: STORE, name: "agent_attr", type: "long" } },
  });
  expect(op.ok(), await op.text()).toBe(true);
  const conflicts = panel(page).locator(".conflicts");
  await expect(conflicts).toContainText("changed in the model since you opened the text");
  await conflicts.getByRole("button", { name: "Compare" }).click();
  const dialog = page.getByRole("dialog", { name: "Compare with the model" });
  await expect(dialog).toBeVisible();
  // a diff editor: the model's text on the left, the user's on the right
  await expect(dialog.locator(".monaco-diff-editor")).toBeVisible();
  await expect(dialog.locator(".editor.original .view-lines")).toContainText("agent_attr");
  await expect(dialog.locator(".editor.original .view-lines")).not.toContainText("extra: long");
  await expect(dialog.locator(".editor.modified .view-lines")).toContainText("extra: long");
  await expect(dialog.locator(".editor.modified .view-lines")).not.toContainText("agent_attr");
  await dialog.getByRole("button", { name: "Take model's" }).click();
  await expect(dialog).toHaveCount(0);
  const lines = page.locator(".textview .view-lines");
  await expect(lines).toContainText("agent_attr");
  await expect(lines).not.toContainText("extra: long");
  // the text now reads as the model: nothing is refused, nothing to apply
  await expect(conflicts).toHaveCount(0);
  await expect(panel(page)).toContainText("No changes.");
  // an undoable edit
  await editor(page).locator(".view-line", { hasText: "agent_attr" }).first().click();
  await page.keyboard.press("Control+z");
  await expect(lines).toContainText("extra: long");
  await expect(conflicts).toContainText("Store");
});
