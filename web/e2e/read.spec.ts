import { expect, type Page, test } from "@playwright/test";
import { TOKEN } from "./constants";

const MODEL = "nafv4";

const ids = {
  identifier: "{7306E1C6-9918-4bfd-8CED-195E4F5AE8DC}",
  header: "{AB1BB5D2-0D2E-4131-8218-18084E0FE5E1}",
};

// A treeitem's accessible name carries its icon and stereotype too, so match the label itself.
// A package and the diagram inside it can share a name; kind picks which one.
const row = (page: Page, name: string, kind = "package") =>
  page
    .getByRole("treeitem")
    .filter({ has: page.locator(".label", { hasText: new RegExp(`^${name}$`) }) })
    .filter({ has: page.locator(`.icon[title=${kind}]`) })
    .first();

async function expand(page: Page, name: string) {
  const item = row(page, name);
  await expect(item).toBeVisible();
  if ((await item.getAttribute("aria-expanded")) !== "true") {
    await item.locator(".twisty").click();
    await expect(item).toHaveAttribute("aria-expanded", "true");
  }
}

async function open(page: Page) {
  await page.goto(`/?token=${TOKEN}`);
  await expand(page, "Model");
}

async function openDiagram(page: Page, name: string) {
  await row(page, name, "diagram").dblclick();
}

test("tree to diagram", async ({ page }) => {
  await open(page);
  await expand(page, "core");
  await expand(page, "data");
  await openDiagram(page, "identifier");
  await expect(page.locator(".react-flow__node")).toHaveCount(5);
  // the token became a cookie and left the address bar
  expect(page.url()).not.toContain("token");
});

for (const name of ["identifier", "header"] as const) {
  test(`matches server svg: ${name}`, async ({ page, request }) => {
    const svg = await (
      await request.get(
        `/api/models/${MODEL}/diagrams/${encodeURIComponent(ids[name])}/svg?token=${TOKEN}`,
      )
    ).text();
    const expected = new Map<string, string>();
    for (const m of svg.matchAll(/data-ea-guid="([^"]+)"[^>]*?data-ea-rect="([^"]+)"/g)) {
      expected.set(m[1], m[2]);
    }
    expect(expected.size).toBeGreaterThan(0);

    await open(page);
    await expand(page, "core");
    await expand(page, name === "identifier" ? "data" : "message");
    await openDiagram(page, name);
    const nodes = page.locator(".react-flow__node [data-guid][data-rect]");
    await expect(nodes.first()).toBeVisible();
    const drawn = await nodes.evaluateAll((els) =>
      els.map((e) => [e.getAttribute("data-guid"), e.getAttribute("data-rect")]),
    );
    let compared = 0;
    for (const [guid, rect] of drawn) {
      if (!guid) continue;
      expect(expected.get(guid), `rect of ${guid}`).toBe(rect);
      compared++;
    }
    expect(compared).toBeGreaterThan(0);
  });
}

test("properties", async ({ page }) => {
  await open(page);
  await expand(page, "L7");
  await openDiagram(page, "L7");
  // DataMessage is on the L7 diagram; the canvas shows it as "message::DataMessage".
  await page.locator(".react-flow__node .dg-name", { hasText: /^message::DataMessage$/ }).click();
  // The Connectors table follows the attributes one, so scope to the table under "Attributes".
  const rows = page.locator(".props h2:text-is('Attributes') + table tbody tr");
  await expect(rows).toHaveCount(8);
  const body = rows.filter({ has: page.getByRole("cell", { name: "body", exact: true }) });
  await expect(body.locator(".marker.linked")).toHaveText("●");
});

for (const size of [
  { width: 1280, height: 720 },
  { width: 1024, height: 600 },
]) {
  test(`no page scroll at ${size.width}x${size.height}`, async ({ page }) => {
    await page.setViewportSize(size);
    await open(page);
    await expand(page, "core");
    await expand(page, "message");
    await expand(page, "data");
    await expand(page, "recursion");
    await openDiagram(page, "header");
    await expect(page.locator(".react-flow__node").first()).toBeVisible();
    const m = await page.evaluate(() => ({
      sh: document.documentElement.scrollHeight,
      ih: innerHeight,
      sw: document.documentElement.scrollWidth,
      iw: innerWidth,
    }));
    expect(m.sh).toBeLessThanOrEqual(m.ih);
    expect(m.sw).toBeLessThanOrEqual(m.iw);
  });
}

for (const name of ["p6", "p2", "message"]) {
  test(`${name} is read-only: server svg, no canvas`, async ({ page }) => {
    await open(page);
    if (name === "message") await expand(page, "core");
    await expand(page, name);
    await openDiagram(page, name);
    const img = page.locator(".dg-svg img");
    await expect(img).toBeVisible();
    await expect(img).toHaveAttribute("src", /\/diagrams\/.+\/svg$/);
    await expect
      .poll(() => img.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0))
      .toBe(true);
    await expect(page.locator(".react-flow__pane")).toHaveCount(0);
  });
}
