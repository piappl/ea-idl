import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = `/api/models/nafv4`;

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

async function openStore(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Store", "struct").click();
  await expect(page.locator(".props .ptitle input[aria-label='Name']")).toHaveValue("Store");
}

const grid = (page: Page) => page.locator(".props table.grid");
const rows = (page: Page) => grid(page).locator("tbody tr.arow");
const attr = (page: Page, name: string) => grid(page).locator(`tr.arow[data-name="${name}"]`);
const pending = (page: Page) => page.locator(".bar .pending");
const connectors = (page: Page) => page.locator(".props h2:text-is('Connectors') + table");

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

/** Paste `text` into `target` as a spreadsheet would. */
async function paste(page: Page, selector: string, text: string) {
  await page.locator(selector).first().focus();
  await page.evaluate(
    ([sel, t]) => {
      const el = document.querySelector(sel) as HTMLElement;
      const data = new DataTransfer();
      data.setData("text/plain", t);
      el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true }));
    },
    [selector, text],
  );
}

test("quick entry, link toggle, paste and delete in the attribute grid", async ({ page }) => {
  await openStore(page);
  await expect(rows(page).first()).toBeVisible();
  const before = await rows(page).count();
  const focused = grid(page).locator("input:focus");

  // Enter on the last row adds one and focuses its name
  await rows(page).last().locator("input[aria-label='Attribute name']").click();
  await page.keyboard.press("Enter");
  await expect(rows(page)).toHaveCount(before + 1);
  await expect(focused).toHaveAttribute("aria-label", "Attribute name");
  await expect(focused).toHaveValue("(unnamed)");
  await expect(pending(page)).toHaveText("● 1 pending");

  // name it, Tab to the type, type it by a model class: ○ (no association yet)
  await page.keyboard.type("ref");
  await page.keyboard.press("Tab");
  await expect(focused).toHaveAttribute("aria-label", "Attribute type");
  await page.keyboard.type("Identifier");
  await page.keyboard.press("Enter");
  const ref = attr(page, "ref");
  await expect(ref.locator("td.lk")).toHaveText("○");
  await expect(ref.locator("td.lk")).toHaveAttribute(
    "title",
    "no association to Identifier – click to add",
  );
  // Enter on what was the last row added another one
  await expect(rows(page)).toHaveCount(before + 2);
  await expect(pending(page)).toHaveText("● 4 pending");

  // ○ → ●: the association appears in the Connectors list
  await ref.locator("td.lk").click();
  await expect(ref.locator("td.lk")).toHaveText("●");
  await expect(ref.locator("td.lk")).toHaveAttribute(
    "title",
    "linked: association to Identifier with role ref – click to remove",
  );
  await expect(connectors(page)).toContainText("ref");
  await expect(pending(page)).toHaveText("● 5 pending");

  // three spreadsheet rows → three attributes at the end, in order
  await paste(
    page,
    ".props table.grid tr.arow:last-child input[aria-label='Attribute name']",
    "p1\tlong\t0..1\tfirst\r\np2\tstring\np3\tIdentifier\t*\n",
  );
  await expect(rows(page)).toHaveCount(before + 5);
  const names = await rows(page).evaluateAll((trs) => trs.map((t) => t.getAttribute("data-name")));
  expect(names.slice(-3)).toEqual(["p1", "p2", "p3"]);
  await expect(attr(page, "p1").locator("input[aria-label='Attribute multiplicity']")).toHaveValue(
    "0..1",
  );
  await expect(attr(page, "p1").locator("td.n")).toHaveClass(/\bhas\b/);
  await expect(attr(page, "p3").locator("td.lk")).toHaveText("○");
  await expect(pending(page)).toHaveText("● 8 pending");

  // ✕ on the linked attribute: confirm, and both the attribute and its association go
  await ref.locator("td.x").click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText(
    "Delete attribute ref? Also delete its association to Identifier?",
  );
  await confirm.getByRole("button", { name: "OK" }).click();
  await expect(ref).toHaveCount(0);
  await expect(connectors(page)).not.toContainText("ref");
  await expect(pending(page)).toHaveText("● 9 pending");
});

test("notes row, link-all and unlink confirm", async ({ page }) => {
  await openStore(page);
  const first = rows(page).first();
  const name = (await first.getAttribute("data-name")) as string;
  // ¶ opens the notes row; leaving it commits
  await first.locator("td.n").click();
  const notes = grid(page).locator(`tr.nrow textarea[placeholder="Notes for ${name}"]`);
  await notes.fill("grid notes");
  await notes.blur();
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(first.locator("td.n")).toHaveClass(/\bhas\b/);

  // ● asks before removing the association; the attribute stays
  await first.locator("td.lk").click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText(
    `Remove the association Store → Identifier (role ${name})? The attribute stays.`,
  );
  await confirm.getByRole("button", { name: "OK" }).click();
  await expect(first.locator("td.lk")).toHaveText("○");
  await expect(pending(page)).toHaveText("● 2 pending");

  // "● link 1" links every unlinked attribute
  const linkAll = page.getByRole("button", { name: "● link 1" });
  await linkAll.click();
  await expect(first.locator("td.lk")).toHaveText("●");
  await expect(linkAll).toHaveCount(0);
  await expect(pending(page)).toHaveText("● 3 pending");

  // › opens the attribute
  await first.locator("td.go").click();
  await expect(page.locator(".props .ptitle .owner-prefix")).toHaveText("Store.");
});

test("an empty new row: Enter stays on it, Esc removes it", async ({ page }) => {
  await openStore(page);
  await expect(rows(page).first()).toBeVisible();
  const before = await rows(page).count();
  const focused = grid(page).locator("input:focus");
  // a full name shows on hover even where the cell cuts it
  await expect(attr(page, "sequence_upper_bound").locator("input[data-f=name]")).toHaveAttribute(
    "title",
    "sequence_upper_bound",
  );

  await rows(page).last().locator("input[aria-label='Attribute name']").click();
  await page.keyboard.press("Enter");
  await expect(focused).toHaveValue("(unnamed)");
  await page.keyboard.type("ref");
  await page.keyboard.press("Enter");
  await expect(rows(page)).toHaveCount(before + 2);
  await expect(focused).toHaveValue("(unnamed)");
  await expect(pending(page)).toHaveText("● 3 pending");

  // Enter on an empty new last row adds no other
  await page.keyboard.press("Enter");
  await expect(focused).toHaveValue("(unnamed)");
  await expect(rows(page)).toHaveCount(before + 2);
  await expect(pending(page)).toHaveText("● 3 pending");

  // Esc removes it and goes back to the row above; removing the row just added takes its add back too: neither stays
  await page.keyboard.press("Escape");
  await expect(rows(page)).toHaveCount(before + 1);
  await expect(attr(page, "(unnamed)")).toHaveCount(0);
  await expect(focused).toHaveValue("ref");
  await expect(pending(page)).toHaveText("● 2 pending");

  // one copied spreadsheet cell (it ends in a line break) fills the cell instead of adding a row
  await paste(page, ".props table.grid tr.arow[data-name='ref'] input[data-f=type]", "long\n");
  await expect(rows(page)).toHaveCount(before + 1);
  await expect(pending(page)).toHaveText("● 2 pending");
});
