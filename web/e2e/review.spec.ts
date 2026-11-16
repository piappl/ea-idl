import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";
const IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}";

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

const review = (page: Page) => page.locator(".review");

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

/** Run `op` in a whole-model session (opened first when none is), as an agent would. */
async function op(request: APIRequestContext, name: string, args: Record<string, unknown>) {
  const open = (await (await request.get(`${API}/session?token=${TOKEN}`)).json()).open;
  if (!open) {
    const s = await request.post(`${API}/session?token=${TOKEN}`, {
      headers: WRITE,
      data: { focus: [], policy: "connected" },
    });
    expect(s.ok()).toBe(true);
  }
  const r = await request.post(`${API}/ops?token=${TOKEN}`, {
    headers: WRITE,
    data: { op: name, args },
  });
  expect(r.ok(), await r.text()).toBe(true);
  return (await r.json()) as { guid: string | null };
}

async function openReview(page: Page) {
  await page.locator(".bar button", { hasText: "Review…" }).click();
  await expect(review(page)).toBeVisible();
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("rename Store: one group in the review; Revert brings the name back", async ({ page }) => {
  page.on("dialog", (d) => d.accept());
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Store", "struct").click();
  const name = page.locator(".props .ptitle input[aria-label='Name']");
  await expect(name).toHaveValue("Store");
  await name.fill("Shop");
  await name.press("Enter");
  await expect(row(page, "Shop", "struct")).toBeVisible();

  await openReview(page);
  await expect(page.locator(".dv-tab", { hasText: "Δ Review 1" })).toBeVisible();
  const groups = review(page).locator(".rv-grp");
  await expect(groups).toHaveCount(1);
  await expect(groups.first()).toContainText("Shop");
  await expect(groups.first()).toContainText("modified");
  const change = review(page).locator(".rv-op");
  await expect(change).toHaveCount(1);
  await expect(change.locator(".k")).toHaveText("~");

  await change.getByRole("button", { name: "Revert" }).click();
  await expect(review(page)).toContainText("No pending changes");
  await expect(row(page, "Store", "struct")).toBeVisible();
  await expect(page.locator(".bar .pending")).toHaveCount(0);
});

test("a refused revert shows the server's message under the change", async ({ page, request }) => {
  // a later change (the rename) needs the attribute the first one adds: reverting the add is refused
  const added = await op(request, "add_attribute", { el: STORE, name: "e2e_one", type: "long" });
  await op(request, "update_attribute", { attr: added.guid, name: "e2e_uno" });
  await page.goto(`/?token=${TOKEN}`);
  await openReview(page);
  const first = review(page).locator(".rv-op").first();
  await expect(first.locator(".k")).toHaveText("+");
  await first.getByRole("button", { name: "Revert" }).click();
  await expect(first.getByRole("alert")).toContainText("depends on it");
  await expect(review(page).locator(".rv-op")).toHaveCount(2);
});

test("before/after shows the moved shape", async ({ page, request }) => {
  const view = await (
    await request.get(`${API}/diagrams/${encodeURIComponent(IDENT_DIAGRAM)}?token=${TOKEN}`)
  ).json();
  const was = (view.objects as { element: string; rect: number[] }[]).find(
    (o) => o.element === IDENTIFIER,
  )?.rect as number[];
  const moved = [was[0] + 100, was[1], was[2] + 100, was[3]];
  await op(request, "set_bounds", { diagram: IDENT_DIAGRAM, element: IDENTIFIER, rect: moved });

  await page.goto(`/?token=${TOKEN}`);
  await openReview(page);
  const change = review(page).locator(".rv-op").first();
  await expect(change.locator(".k")).toHaveText("↔");
  await change.locator(".rv-pick").click();
  await expect(review(page).locator(".rv-dia.on")).toHaveCount(1);

  const shape = (side: string) =>
    review(page).locator(`.rv-canvas[data-side="${side}"] [data-guid="${IDENTIFIER}"]`);
  await expect(shape("before")).toHaveAttribute("data-rect", was.join(","));
  await expect(shape("after")).toHaveAttribute("data-rect", moved.join(","));
  // the change's mark: the shape outlined as changed on both sides
  await expect(
    review(page).locator(`.rv-canvas[data-side="after"] .react-flow__node.rv-changed`),
  ).toHaveCount(1);

  // overlay: after over before at the slider's opacity
  await review(page).getByRole("button", { name: "Overlay" }).click();
  const slider = review(page).getByLabel("After opacity");
  await slider.fill("30");
  await expect(review(page).locator(".rv-layer.rv-after")).toHaveAttribute(
    "style",
    /opacity: 0\.3/,
  );
});

test("the IDL diff shows the added attribute", async ({ page, request }) => {
  await op(request, "add_attribute", { el: STORE, name: "review_extra", type: "long" });
  await page.goto(`/?token=${TOKEN}`);
  await openReview(page);
  const added = review(page).locator(".rv-idl .idl.diff .add", { hasText: "review_extra" });
  await expect(added).toBeVisible({ timeout: 20_000 });
});
