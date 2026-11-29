import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const P6 = "{EB2441A2-EE65-42fe-A5FD-350317D3216F}";
const ASSET1 = "{787820BD-43DC-424c-81C3-BA7A076C417C}";
const ASSET2 = "{45EF1F2C-6C51-49c0-8EFE-2E4CED2BC1CF}";
const FRAGMENT = "{1D767722-FAF4-4264-A66D-A8AED18CC004}";
const MSG_1 = "{DFC8864D-8C70-4576-9254-D5FE6F86143E}";
const MSG_2 = "{CC7B66A2-F6F1-4738-93D3-5AD79EFF2C39}";
const MSG_3 = "{D0DF914E-4850-404c-98F5-D518EDDF0EFF}";

type Message = { guid: string; order: number; y: number };

async function discard(request: APIRequestContext) {
  const r = await request.delete(`${API}/session?token=${TOKEN}`, { headers: WRITE });
  expect(r.ok()).toBe(true);
}

async function changes(request: APIRequestContext) {
  const r = await request.get(`${API}/changes?token=${TOKEN}`);
  return ((await r.json()) as { op: string }[]).map((c) => c.op);
}

type Effect = {
  what: string;
  item: string | null;
  fields: { field: string; before: string | null; after: string | null }[];
};

/** Per message the session's one change renumbered, its number before and after, from the review. */
async function renumbered(request: APIRequestContext) {
  const r = await request.get(`${API}/review?token=${TOKEN}`);
  const review = (await r.json()) as { groups: { changes: { op: string; effects: Effect[] }[] }[] };
  const out: Record<string, (string | null)[]> = {};
  for (const g of review.groups)
    for (const c of g.changes)
      for (const e of c.effects)
        for (const f of e.fields)
          if (c.op === "set_message_order" && e.item && /seq/i.test(f.field))
            out[e.item] = [f.before, f.after];
  return out;
}

async function view(request: APIRequestContext) {
  const r = await request.get(`${API}/diagrams/${encodeURIComponent(P6)}?token=${TOKEN}`);
  return (await r.json()) as {
    messages: Message[];
    objects: { element: string; rect: number[] }[];
  };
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

async function openP6(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  for (const name of ["Model", "p6"]) await expand(page, name);
  await row(page, "p6", "diagram").dblclick();
  await expect(page.locator(".dg-lifeline").first()).toBeVisible();
}

/** The canvas zoom: screen px per model px. */
const zoom = (page: Page) =>
  page
    .locator(".react-flow__viewport")
    .evaluate((e) => new DOMMatrix(getComputedStyle(e).transform).a);

/** Press at the middle of the locator's box, move by (dx, dy) model px, release. */
async function dragBy(page: Page, target: Locator, dx: number, dy: number) {
  const box = await target.boundingBox();
  if (!box) throw new Error("not visible");
  const k = await zoom(page);
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 5; i++) await page.mouse.move(x + (dx * k * i) / 5, y + (dy * k * i) / 5);
  await page.mouse.up();
}

/** A click at the middle of the locator's box (a message's line has no height for Playwright's own click). */
async function clickAt(page: Page, target: Locator, button: "left" | "right" = "left") {
  const box = await target.boundingBox();
  if (!box) throw new Error("not visible");
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2, { button });
}

const message = (page: Page, guid: string) => page.locator(`.dg-message[data-guid="${guid}"]`);

/** The messages as the canvas draws them, top to bottom: [guid, order, y]. */
const drawn = (page: Page) =>
  page
    .locator(".dg-message")
    .evaluateAll((els) =>
      els
        .map((e) => [
          e.getAttribute("data-guid"),
          Number(e.getAttribute("data-order")),
          Number(e.getAttribute("data-y")),
        ])
        .sort((a, b) => (a[2] as number) - (b[2] as number)),
    );

test.beforeEach(async ({ request }) => discard(request));
test.afterEach(async ({ request }) => discard(request));

test("p6 opens on the canvas: lifelines, the fragment, the notes and the messages", async ({
  page,
}) => {
  await openP6(page);
  // two lifelines, each a head and a dashed line down
  for (const guid of [ASSET1, ASSET2]) {
    const lifeline = page.locator(`.react-flow__node[data-id="${guid}"] .dg-lifeline`);
    await expect(lifeline.locator(".dg-lifeline-head")).toBeVisible();
    await expect(lifeline.locator(".dg-lifeline-dash")).toHaveCSS("stroke-dasharray", "6px, 3px");
  }
  await expect(page.locator(".dg-lifeline .dg-name")).toHaveText(["Asset2", "Asset1"]);
  await expect(
    page.locator(`.react-flow__node[data-id="${FRAGMENT}"] .dg-fragment-tab`),
  ).toHaveText("alt InteractionFragment1");
  await expect(page.locator(".react-flow__node .dg-note")).toHaveCount(2);
  // the messages in their order, where the renderer draws them, with their labels
  expect(await drawn(page)).toEqual([
    [MSG_1, 1, 174],
    [MSG_2, 2, 286],
    [MSG_3, 3, 374],
  ]);
  await expect(message(page, MSG_1).locator("text")).toHaveText("Message1(Argument1)");
  await expect(message(page, MSG_2).locator("text")).toHaveText([
    "Message2(Argument2)",
    "return_value",
  ]);
  // what EA's GUI makes there: lifelines, messages (open: no handle draws one) and a note
  await expect(page.locator(".dg-toolbox .dg-tt")).toHaveText([
    "▾ Lifelines",
    "▾ Messages",
    "▾ Basic",
  ]);
  await expect(page.locator(".dg-toolbox .dg-tool")).toHaveCount(5);
  await expect(page.locator('.dg-toolbox .dg-tool[data-tool="lifeline"]')).toBeVisible();
  await expect(page.locator('.dg-toolbox .dg-tool[data-tool="note"]')).toBeVisible();
});

/** A lifeline's head on the canvas. */
const head = (page: Page, guid: string) =>
  page.locator(`.react-flow__node[data-id="${guid}"] .dg-lifeline-head`);

/** Pick a message tool (unfolding the Messages section), then click the source and the target heads. */
async function drawMessage(page: Page, tool: string, source: string, target: string) {
  const section = page.locator(".dg-toolbox .dg-tt", { hasText: /Messages$/ });
  if ((await section.getAttribute("aria-expanded")) !== "true") await section.click();
  await page.locator(`.dg-toolbox [data-tool="${tool}"]`).click();
  await expect(page.locator(".dg-hint")).toHaveText("Click the source.");
  await head(page, source).click();
  await expect(page.locator(".dg-hint")).toHaveText("Now click the target (Esc cancels).");
  await head(page, target).click();
}

test("the Lifeline tool clicked just above the heads: a lifeline at the top margin, no room made", async ({
  page,
  request,
}) => {
  await openP6(page);
  const k = await zoom(page);
  const heads = await Promise.all([ASSET1, ASSET2].map((g) => head(page, g).boundingBox()));
  const rightmost = Math.max(...heads.map((h) => (h ? h.x + h.width : 0)));
  const top = heads[0]?.y ?? 0;
  await page.locator('.dg-toolbox [data-tool="lifeline"]').click();
  // the heads start at y 50: 70 px higher is past the diagram's top
  await page.mouse.click(rightmost + 30 * k, top - 70 * k);
  await expect(page.locator(".dg-lifeline")).toHaveCount(3);
  expect(await changes(request)).toEqual(["create_and_place"]);
});

test("the Message tool: one create_message from lifeline to lifeline, drawn last", async ({
  page,
  request,
}) => {
  await openP6(page);
  await drawMessage(page, "message:sync", ASSET1, ASSET2);
  await expect(page.locator(".dg-message")).toHaveCount(4);
  expect(await changes(request)).toEqual(["create_message"]);
  const created = (await view(request)).messages.find(
    (m) => ![MSG_1, MSG_2, MSG_3].includes(m.guid),
  );
  if (!created) throw new Error("no new message");
  expect(created.order).toBe(4);
  // drawn at its order: below the others, solid, and selected
  const rows = await drawn(page);
  expect(rows.at(-1)?.slice(0, 2)).toEqual([created.guid, 4]);
  const arrow = message(page, created.guid);
  await expect(arrow).toHaveClass(/\bsync\b/);
  await expect(arrow).toHaveClass(/\bselected\b/);
  await expect(arrow.locator(".dg-message-line")).toHaveCSS("stroke-dasharray", "none");
});

test("the Reply tool draws a dashed reply; the same lifeline twice is a self message", async ({
  page,
  request,
}) => {
  await openP6(page);
  await drawMessage(page, "message:reply", ASSET2, ASSET1);
  await expect(page.locator(".dg-message")).toHaveCount(4);
  const reply = (await view(request)).messages.find((m) => m.order === 4);
  if (!reply) throw new Error("no new message");
  await expect(message(page, reply.guid)).toHaveClass(/\breply\b/);
  await expect(message(page, reply.guid).locator(".dg-message-line")).not.toHaveCSS(
    "stroke-dasharray",
    "none",
  );
  await drawMessage(page, "message:async", ASSET1, ASSET1);
  await expect(page.locator(".dg-message")).toHaveCount(5);
  const self = (await view(request)).messages.find((m) => m.order === 5) as
    | (Message & { source: string; target: string })
    | undefined;
  expect([self?.source, self?.target]).toEqual([ASSET1, ASSET1]);
  // a self message is the small loop: out to the right, down and back
  await expect(message(page, self?.guid ?? "").locator(".dg-message-line")).toHaveAttribute(
    "d",
    /^M [\d.]+,[\d.]+ L [\d.]+,[\d.]+ L [\d.]+,[\d.]+ L [\d.]+,[\d.]+$/,
  );
  expect(await changes(request)).toEqual(["create_message", "create_message"]);
});

test("the Lifeline tool adds a lifeline right of the others, as tall; undo removes it", async ({
  page,
  request,
}) => {
  await openP6(page);
  const before = await view(request);
  const lifelines = before.objects.filter((o) => [ASSET1, ASSET2].includes(o.element));
  const right = Math.max(...lifelines.map((o) => o.rect[2]));
  const bottom = Math.max(...lifelines.map((o) => o.rect[3]));
  // onto empty canvas inside the diagram, just right of the lifelines, halfway down (nothing is there)
  const k = await zoom(page);
  const heads = await Promise.all([ASSET1, ASSET2].map((g) => head(page, g).boundingBox()));
  const rightmost = Math.max(...heads.map((h) => (h ? h.x + h.width : 0)));
  const top = heads[0]?.y ?? 0;
  const pane = page.locator(".dg-canvas .react-flow__pane");
  const box = await pane.boundingBox();
  if (!box) throw new Error("pane not visible");
  await page.locator('.dg-toolbox [data-tool="lifeline"]').click();
  await page.mouse.click(rightmost + 30 * k, top + 200 * k);
  await expect(page.locator(".dg-lifeline")).toHaveCount(3);
  expect(await changes(request)).toEqual(["create_and_place"]);
  const added = (await view(request)).objects.find(
    (o) => !before.objects.some((b) => b.element === o.element),
  );
  if (!added) throw new Error("no new lifeline");
  const [l, t, r, b] = added.rect;
  expect(l).toBeGreaterThan(right);
  expect([t, r - l, b]).toEqual([50, 90, bottom]);
  // its name is being edited: leave it, then undo
  await page.keyboard.press("Escape");
  await page
    .locator(".dg-canvas .react-flow__pane")
    .click({ position: { x: 5, y: box.height - 5 } });
  await page.keyboard.press("Control+z");
  await expect(page.locator(".dg-lifeline")).toHaveCount(2);
  expect(await changes(request)).toEqual([]);
});

test("a message dragged above another runs one set_message_order, kept after a reload", async ({
  page,
  request,
}) => {
  await openP6(page);
  // AlternativeMessage (third, at 374) up between Message1 (174) and Message2 (286)
  await dragBy(page, message(page, MSG_3).locator(".dg-message-hit"), 0, 230 - 374);
  await expect.poll(() => changes(request)).toEqual(["set_message_order"]);
  // the review lists what it wrote: the two messages that swapped places renumbered
  expect(await renumbered(request)).toEqual({ [MSG_3]: ["3", "2"], [MSG_2]: ["2", "3"] });
  // it took the second place: the canvas draws it there now, and after a reload
  await expect
    .poll(() => drawn(page))
    .toEqual([
      [MSG_1, 1, 174],
      [MSG_3, 2, 286],
      [MSG_2, 3, 374],
    ]);
  await openP6(page);
  expect(await drawn(page)).toEqual([
    [MSG_1, 1, 174],
    [MSG_3, 2, 286],
    [MSG_2, 3, 374],
  ]);
  expect((await view(request)).messages.map((m) => m.guid)).toEqual([MSG_1, MSG_3, MSG_2]);
});

test("a message dropped where it is changes nothing; a message cannot be hidden, only deleted", async ({
  page,
  request,
}) => {
  await openP6(page);
  await dragBy(page, message(page, MSG_2).locator(".dg-message-hit"), 0, 20);
  await clickAt(page, message(page, MSG_2).locator(".dg-message-hit"), "right");
  const menu = page.locator(".dg-menu");
  await expect(menu.getByRole("menuitem")).toHaveText(["Delete from model…"]);
  await page.keyboard.press("Escape");
  await clickAt(page, message(page, MSG_2).locator(".dg-message-hit"));
  await page.keyboard.press("Delete");
  // Del did nothing either (the message has no link row to hide)
  await expect(message(page, MSG_2)).toBeVisible();
  expect(await changes(request)).toEqual([]);
});

test("a lifeline moves with set_bounds by its head; its messages follow it", async ({
  page,
  request,
}) => {
  await openP6(page);
  const head = page.locator(`.react-flow__node[data-id="${ASSET2}"] .dg-lifeline-head`);
  const before = await message(page, MSG_1).locator(".dg-message-line").getAttribute("d");
  await dragBy(page, head, 40, 0);
  await expect.poll(() => changes(request)).toEqual(["set_bounds"]);
  const rect = (await view(request)).objects.find((o) => o.element === ASSET2)?.rect;
  // moved 40 right; its left and top land on the grid as any moved shape's do
  expect(rect).toEqual([392, 52, 482, 407]);
  // Message1 now ends at the moved lifeline's centre (437)
  await expect(message(page, MSG_1).locator(".dg-message-line")).toHaveAttribute(
    "d",
    "M 136,174 L 437,174",
  );
  expect(before).toBe("M 136,174 L 398,174");
});

test("the fragment moves with one set_bounds when dragged by its tab", async ({
  page,
  request,
}) => {
  await openP6(page);
  const before = (await view(request)).objects.find((o) => o.element === FRAGMENT)?.rect;
  if (!before) throw new Error("no fragment on p6");
  const tab = page.locator(`.react-flow__node[data-id="${FRAGMENT}"] .dg-fragment-tab`);
  await dragBy(page, tab, 40, 30);
  await expect.poll(() => changes(request)).toEqual(["set_bounds"]);
  const after = (await view(request)).objects.find((o) => o.element === FRAGMENT)?.rect;
  if (!after) throw new Error("the fragment left p6");
  // moved by about (40, 30), within the grid the left and top land on; its size kept
  expect(Math.abs(after[0] - before[0] - 40)).toBeLessThanOrEqual(10);
  expect(Math.abs(after[1] - before[1] - 30)).toBeLessThanOrEqual(10);
  expect([after[2] - after[0], after[3] - after[1]]).toEqual([
    before[2] - before[0],
    before[3] - before[1],
  ]);
});

test("a released message stays where it was dropped while the server answers; the reorder says the SVG lags", async ({
  page,
  request,
}) => {
  await openP6(page);
  // the answer to the reorder comes late
  let release: () => void = () => {};
  const held = new Promise<void>((r) => {
    release = r;
  });
  await page.route("**/ops?*", async (route) => {
    await held;
    await route.continue();
  });
  await page.route("**/ops", async (route) => {
    await held;
    await route.continue();
  });
  const hit = message(page, MSG_3).locator(".dg-message-hit");
  await dragBy(page, hit, 0, 230 - 374);
  const dropped = Number(await message(page, MSG_3).getAttribute("data-y"));
  // the pointer moves on after the release: the message does not follow it
  const k = await zoom(page);
  await page.mouse.move(400, 400 + 80 * k);
  await page.mouse.move(400, 420 + 80 * k);
  await expect(message(page, MSG_3)).toHaveAttribute("data-y", String(dropped));
  release();
  await expect.poll(() => changes(request)).toEqual(["set_message_order"]);
  // the stored positions were not rewritten (EA parity): the view says the Server SVG shows the old ones
  await expect(page.locator(".dg-notice")).toContainText("Server SVG");
});

/** Drag the class Store from the tree onto empty canvas at the top right of p6 (the toolbox is at the top left). */
async function dropStore(page: Page) {
  await expand(page, "core");
  await expand(page, "data");
  const store = page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: /^Store$/ }) })
    .first();
  const pane = page.locator(".dg-canvas .react-flow__pane");
  const box = await pane.boundingBox();
  if (!box) throw new Error("pane not visible");
  await store.dragTo(pane, { targetPosition: { x: box.width - 40, y: 30 } });
}

test("a class dropped onto a sequence diagram becomes an instance or itself as a lifeline; undo", async ({
  page,
  request,
}) => {
  await openP6(page);
  await dropStore(page);
  const menu = page.getByRole("menu", { name: "Drop as" });
  await expect(menu.getByRole("menuitem")).toHaveText(["As instance", "As link", "Cancel"]);
  await menu.getByRole("menuitem", { name: "As instance" }).click();
  await expect(page.locator(".dg-lifeline")).toHaveCount(3);
  expect(await changes(request)).toEqual(["create_instance_lifeline"]);
  // the instance of Store is named after its classifier, 90 wide from the top margin
  await expect(page.locator(".dg-lifeline", { hasText: ": Store" })).toBeVisible();
  const added = (await view(request)).objects.find(
    (o) => ![ASSET1, ASSET2, FRAGMENT].includes(o.element),
  );
  expect(added && [added.rect[1], added.rect[2] - added.rect[0]]).toEqual([50, 90]);
  await page.keyboard.press("Control+z");
  await expect(page.locator(".dg-lifeline")).toHaveCount(2);
  expect(await changes(request)).toEqual([]);
  // as itself
  await dropStore(page);
  await menu.getByRole("menuitem", { name: "As link" }).click();
  await expect(page.locator(".dg-lifeline .dg-name", { hasText: /^Store$/ })).toBeVisible();
  expect(await changes(request)).toEqual(["place_lifeline"]);
  // Cancel runs nothing
  await page.keyboard.press("Control+z");
  await dropStore(page);
  await menu.getByRole("menuitem", { name: "Cancel" }).click();
  await expect(menu).toHaveCount(0);
  expect(await changes(request)).toEqual([]);
});

test("a fragment's operands are added, renamed and deleted from its properties", async ({
  page,
  request,
}) => {
  await openP6(page);
  await page.locator(".dg-fragment-tab").click();
  const props = page.locator(".props");
  await expect(props.getByText("Operands")).toBeVisible();
  await props.getByLabel("New operand guard").fill("x > 2");
  await props.getByLabel("New operand guard").press("Enter");
  await expect(page.locator(".dg-operand-guard")).toHaveText(["[x > 2]"]);
  await props.getByLabel("New operand guard").fill("else");
  await props.getByLabel("New operand guard").press("Enter");
  // the second one goes at the bottom, below a dashed divider
  await expect(page.locator(".dg-operand-guard")).toHaveText(["[x > 2]", "[else]"]);
  await expect(page.locator(".dg-operand-divider")).toHaveCount(1);
  await props.getByLabel("Guard of operand 1").fill("ready");
  await props.getByLabel("Guard of operand 1").press("Enter");
  await expect(page.locator(".dg-operand-guard")).toHaveText(["[ready]", "[else]"]);
  await props.getByLabel("Delete operand 2").click();
  await expect(page.locator(".dg-operand-guard")).toHaveText(["[ready]"]);
  expect(await changes(request)).toEqual([
    "add_operand",
    "add_operand",
    "update_operand",
    "delete_operand",
  ]);
});

test("a lifeline is given a classifier from its properties", async ({ page, request }) => {
  await openP6(page);
  await dropStore(page);
  await page
    .getByRole("menu", { name: "Drop as" })
    .getByRole("menuitem", { name: "As instance" })
    .click();
  await expect(page.locator(".dg-lifeline", { hasText: ": Store" })).toBeVisible();
  // the new instance is selected: its Classifier is Store; clearing it leaves an unnamed instance
  const classifier = page.locator(".props").getByLabel("Classifier");
  await expect(classifier.locator("option:checked")).toHaveText(/Store$/);
  await classifier.selectOption({ label: "— (none)" });
  await expect.poll(() => changes(request)).toEqual(["create_instance_lifeline", "set_classifier"]);
  await expect(page.locator(".dg-lifeline", { hasText: ": Store" })).toHaveCount(0);
});
