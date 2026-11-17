import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";
const L7 = "{0BA44FD3-F22C-4f9a-AC35-3BDB736B3C80}";
const HEADER = "{AB1BB5D2-0D2E-4131-8218-18084E0FE5E1}";
const IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}";
const DATA_MESSAGE = "{9F3D867F-2B36-4ab7-9F95-7EB442443042}";
const IDENT_OR_NAME = "{F14A398C-D9AF-4f23-9825-2EC04627A398}";
/** IdentifierOrName --Association--> Identifier on the identifier diagram. */
const TO_IDENTIFIER = "{5771ED7F-E909-4b59-840F-C16B4A08F5A1}";

type Obj = { element: string | null; rect: [number, number, number, number] };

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

/** The packages under Model to expand to reach each diagram. */
const PATH = { identifier: ["core", "data"], header: ["core", "message"], L7: ["L7"] };

/** Open the page on one diagram. */
async function openDiagram(page: Page, which: keyof typeof PATH = "identifier") {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  for (const name of PATH[which]) await expand(page, name);
  await row(page, which, "diagram").dblclick();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
}

const node = (page: Page, guid: string) => page.locator(`.react-flow__node[data-id="${guid}"]`);
const pending = (page: Page) => page.locator(".bar .pending");

async function stored(request: APIRequestContext, diagram: string, guid: string) {
  const r = await request.get(`${API}/diagrams/${encodeURIComponent(diagram)}?token=${TOKEN}`);
  const view = (await r.json()) as { objects: Obj[] };
  return view.objects.find((o) => o.element === guid)?.rect ?? null;
}

/** The canvas zoom: screen px per model px. */
async function zoom(page: Page): Promise<number> {
  return page
    .locator(".react-flow__viewport")
    .evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);
}

/** Press on the shape's lower half (its rows, not its name), move by (dx, dy) model px, then `finish`. */
async function drag(page: Page, shape: Locator, dx: number, dy: number, finish = true) {
  const box = await shape.boundingBox();
  if (!box) throw new Error("shape not visible");
  const k = await zoom(page);
  const x = box.x + box.width / 2;
  const y = box.y + box.height * 0.75;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) await page.mouse.move(x + (dx * k * i) / 5, y + (dy * k * i) / 5);
  if (finish) await page.mouse.up();
  return { x: x + dx * k, y: y + dy * k };
}

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

async function resetView(request: APIRequestContext, diagram: string) {
  const r = await request.put(
    `${API}/diagrams/${encodeURIComponent(diagram)}/view?token=${TOKEN}`,
    { headers: WRITE, data: { separate: [], notes_on_shapes: false } },
  );
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => {
  await discard(request);
  await resetView(request, IDENT_DIAGRAM);
  await resetView(request, HEADER);
});

test("drag a shape: one set_bounds, snapped; the position survives a reload", async ({
  page,
  request,
}) => {
  await openDiagram(page);
  const before = await stored(request, IDENT_DIAGRAM, IDENTIFIER);
  expect(before).toEqual([286, 387, 376, 457]);
  await drag(page, node(page, IDENTIFIER), 42, 0);
  await expect(pending(page)).toHaveText("● 1 pending");
  const after = await stored(request, IDENT_DIAGRAM, IDENTIFIER);
  // 286 + 42 (on a grid line, not halfway between two) and 387 snapped to the 4 px grid; the size is kept
  expect(after).toEqual([328, 388, 418, 458]);
  await expect(node(page, IDENTIFIER).locator(".dg-node")).toHaveAttribute(
    "data-rect",
    "328,388,418,458",
  );
  await openDiagram(page);
  await expect(node(page, IDENTIFIER).locator(".dg-node")).toHaveAttribute(
    "data-rect",
    "328,388,418,458",
  );
  await expect(pending(page)).toHaveText("● 1 pending");
});

test("a moved class keeps its stored height, not the grown one it is drawn with", async ({
  page,
  request,
}) => {
  await openDiagram(page, "L7");
  const [l, t, r, b] = (await stored(request, L7, DATA_MESSAGE)) as number[];
  expect(b - t).toBe(124);
  const drawn = (await node(page, DATA_MESSAGE).boundingBox())?.height ?? 0;
  expect(drawn / (await zoom(page))).toBeCloseTo(150, 0);
  await drag(page, node(page, DATA_MESSAGE), 20, 40);
  await expect(pending(page)).toHaveText("● 1 pending");
  const moved = (await stored(request, L7, DATA_MESSAGE)) as number[];
  expect(moved[3] - moved[1]).toBe(124);
  expect(moved[2] - moved[0]).toBe(r - l);
  expect(moved[0]).toBe(Math.round((l + 20) / 4) * 4);
  expect(moved[1]).toBe(Math.round((t + 40) / 4) * 4);
});

test("Esc during a drag puts the shape back and sends nothing", async ({ page, request }) => {
  await openDiagram(page);
  const shape = node(page, IDENTIFIER);
  await drag(page, shape, 60, 30, false);
  await page.keyboard.press("Escape");
  await page.mouse.move(10, 10);
  await page.mouse.up();
  await expect(shape.locator(".dg-node")).toHaveAttribute("data-rect", "286,387,376,457");
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([286, 387, 376, 457]);
  // a real move afterwards: once it is in, the change list holds it alone (the cancelled drag sent nothing)
  await drag(page, shape, 42, 0);
  await expect
    .poll(async () => {
      const r = await request.get(`${API}/changes?token=${TOKEN}`);
      return r.ok() ? (await r.json()).length : -1;
    })
    .toBe(1);
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([328, 388, 418, 458]);
});

test("zoomed out, a drag still stores exactly the moved rect", async ({ page, request }) => {
  await openDiagram(page);
  const out = page.locator(".react-flow__controls-zoomout");
  await out.click();
  await out.click();
  await out.click();
  const k = await zoom(page);
  expect(k).toBeLessThan(0.75);
  // to 328, 428 exactly, 2 px from either neighbouring grid line: the pointer moves by whole screen pixels,
  // up to half a pixel (= 1/k model px) off the fractional move asked for
  await drag(page, node(page, IDENTIFIER), 42, 41);
  await expect(pending(page)).toHaveText("● 1 pending");
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([328, 428, 418, 498]);
});

test("dragged past the top-left corner: the diagram makes room in one change, nothing jumps", async ({
  page,
  request,
}) => {
  await openDiagram(page);
  const other = await stored(request, IDENT_DIAGRAM, IDENT_OR_NAME);
  if (!other) throw new Error("IdentifierOrName is on the identifier diagram");
  // the view may pan while the shape is dragged near its edge: compare with where things are at the release
  await drag(page, node(page, IDENTIFIER), -600, -600, false);
  const seen = await node(page, IDENT_OR_NAME).boundingBox();
  await page.mouse.up();
  await expect(pending(page)).toHaveText("● 1 pending");
  // the diagram shifts right and down so the shape lands 8 px inside the corner, its size kept
  await expect.poll(() => stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([8, 8, 98, 78]);
  // every other shape moved by the same amount, right and down
  const after = await stored(request, IDENT_DIAGRAM, IDENT_OR_NAME);
  if (!after) throw new Error("IdentifierOrName is still on the diagram");
  const [dx, dy] = [after[0] - other[0], after[1] - other[1]];
  expect(dx).toBeGreaterThan(0);
  expect(dy).toBeGreaterThan(0);
  expect(after).toEqual([other[0] + dx, other[1] + dy, other[2] + dx, other[3] + dy]);
  // the view moved with the diagram: the other shape stays where it was on screen
  await expect
    .poll(async () => {
      const now = await node(page, IDENT_OR_NAME).boundingBox();
      return now && seen ? Math.max(Math.abs(now.x - seen.x), Math.abs(now.y - seen.y)) : 99;
    })
    .toBeLessThan(2);
  // one undo takes the whole move back
  await page.keyboard.press("Control+z");
  await expect.poll(() => stored(request, IDENT_DIAGRAM, IDENT_OR_NAME)).toEqual(other);
});

/** Press the selected shape's `handle`, move by (dx, dy) model px, then `finish`. */
async function resizeBy(
  page: Page,
  shape: Locator,
  handle: string,
  dx: number,
  dy: number,
  finish = true,
) {
  const grip = shape.locator(`[data-handle="${handle}"]`);
  await expect(grip).toBeVisible();
  const box = await grip.boundingBox();
  if (!box) throw new Error("handle not visible");
  const k = await zoom(page);
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) await page.mouse.move(x + (dx * k * i) / 5, y + (dy * k * i) / 5);
  if (finish) await page.mouse.up();
}

test("resize by a corner: one set_bounds with the snapped stored rect", async ({
  page,
  request,
}) => {
  await openDiagram(page);
  const shape = node(page, IDENTIFIER);
  await shape.locator(".dg-head").click();
  await resizeBy(page, shape, "se", 40, 23);
  await expect(pending(page)).toHaveText("● 1 pending");
  // the right and bottom edges moved and snapped to the 4 px grid; the left and top stay
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([286, 387, 416, 480]);
  await expect(shape.locator(".dg-node")).toHaveAttribute("data-rect", "286,387,416,480");
  const changes = await (await request.get(`${API}/changes?token=${TOKEN}`)).json();
  expect(changes.map((c: { op: string }) => c.op)).toEqual(["set_bounds"]);
});

test("resize by an edge, and never below the minimum size", async ({ page, request }) => {
  await openDiagram(page);
  const shape = node(page, IDENTIFIER);
  await shape.locator(".dg-head").click();
  await resizeBy(page, shape, "w", 300, 0);
  await expect(pending(page)).toHaveText("● 1 pending");
  // the left edge stops 20 px short of the right one
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([356, 387, 376, 457]);
});

test("Esc during a resize puts the shape back and sends nothing", async ({ page, request }) => {
  await openDiagram(page);
  const shape = node(page, IDENTIFIER);
  await shape.locator(".dg-head").click();
  const before = (await shape.boundingBox())?.width ?? 0;
  await resizeBy(page, shape, "se", 60, 60, false);
  // drawn at the new size while the handle is held
  await expect
    .poll(async () => (await shape.boundingBox())?.width ?? 0)
    .toBeGreaterThan(before + 20);
  await page.keyboard.press("Escape");
  await expect.poll(async () => (await shape.boundingBox())?.width ?? 0).toBeCloseTo(before, 0);
  await page.mouse.move(10, 10);
  await page.mouse.up();
  expect(await stored(request, IDENT_DIAGRAM, IDENTIFIER)).toEqual([286, 387, 376, 457]);
  const changes = await (await request.get(`${API}/changes?token=${TOKEN}`)).json();
  expect(changes).toEqual([]);
});

test("resizing a grown class widens its STORED rect, not the height it is drawn with", async ({
  page,
  request,
}) => {
  await openDiagram(page, "L7");
  const [l, t, r, b] = (await stored(request, L7, DATA_MESSAGE)) as number[];
  const shape = node(page, DATA_MESSAGE);
  await shape.locator(".dg-head").click();
  await resizeBy(page, shape, "e", 40, 0);
  await expect(pending(page)).toHaveText("● 1 pending");
  const after = (await stored(request, L7, DATA_MESSAGE)) as number[];
  expect(after).toEqual([l, t, Math.round((r + 40) / 4) * 4, b]);
});

test("rename in place: Enter commits, Esc cancels", async ({ page }) => {
  await openDiagram(page);
  const name = node(page, IDENT_OR_NAME).locator(".dg-name");
  await name.dblclick();
  const input = node(page, IDENT_OR_NAME).locator("input.dg-rename");
  await expect(input).toBeFocused();
  await input.fill("IdentOrName");
  await input.press("Escape");
  await expect(input).toHaveCount(0);
  await expect(name).toHaveText("IdentifierOrName");
  await expect(pending(page)).toHaveCount(0);

  await name.dblclick();
  await input.fill("IdentOrName");
  await input.press("Enter");
  await expect(node(page, IDENT_OR_NAME).locator(".dg-name")).toHaveText("IdentOrName");
  await expect(pending(page)).toHaveText("● 1 pending");
  await expect(
    page.getByRole("treeitem").locator(".label", { hasText: /^IdentOrName$/ }),
  ).toBeVisible();
});

test("click an attribute row: the properties show that attribute", async ({ page }) => {
  await openDiagram(page);
  const attr = node(page, IDENT_OR_NAME).locator(".dg-row[data-attribute]").first();
  await attr.click();
  await expect(attr).toHaveClass(/\bselected\b/);
  await expect(page.locator(".props .ptitle .owner-prefix")).toHaveText("IdentifierOrName.");
});

test("Del hides a shape and a connector from the diagram; both stay in the model", async ({
  page,
  request,
}) => {
  await openDiagram(page);
  await node(page, IDENTIFIER).click();
  await page.keyboard.press("Delete");
  await expect(node(page, IDENTIFIER)).toHaveCount(0);
  await expect(pending(page)).toHaveText("● 1 pending");
  expect((await request.get(`${API}/items/${IDENTIFIER}?token=${TOKEN}`)).ok()).toBe(true);
  // still in the model: in the tree under core::common::types
  await expand(page, "common");
  await expand(page, "types");
  await expect(
    page.getByRole("treeitem").locator(".label", { hasText: /^Identifier$/ }),
  ).toBeVisible();

  const edge = page.locator(`.react-flow__edge[data-id="{1EA28C1B-449F-4f8e-A5D1-4DE8F70CF7EA}"]`);
  await expect(edge).toHaveCount(1);
  await edge.locator(".react-flow__edge-interaction").click({ force: true });
  await page.keyboard.press("Delete");
  await expect(edge).toHaveCount(0);
  await expect(pending(page)).toHaveText("● 2 pending");
  const conn = await request.get(
    `${API}/items/${encodeURIComponent("{1EA28C1B-449F-4f8e-A5D1-4DE8F70CF7EA}")}?token=${TOKEN}`,
  );
  expect(conn.ok()).toBe(true);
});

test("Delete from model asks first, then the element is gone", async ({ page, request }) => {
  // Identifier lives in core::common::types and is used elsewhere: the delete needs the whole model in focus
  const s = await request.post(`${API}/session?token=${TOKEN}`, {
    headers: WRITE,
    data: { focus: [], policy: "connected" },
  });
  expect(s.ok()).toBe(true);
  await openDiagram(page);
  await node(page, IDENTIFIER).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Delete from model…" }).click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText(
    "Delete Identifier from the model? It disappears from every diagram.",
  );
  await confirm.getByRole("button", { name: "Cancel" }).click();
  await expect(node(page, IDENTIFIER)).toHaveCount(1);
  await expect(pending(page)).toHaveCount(0);

  await node(page, IDENTIFIER).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Delete from model…" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(node(page, IDENTIFIER)).toHaveCount(0);
  await expect(pending(page)).toHaveText("● 1 pending");
  expect((await request.get(`${API}/items/${IDENTIFIER}?token=${TOKEN}`)).status()).toBe(404);
});

test("Delete from model in the connector's properties", async ({ page, request }) => {
  await openDiagram(page);
  const edge = page.locator(`.react-flow__edge[data-id="${TO_IDENTIFIER}"]`);
  await edge.locator(".react-flow__edge-interaction").click({ force: true });
  await page.locator(".props").getByRole("button", { name: "Delete from model…" }).click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm).toContainText("from the model? It disappears from every diagram.");
  await confirm.getByRole("button", { name: "Delete" }).click();
  await expect(edge).toHaveCount(0);
  const r = await request.get(`${API}/items/${encodeURIComponent(TO_IDENTIFIER)}?token=${TOKEN}`);
  expect(r.status()).toBe(404);
});

test("notes on shapes is a saved view setting", async ({ page, request }) => {
  await openDiagram(page, "header");
  const shown = page
    .locator(".react-flow__node")
    .filter({ has: page.locator(".dg-name", { hasText: /^MessageHeader$/ }) })
    .locator(".dg-comp-notes .dg-nrow");
  await expect(shown).toHaveCount(0);
  await page.locator(".react-flow__pane").click({ position: { x: 5, y: 5 } });
  const toggle = page.locator(".props").getByLabel("Show element notes on shapes");
  await expect(page.locator(".props")).toContainText(
    "EA shows notes only on shapes set to show them; this is a view option of this UI.",
  );
  await toggle.click();
  await expect(toggle).toBeChecked();
  // the server draws the notes compartment, as for a placement set to show its notes
  await expect(shown).toHaveText(["Message header"]);
  const r = await request.get(`${API}/diagrams/${encodeURIComponent(HEADER)}/view?token=${TOKEN}`);
  expect((await r.json()).notes_on_shapes).toBe(true);
  await openDiagram(page, "header");
  await expect(shown).toHaveText(["Message header"]);
  // the model is not touched
  await expect(pending(page)).toHaveCount(0);
});

/** Open the session from the properties pane: rename Store (core::data), which focuses it on core::data. */
async function sessionFromStore(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
  await expand(page, "core");
  await expand(page, "data");
  await row(page, "Store", "struct").click();
  const name = page.locator(".props .ptitle input[aria-label='Name']");
  await expect(name).toHaveValue("Store");
  await name.fill("Shop");
  await name.press("Enter");
  await expect(pending(page)).toHaveText("● 1 pending");
}

test("renaming an element of another package: widen the focus and retry", async ({
  page,
  request,
}) => {
  await sessionFromStore(page);
  const asked: string[] = [];
  page.on("dialog", (d) => {
    asked.push(d.message());
    void d.accept();
  });
  await row(page, "identifier", "diagram").dblclick();
  const name = node(page, IDENTIFIER).locator(".dg-name");
  await name.dblclick();
  const input = node(page, IDENTIFIER).locator("input.dg-rename");
  await input.fill("Ident");
  await input.press("Enter");
  await expect(node(page, IDENTIFIER).locator(".dg-name")).toHaveText("types::Ident");
  expect(asked).toEqual([
    "Model::core::common::types is outside this session's focus — widen to include it and retry?",
  ]);
  // the earlier change is kept
  await expect(pending(page)).toHaveText("● 2 pending");
  const session = await (await request.get(`${API}/session?token=${TOKEN}`)).json();
  expect(session.focus).toHaveLength(2);
});

test("declining to widen: eaedit's refusal in the status bar, nothing renamed", async ({
  page,
}) => {
  await sessionFromStore(page);
  page.on("dialog", (d) => void d.dismiss());
  await row(page, "identifier", "diagram").dblclick();
  await node(page, IDENTIFIER).locator(".dg-name").dblclick();
  const input = node(page, IDENTIFIER).locator("input.dg-rename");
  await input.fill("Ident");
  await input.press("Enter");
  await expect(page.locator(".notice[role='status']")).toContainText("is outside the focus");
  await expect(node(page, IDENTIFIER).locator(".dg-name")).toHaveText("types::Identifier");
  await expect(pending(page)).toHaveText("● 1 pending");
});

test("two tabs: a move in one shows in the other", async ({ browser }) => {
  const a = await browser.newPage();
  const b = await browser.newPage();
  try {
    await openDiagram(a);
    await openDiagram(b);
    await expect(node(b, IDENTIFIER).locator(".dg-node")).toHaveAttribute(
      "data-rect",
      "286,387,376,457",
    );
    await drag(a, node(a, IDENTIFIER), 42, 0); // 286 + 42: on a grid line
    await expect(node(b, IDENTIFIER).locator(".dg-node")).toHaveAttribute(
      "data-rect",
      "328,388,418,458",
    );
    // and back the other way
    await drag(b, node(b, IDENTIFIER), 0, 40);
    await expect(node(a, IDENTIFIER).locator(".dg-node")).toHaveAttribute(
      "data-rect",
      "328,428,418,498",
    );
    // the second move of the same shape by the same person joins the first: one change
    await expect(pending(a)).toHaveText("● 1 pending");
  } finally {
    await a.close();
    await b.close();
  }
});
