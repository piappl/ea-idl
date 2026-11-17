import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";

async function post(request: APIRequestContext, path: string, data: unknown) {
  const r = await request.post(`${API}${path}?token=${TOKEN}`, { headers: WRITE, data });
  expect(r.ok(), await r.text()).toBe(true);
  return r.json();
}

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

async function changes(request: APIRequestContext) {
  const r = await request.get(`${API}/changes?token=${TOKEN}`);
  return ((await r.json()) as { op: string }[]).map((c) => c.op);
}

/** A Requirement (a kind the canvas has no shape of its own for) made and placed on the identifier diagram. */
async function placeRequirement(request: APIRequestContext): Promise<string> {
  await post(request, "/session", { focus: ["Model::core::data"], policy: "connected" });
  const made = await post(request, "/ops", {
    op: "create_element",
    args: { package: "Model::core::data", name: "REQ-1", type: "Requirement" },
  });
  await post(request, "/ops", {
    op: "place",
    args: { diagram: IDENT_DIAGRAM, element: made.guid, at: [480, 380] },
  });
  return made.guid as string;
}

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

async function openIdentifier(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  for (const name of ["Model", "core", "data"]) await expand(page, name);
  await row(page, "identifier", "diagram").dblclick();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
}

const node = (page: Page, guid: string) => page.locator(`.react-flow__node[data-id="${guid}"]`);

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("another kind is a generic box: it shows its name, moves and hides", async ({
  page,
  request,
}) => {
  const req = await placeRequirement(request);
  await openIdentifier(page);
  const box = node(page, req).locator(".dg-box");
  await expect(box).toBeVisible();
  await expect(box.locator(".dg-name")).toHaveText("REQ-1");
  await expect(box.locator(".dg-kind")).toHaveText("Requirement");

  const at = await box.boundingBox();
  if (!at) throw new Error("box not visible");
  const x = at.x + at.width / 2;
  const y = at.y + at.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) await page.mouse.move(x + 8 * i, y);
  await page.mouse.up();
  await expect.poll(() => changes(request)).toEqual(["create_element", "place", "set_bounds"]);

  await box.locator(".dg-name").click();
  await page.keyboard.press("Delete");
  await expect(node(page, req)).toHaveCount(0);
  await expect
    .poll(() => changes(request))
    .toEqual(["create_element", "place", "set_bounds", "remove_from_diagram"]);
});

test("the Server SVG toggle shows the server's drawing and comes back", async ({ page }) => {
  await openIdentifier(page);
  const toggle = page.getByRole("button", { name: "Server SVG" });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  const img = page.locator(".dg-svg img");
  await expect(img).toBeVisible();
  await expect
    .poll(() => img.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0))
    .toBe(true);
  await expect(page.locator(".react-flow__pane")).toHaveCount(0);
  await toggle.click();
  await expect(page.locator(".react-flow__node")).toHaveCount(5);
  await expect(img).toHaveCount(0);
});
