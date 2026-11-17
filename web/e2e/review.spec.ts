import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";

const API = "/api/models/nafv4";
const STORE = "{5C0D4783-4C92-4259-913B-A97DD9F3C93C}";
const IDENT_DIAGRAM = "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}";
const IDENTIFIER = "{EC587696-C9DF-4034-A8AC-17DB9476DDA3}";
const HEADER_DIAGRAM = "{AB1BB5D2-0D2E-4131-8218-18084E0FE5E1}";

type Obj = { element: string | null; rect: number[] };

/** The stored rect of `element` on `diagram`, or the first placed element's when `element` is null. */
async function placed(request: APIRequestContext, diagram: string, element: string | null) {
  const view = await (
    await request.get(`${API}/diagrams/${encodeURIComponent(diagram)}?token=${TOKEN}`)
  ).json();
  const o = (view.objects as Obj[]).find((x) => (element ? x.element === element : !!x.element));
  return o as { element: string; rect: number[] };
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

/** Open every folded layout group, so its changes are listed. */
async function unfold(page: Page) {
  const folded = review(page).getByRole("button", { name: "Show each change" });
  await expect(folded.first()).toBeVisible();
  while ((await folded.count()) > 0) await folded.first().click();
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

  const serial = (await (await request.get(`${API}/changes?token=${TOKEN}`)).json())[0].serial;

  await page.goto(`/?token=${TOKEN}`);
  const asked: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/review/diagrams/")) asked.push(r.url());
  });
  await openReview(page);
  await unfold(page);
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
  // both sides were asked for with only this change's marks
  expect(asked.some((u) => u.includes("side=before") && u.includes(`change=${serial}`))).toBe(true);
  expect(asked.some((u) => u.includes("side=after") && u.includes(`change=${serial}`))).toBe(true);

  // Open shows the diagram with the change's element ringed
  await review(page).locator(".rv-dia").getByRole("button", { name: "Open" }).click();
  await expect(
    page.locator(`.dg-canvas .react-flow__node.rv-ring[data-id="${IDENTIFIER}"]`),
  ).toHaveCount(1);
});

test("going back to a change shows its diagram fitted again", async ({ page, request }) => {
  const a = await placed(request, IDENT_DIAGRAM, IDENTIFIER);
  await op(request, "set_bounds", {
    diagram: IDENT_DIAGRAM,
    element: IDENTIFIER,
    rect: [a.rect[0] + 100, a.rect[1], a.rect[2] + 100, a.rect[3]],
  });
  // the other change far away on another diagram, so its fit would leave the first shape off the pane
  const b = await placed(request, HEADER_DIAGRAM, null);
  const far = 1200;
  await op(request, "set_bounds", {
    diagram: HEADER_DIAGRAM,
    element: b.element,
    rect: [b.rect[0] + far, b.rect[1] + far, b.rect[2] + far, b.rect[3] + far],
  });
  await page.goto(`/?token=${TOKEN}`);
  await openReview(page);
  await unfold(page);
  const pick = (n: number) => review(page).locator(".rv-op").nth(n).locator(".rv-pick").click();
  const canvas = review(page).locator('.rv-canvas[data-side="before"]');
  const inside = async (guid: string) => {
    const node = canvas.locator(`.react-flow__node[data-id="${guid}"]`);
    await expect(node).toBeVisible();
    const [box, pane] = [await node.boundingBox(), await canvas.boundingBox()];
    if (!box || !pane) return false;
    return (
      box.x >= pane.x - 1 &&
      box.y >= pane.y - 1 &&
      box.x + box.width <= pane.x + pane.width + 1 &&
      box.y + box.height <= pane.y + pane.height + 1
    );
  };
  await pick(0);
  await expect.poll(() => inside(IDENTIFIER)).toBe(true);
  await pick(1);
  await expect.poll(() => inside(b.element)).toBe(true);
  await pick(0);
  await expect.poll(() => inside(IDENTIFIER)).toBe(true);
});

test("the IDL diff shows the added attribute", async ({ page, request }) => {
  await op(request, "add_attribute", { el: STORE, name: "review_extra", type: "long" });
  await page.goto(`/?token=${TOKEN}`);
  await openReview(page);
  const added = review(page).locator(".rv-idl .idl.diff .add", { hasText: "review_extra" });
  await expect(added).toBeVisible({ timeout: 20_000 });
});

test("moves of one shape are one change; a diagram's layout folds into one group that reverts at once", async ({
  page,
  request,
}) => {
  page.on("dialog", (d) => d.accept());
  await page.goto(`/?token=${TOKEN}`);
  const ident = (await placed(request, IDENT_DIAGRAM, IDENTIFIER)).rect;
  const moved = (dx: number) => [ident[0] + dx, ident[1], ident[2] + dx, ident[3]];
  await op(request, "set_bounds", { diagram: IDENT_DIAGRAM, element: IDENTIFIER, rect: moved(8) });
  await op(request, "set_bounds", { diagram: IDENT_DIAGRAM, element: IDENTIFIER, rect: moved(16) });
  await expect(page.locator(".bar .pending")).toHaveText("● 1 pending");
  const other = await placed(request, HEADER_DIAGRAM, null);
  const [l, t, r, b] = other.rect;
  await op(request, "set_bounds", {
    diagram: HEADER_DIAGRAM,
    element: other.element,
    rect: [l + 8, t, r + 8, b],
  });
  await op(request, "set_bounds", { diagram: IDENT_DIAGRAM, element: IDENTIFIER, rect: moved(24) });
  await expect(page.locator(".bar .pending")).toHaveText("● 3 pending");
  // the pending count opens the review
  await page.locator(".bar .pending").click();
  await expect(review(page)).toBeVisible();
  const layout = review(page).locator(".rv-layout").filter({ hasText: "identifier" });
  await expect(layout.locator(".rv-grp")).toContainText("Layout of identifier");
  await expect(layout.locator(".rv-grp")).toContainText("2 changes");
  await expect(layout.locator(".rv-op")).toHaveCount(0);
  await layout.getByRole("button", { name: "Show each change" }).click();
  await expect(layout.locator(".rv-op")).toHaveCount(2);
  await layout.getByRole("button", { name: "Revert group" }).click();
  await expect(page.locator(".bar .pending")).toHaveText("● 1 pending");
  expect((await placed(request, IDENT_DIAGRAM, IDENTIFIER)).rect).toEqual(ident);
});

test("a change lists what it wrote; placing and taking off again leaves nothing", async ({
  page,
  request,
}) => {
  await page.goto(`/?token=${TOKEN}`);
  await op(request, "place", { diagram: HEADER_DIAGRAM, element: STORE });
  await expect(page.locator(".bar .pending")).toHaveText("● 1 pending");
  await op(request, "remove_from_diagram", { diagram: HEADER_DIAGRAM, element: STORE });
  await expect(page.locator(".bar .pending")).toHaveCount(0);

  await op(request, "create_and_place", {
    diagram: IDENT_DIAGRAM,
    package: "Model::core::data",
    type: "Class",
    stereotypes: ["NAFv4-Core::DataElement", "IDL::idlStruct"],
    at: [600, 40],
  });
  await openReview(page);
  const change = review(page).locator(".rv-op").first();
  await expect(change.locator(".rv-effsum")).toContainText("+2 tags");
  await change.locator(".rv-pick").click();
  const wrote = review(page).locator(".rv-effects");
  await expect(wrote).toContainText("tag URI");
  await expect(wrote).toContainText("tag isEncapsulated");
  await expect(wrote).not.toContainText("minimum");
});
