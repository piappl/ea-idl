import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";
const P2 = "{E140E9F6-5A96-4f95-8B54-191D9EECD399}";

type Obj = { element: string | null; name: string | null; rect: number[] };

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

/** A Component (a kind the canvas has no shape of its own for) made in Model::core::data. */
async function makeComponent(request: APIRequestContext): Promise<string> {
  await post(request, "/session", { focus: ["Model::core::data"], policy: "connected" });
  const made = await post(request, "/ops", {
    op: "create_element",
    args: { package: "Model::core::data", name: "CMP-1", type: "Component" },
  });
  return made.guid as string;
}

/** The Component, made and placed on the identifier diagram. */
async function placeComponent(request: APIRequestContext): Promise<string> {
  const guid = await makeComponent(request);
  await post(request, "/ops", {
    op: "place",
    args: { diagram: IDENT_DIAGRAM, element: guid, at: [480, 380] },
  });
  return guid;
}

async function objects(request: APIRequestContext, diagram: string): Promise<Obj[]> {
  const r = await request.get(`${API}/diagrams/${encodeURIComponent(diagram)}?token=${TOKEN}`);
  return ((await r.json()) as { objects: Obj[] }).objects;
}

/** The canvas zoom: screen px per model px. */
const zoom = (page: Page) =>
  page
    .locator(".react-flow__viewport")
    .evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);

/** Press at (fx, fy) of the locator's box (fractions), move by (dx, dy) model px, release. */
async function dragBy(page: Page, target: Locator, fx: number, fy: number, dx: number, dy: number) {
  const box = await target.boundingBox();
  if (!box) throw new Error("not visible");
  const k = await zoom(page);
  const x = box.x + box.width * fx;
  const y = box.y + box.height * fy;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) await page.mouse.move(x + (dx * k * i) / 5, y + (dy * k * i) / 5);
  await page.mouse.up();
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
  const cmp = await placeComponent(request);
  await openIdentifier(page);
  const box = node(page, cmp).locator(".dg-box");
  await expect(box).toBeVisible();
  await expect(box.locator(".dg-name")).toHaveText("CMP-1");
  await expect(box.locator(".dg-kind")).toHaveText("Component");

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
  await expect(node(page, cmp)).toHaveCount(0);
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

test("a box resizes by a corner and is deleted from the model after asking", async ({
  page,
  request,
}) => {
  const cmp = await placeComponent(request);
  await openIdentifier(page);
  const shape = node(page, cmp);
  await shape.locator(".dg-name").click();
  const before = (await objects(request, IDENT_DIAGRAM)).find((o) => o.element === cmp)?.rect;
  if (!before) throw new Error("CMP-1 is on the diagram");
  await dragBy(page, shape.locator('[data-handle="se"]'), 0.5, 0.5, 40, 24);
  await expect.poll(() => changes(request)).toEqual(["create_element", "place", "set_bounds"]);
  const after = (await objects(request, IDENT_DIAGRAM)).find((o) => o.element === cmp)?.rect;
  // the left and top stay; the box grew
  expect(after?.slice(0, 2)).toEqual(before.slice(0, 2));
  expect((after?.[2] ?? 0) - before[2]).toBeGreaterThan(30);
  expect((after?.[3] ?? 0) - before[3]).toBeGreaterThan(15);

  await shape.click({ button: "right" });
  await page.getByRole("menuitem", { name: "Delete from model…" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(node(page, cmp)).toHaveCount(0);
  const gone = await request.get(`${API}/items/${encodeURIComponent(cmp)}?token=${TOKEN}`);
  expect(gone.status()).toBe(404);
});

test("a box dragged from the tree past the top edge: the diagram makes room and places it", async ({
  page,
  request,
}) => {
  const cmp = await makeComponent(request);
  await openIdentifier(page);
  const before = await objects(request, IDENT_DIAGRAM);
  const ident = node(page, "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}"); // Identifier, at (286, 387)
  const box = await ident.boundingBox();
  const pane = await page.locator(".react-flow__pane").boundingBox();
  if (!box || !pane) throw new Error("not visible");
  const k = await zoom(page);
  // diagram point (300, -24): above the top edge
  const at = { x: box.x + (300 - 286) * k - pane.x, y: box.y + (-24 - 387) * k - pane.y };
  await page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: /^CMP-1$/ }) })
    .first()
    .dragTo(page.locator(".react-flow__pane"), { targetPosition: at });
  await expect.poll(() => changes(request)).toEqual(["create_element", "batch"]);
  const after = await objects(request, IDENT_DIAGRAM);
  const placed = after.find((o) => o.element === cmp)?.rect ?? [];
  expect(placed[1]).toBe(8);
  const was = before.find((o) => o.name === "Identifier")?.rect ?? [];
  const now = after.find((o) => o.name === "Identifier")?.rect ?? [];
  expect(now[1] - was[1]).toBeGreaterThan(0);
  await expect(node(page, cmp).locator(".dg-box .dg-name")).toHaveText("CMP-1");
});

test("moving a Part's owner on p2 moves its Parts with it, in one set_bounds", async ({
  page,
  request,
}) => {
  const before = await objects(request, P2);
  const by = (list: Obj[], name: string) => list.find((o) => o.name === name)?.rect ?? [];
  const owner = before.find((o) => o.name === "ResourceArchitecture");
  if (!owner?.element) throw new Error("ResourceArchitecture is on p2");
  await page.goto(`/?token=${TOKEN}`);
  await page
    .locator(".dlist .dl-row", { has: page.locator(".label", { hasText: /^p2$/ }) })
    .click();
  const shape = node(page, owner.element);
  await expect(shape.locator(".dg-class")).toBeVisible();
  // pressed on the owner's lower left, clear of its Parts
  await dragBy(page, shape, 0.1, 0.9, 60, 40);
  await expect.poll(() => changes(request)).toEqual(["set_bounds"]);
  const after = await objects(request, P2);
  const [dx, dy] = [
    by(after, "ResourceArchitecture")[0] - owner.rect[0],
    by(after, "ResourceArchitecture")[1] - owner.rect[1],
  ];
  expect(dx).toBeGreaterThan(40);
  expect(dy).toBeGreaterThan(20);
  for (const part of ["Asset1", "Asset2"]) {
    const [l, t, r, b] = by(before, part);
    expect(by(after, part), part).toEqual([l + dx, t + dy, r + dx, b + dy]);
    const guid = after.find((o) => o.name === part)?.element ?? "";
    await expect(node(page, guid).locator(".dg-node")).toHaveAttribute(
      "data-rect",
      [l + dx, t + dy, r + dx, b + dy].join(","),
    );
  }
});

test("a Requirement is drawn like the server draws it; the toolbox offers one once it is shown", async ({
  page,
  request,
}) => {
  await post(request, "/session", { focus: ["Model::core::data"], policy: "connected" });
  await openIdentifier(page);
  // identifier is a Custom diagram showing no Requirement: no Requirement tool yet
  await expect(page.locator("[data-tool='plain:Class']")).toBeVisible();
  const tool = page.locator("[data-tool='plain:Requirement']");
  await expect(tool).toHaveCount(0);

  const made = await post(request, "/ops", {
    op: "create_element",
    args: { package: "Model::core::data", name: "REQ-1", type: "Requirement" },
  });
  const req = made.guid as string;
  await post(request, "/ops", {
    op: "place",
    args: { diagram: IDENT_DIAGRAM, element: req, at: [480, 380] },
  });
  // as the server SVG draws it: a class box with its name, no keyword
  const shape = node(page, req).locator(".dg-class");
  await expect(shape).toBeVisible();
  await expect(shape.locator(".dg-name")).toHaveText("REQ-1");
  await expect(shape.locator(".dg-stereo")).toHaveCount(0);

  // the diagram now shows a Requirement: the toolbox offers one without reopening, verified against EA's
  await expect(tool).toContainText("Requirement");
  await expect(tool.locator(".dg-unverified")).toHaveCount(0);
  await tool.click();
  const rect = (await objects(request, IDENT_DIAGRAM)).find((o) => o.element === req)?.rect;
  const box = await node(page, req).boundingBox();
  if (!rect || !box) throw new Error("REQ-1 is on the diagram");
  const k = await zoom(page);
  await page.mouse.click(box.x + (480 - rect[0]) * k, box.y + (520 - rect[1]) * k);
  await expect
    .poll(() => changes(request))
    .toEqual(["create_element", "place", "create_and_place"]);
  const fresh = (await objects(request, IDENT_DIAGRAM)).find((o) => o.name === "NewRequirement1");
  expect(fresh?.element).toBeTruthy();
  await expect(node(page, fresh?.element as string).locator(".dg-class .dg-name")).toHaveText(
    "NewRequirement1",
  );
});
