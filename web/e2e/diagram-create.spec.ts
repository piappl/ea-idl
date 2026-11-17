import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";
const IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}";
const STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}";
/** Model::core::data: the identifier diagram's package (Store's too); Identifier is in core::common::types. */
const DATA = "{B68C47BB-5B85-42e7-8FD5-131C7126DCFB}";

type Obj = { element: string | null; name: string | null; rect: number[] };

const treeRow = (page: Page, name: string) =>
  page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: new RegExp(`^${name}$`) }) })
    .first();

async function expand(page: Page, name: string) {
  const item = treeRow(page, name);
  await expect(item).toBeVisible();
  if ((await item.getAttribute("aria-expanded")) !== "true") {
    await item.locator(".twisty").click();
    await expect(item).toHaveAttribute("aria-expanded", "true");
  }
}

async function openIdentifier(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  for (const name of ["Model", "core", "data"]) await expand(page, name);
  await page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: /^identifier$/ }) })
    .filter({ has: page.locator(".ico.diagram") })
    .dblclick();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await expect(page.locator(".dg-toolbox")).toBeVisible();
}

/** Unfold the toolbox's Connectors section. */
async function connectors(page: Page) {
  await page.locator(".dg-toolbox .dg-tt", { hasText: /^▸ Connectors$/ }).click();
}

const node = (page: Page, guid: string) => page.locator(`.react-flow__node[data-id="${guid}"]`);
const pending = (page: Page) => page.locator(".bar .pending");
const notice = (page: Page) => page.locator(".notice[role='status']");

async function view(request: APIRequestContext) {
  const r = await request.get(
    `${API}/diagrams/${encodeURIComponent(IDENT_DIAGRAM)}?token=${TOKEN}`,
  );
  return (await r.json()) as { objects: Obj[] };
}

async function changes(request: APIRequestContext) {
  const r = await request.get(`${API}/changes?token=${TOKEN}`);
  return r.ok() ? ((await r.json()) as { op: string }[]).map((c) => c.op) : [];
}

async function attributes(request: APIRequestContext, guid: string) {
  const r = await request.get(`${API}/items/${encodeURIComponent(guid)}?token=${TOKEN}`);
  return ((await r.json()) as { attributes: { name: string }[] }).attributes.map((a) => a.name);
}

async function post(request: APIRequestContext, path: string, data: unknown) {
  const r = await request.post(`${API}${path}?token=${TOKEN}`, { headers: WRITE, data });
  expect(r.ok(), await r.text()).toBe(true);
}

/** Store placed on the identifier diagram (beside Identifier) through the API, in a session on `focus`. */
async function placeStore(request: APIRequestContext, focus: string[], policy = "connected") {
  await post(request, "/session", { focus, policy });
  await post(request, "/ops", {
    op: "place",
    args: { diagram: IDENT_DIAGRAM, element: STORE, at: [480, 380] },
  });
}

/** The screen point of diagram point (x, y), measured from Identifier's box at (286, 387). */
async function screenAt(page: Page, x: number, y: number) {
  const box = await node(page, IDENTIFIER).boundingBox();
  if (!box) throw new Error("Identifier not visible");
  const k = await page
    .locator(".react-flow__viewport")
    .evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);
  return { x: box.x + (x - 286) * k, y: box.y + (y - 387) * k };
}

const centre = async (l: Locator) => {
  const b = await l.boundingBox();
  if (!b) throw new Error("not visible");
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
};

/** Select `from`, then drag its → handle onto `to` (Shift held at the release when `shift`). */
async function connectByHandle(page: Page, from: Locator, to: Locator, shift = false) {
  await from.locator(".dg-name").click();
  const handle = from.locator(".dg-handle");
  await expect(handle).toBeVisible();
  const a = await centre(handle);
  const b = await centre(to);
  await page.mouse.move(a.x, a.y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) {
    await page.mouse.move(a.x + ((b.x - a.x) * i) / 5, a.y + ((b.y - a.y) * i) / 5);
  }
  await expect(page.locator(".dg-link-line")).toBeVisible();
  if (shift) await page.keyboard.down("Shift");
  await page.mouse.up();
  if (shift) await page.keyboard.up("Shift");
}

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("the toolbox lists the server's tools; unverified connector types are marked", async ({
  page,
}) => {
  await openIdentifier(page);
  const box = page.locator(".dg-toolbox");
  await expect(box.locator(".dg-tt").first()).toHaveText("▾ IDL");
  await expect(box.locator("[data-tool='idl:struct']")).toContainText("Struct");
  // connector sections start folded
  await expect(box.locator("[data-tool='connector:Association']")).toHaveCount(0);
  await connectors(page);
  await expect(box.locator("[data-tool='connector:Association'] .dg-unverified")).toHaveCount(0);
  await expect(box.locator("[data-tool='connector:Aggregation']")).toHaveAttribute(
    "title",
    /EA storage for this type is not verified yet/,
  );
  await expect(page.locator(".dg-hint")).toContainText("drag its → handle");
});

test("create a Struct from the toolbox: placed at the click, selected, name focused", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  await page.locator("[data-tool='idl:struct']").click();
  await expect(page.locator(".dg-hint")).toHaveText(
    'Click on the canvas to place a new Struct in package "data".',
  );
  const at = await screenAt(page, 500, 400);
  await page.mouse.click(at.x, at.y);
  const name = page.locator(".props .ptitle input[aria-label='Name']");
  await expect(name).toHaveValue("NewStruct1");
  await expect(name).toBeFocused();
  await expect(pending(page)).toHaveText("● 1 pending");
  expect(await changes(request)).toEqual(["create_and_place"]);
  const made = (await view(request)).objects.find((o) => o.name === "NewStruct1");
  expect(made).toBeDefined();
  const [l, t, r, b] = made?.rect ?? [];
  expect(Math.abs(l - 500)).toBeLessThanOrEqual(4);
  expect(Math.abs(t - 400)).toBeLessThanOrEqual(4);
  expect([r - l, b - t]).toEqual([90, 70]); // eaedit's size for a class
  // the tool is put down after one placement
  await expect(page.locator(".dg-tool.on")).toHaveCount(0);
  // typing the name renames the new element
  await name.fill("Fresh");
  await name.press("Enter");
  await expect(page.locator(".react-flow__node .dg-name", { hasText: /^Fresh$/ })).toBeVisible();
});

test("a Struct placed past the top-left corner: the diagram makes room, nothing is covered", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  const before = (await view(request)).objects;
  await page.locator("[data-tool='idl:struct']").click();
  // above the top edge (the toolbox covers the left one)
  const at = await screenAt(page, 300, -24);
  await page.mouse.click(at.x, at.y);
  await expect(page.locator(".props .ptitle input[aria-label='Name']")).toHaveValue("NewStruct1");
  expect(await changes(request)).toEqual(["batch"]);
  const after = (await view(request)).objects;
  const made = after.find((o) => o.name === "NewStruct1");
  // the click point lands 8 px below the top edge; every other shape moved down by as much
  expect(made?.rect).toEqual([300, 8, 390, 78]);
  const old = before.find((o) => o.element === IDENTIFIER)?.rect ?? [];
  const now = after.find((o) => o.element === IDENTIFIER)?.rect ?? [];
  expect([now[0] - old[0], now[1] - old[1]]).toEqual([0, 32]);
});

test("a note from the toolbox: note text focused; Esc puts a tool down", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  await page.locator("[data-tool='idl:struct']").click();
  await page.keyboard.press("Escape");
  await expect(page.locator(".dg-tool.on")).toHaveCount(0);
  await expect(page.locator(".dg-hint")).toContainText("drag its → handle");
  const at = await screenAt(page, 500, 400);
  await page.mouse.click(at.x, at.y);
  expect(await changes(request)).toEqual([]);
  await page.locator("[data-tool='note']").click();
  await page.mouse.click(at.x, at.y);
  await expect(page.locator(".props textarea[aria-label='Note text']")).toBeFocused();
  expect(await changes(request)).toEqual(["add_note"]);
});

test("connect Store → Identifier by the handle: one Association, no attribute; Create attribute on request", async ({
  page,
  request,
}) => {
  await placeStore(request, []);
  await openIdentifier(page);
  const before = await attributes(request, STORE);
  await connectByHandle(page, node(page, STORE), node(page, IDENTIFIER));
  await expect(page.locator(".props .ptitle b")).toHaveText("Association");
  expect(await changes(request)).toEqual(["place", "connect"]);
  expect(await attributes(request, STORE)).toEqual(before);
  await expect(page.locator(".props")).toContainText("no matching attribute");
  await page.locator(".props").getByRole("button", { name: "Create attribute" }).click();
  await expect(page.locator(".props")).toContainText("matches attribute");
  expect(await attributes(request, STORE)).toEqual([...before, "identifier"]);
  expect(await changes(request)).toEqual(["place", "connect", "add_attribute_for"]);
});

test("Shift at the release makes a Generalization", async ({ page, request }) => {
  await placeStore(request, []);
  await openIdentifier(page);
  await connectByHandle(page, node(page, STORE), node(page, IDENTIFIER), true);
  await expect(page.locator(".props .ptitle b")).toHaveText("Generalization");
  expect(await changes(request)).toEqual(["place", "connect"]);
});

test("the Association tool: click the source (outlined), then the target", async ({
  page,
  request,
}) => {
  await placeStore(request, []);
  await openIdentifier(page);
  await connectors(page);
  await page.locator("[data-tool='connector:Association']").click();
  await expect(page.locator(".dg-hint")).toHaveText("Click the source class.");
  await node(page, STORE).locator(".dg-name").click();
  await expect(node(page, STORE)).toHaveClass(/dg-source/);
  await expect(page.locator(".dg-hint")).toHaveText("Now click the target class (Esc cancels).");
  await node(page, IDENTIFIER).locator(".dg-name").click();
  await expect(page.locator(".props .ptitle b")).toHaveText("Association");
  expect(await changes(request)).toEqual(["place", "connect"]);
  await expect(node(page, STORE)).not.toHaveClass(/dg-source/);
});

test("an unverified connector type is created with eaedit's warning in the status bar", async ({
  page,
  request,
}) => {
  await placeStore(request, []);
  await openIdentifier(page);
  await connectors(page);
  // EA's probe verified most kinds; an aggregation's end flag is still unverified.
  await page.locator("[data-tool='connector:Aggregation']").click();
  await node(page, STORE).locator(".dg-name").click();
  await node(page, IDENTIFIER).locator(".dg-name").click();
  await expect(notice(page)).toContainText("no EA-verified defaults");
  await expect(page.locator(".props .ptitle b")).toHaveText("Aggregation");
  expect(await changes(request)).toEqual(["place", "connect"]);
});

test("an Association tool ending on a note makes a note link and says so", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  await connectors(page);
  await page.locator("[data-tool='connector:Association']").click();
  await node(page, IDENTIFIER).locator(".dg-name").click();
  await page.locator(".react-flow__node-note").first().click();
  await expect(notice(page)).toHaveText("a note can only be linked — created a note link");
  await expect(page.locator(".props .ptitle b")).toHaveText("NoteLink");
  expect(await changes(request)).toEqual(["link_note"]);
});

test("the handle onto a note links the note", async ({ page, request }) => {
  await openIdentifier(page);
  const note = page.locator(".react-flow__node-note").first();
  await connectByHandle(page, node(page, IDENTIFIER), note);
  await expect(page.locator(".props .ptitle b")).toHaveText("NoteLink");
  expect(await changes(request)).toEqual(["link_note"]);
});

test("drag MessageHeader from the tree onto the diagram: placed at the drop", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  await expand(page, "message");
  const at = await screenAt(page, 480, 300);
  const pane = page.locator(".react-flow__pane");
  const box = await pane.boundingBox();
  if (!box) throw new Error("pane not visible");
  await treeRow(page, "MessageHeader").dragTo(pane, {
    targetPosition: { x: at.x - box.x, y: at.y - box.y },
  });
  await expect(pending(page)).toHaveText("● 1 pending");
  expect(await changes(request)).toEqual(["place"]);
  const placed = (await view(request)).objects.find((o) => o.name === "MessageHeader");
  expect(Math.abs((placed?.rect[0] ?? 0) - 480)).toBeLessThanOrEqual(4);
  expect(Math.abs((placed?.rect[1] ?? 0) - 300)).toBeLessThanOrEqual(4);
  // dropped again: already there, so it is only selected
  await treeRow(page, "MessageHeader").dragTo(pane, { targetPosition: { x: 10, y: 10 } });
  await expect(page.locator(".props .ptitle input[aria-label='Name']")).toHaveValue(
    "MessageHeader",
  );
  expect(await changes(request)).toEqual(["place"]);
});

test("+N lists the related elements; Show places one in eaedit's free spot", async ({
  page,
  request,
}) => {
  await openIdentifier(page);
  await node(page, IDENTIFIER).locator(".dg-badge").click();
  const related = page.locator(".props .related-off");
  await expect(related).toBeInViewport();
  const store = related.locator(".rel").filter({ hasText: "Store" });
  await store.getByRole("button", { name: "Show" }).click();
  await expect(node(page, STORE)).toBeVisible();
  expect(await changes(request)).toEqual(["place"]);
  await expect(related.locator(".rel").filter({ hasText: "Store" })).toHaveCount(0);
});

test("a connector across packages under a narrow focus: the refusal offers widening; nothing is created", async ({
  page,
  request,
}) => {
  await placeStore(request, [DATA], "package");
  await openIdentifier(page);
  const asked: string[] = [];
  page.on("dialog", (d) => {
    asked.push(d.message());
    void d.dismiss();
  });
  await connectByHandle(page, node(page, STORE), node(page, IDENTIFIER));
  await expect(notice(page)).toContainText("is outside the focus");
  expect(asked).toHaveLength(1);
  expect(asked[0]).toContain("widen to include it and retry?");
  expect(await changes(request)).toEqual(["place"]);
});
