import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import { TOKEN } from "./constants";

const MODEL = "nafv4";

// A treeitem's accessible name carries its icon and stereotype too, so match the label itself.
// A package and the diagram inside it can share a name; kind picks which one.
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

/** Every nafv4 diagram the canvas draws (the server's own parity test checks the same list). */
const CANVAS = [
  "identifier",
  "header",
  "L7",
  "flexible",
  "message",
  "measurement",
  "sequences",
  "uuid",
  "recursion",
  "p2",
];

type Entry = { guid: string; name: string | null; editable: boolean };

async function entries(request: APIRequestContext): Promise<Entry[]> {
  return (await request.get(`/api/models/${MODEL}/diagrams?token=${TOKEN}`)).json();
}

const SIGNS = ["+ ", "- ", "# ", "~ "];

/** Per object GUID, the server SVG's texts in its node group, each visibility sign joined to its row. */
function svgTexts(svg: string): Map<string, string[]> {
  const out = new Map<string, string[]>();
  const plain = (t: string) =>
    t
      .replaceAll("&lt;", "<")
      .replaceAll("&gt;", ">")
      .replaceAll("&quot;", '"')
      .replaceAll("&amp;", "&");
  for (const m of svg.matchAll(
    /<g class="node-[^"]*"[^>]*data-ea-guid="([^"]+)"[^>]*>(.*?)<\/g>/gs,
  )) {
    const texts: string[] = [];
    for (const t of m[2].matchAll(/<text[^>]*>([^<]*)<\/text>/g)) {
      const text = plain(t[1]);
      const last = texts.length - 1;
      if (last >= 0 && SIGNS.includes(texts[last])) texts[last] += text;
      else texts.push(text);
    }
    out.set(m[1], texts);
  }
  return out;
}

test("the canvas draws exactly the expected diagrams", async ({ request }) => {
  const editable = (await entries(request)).filter((d) => d.editable).map((d) => d.name);
  expect(editable.sort()).toEqual([...CANVAS].sort());
});

for (const name of CANVAS) {
  test(`matches server svg: ${name}`, async ({ page, request }) => {
    const entry = (await entries(request)).find((d) => d.name === name);
    expect(entry?.editable).toBe(true);
    const guid = (entry as Entry).guid;
    const svg = await (
      await request.get(
        `/api/models/${MODEL}/diagrams/${encodeURIComponent(guid)}/svg?token=${TOKEN}`,
      )
    ).text();
    const expected = new Map<string, string>();
    for (const m of svg.matchAll(/data-ea-guid="([^"]+)"[^>]*?data-ea-rect="([^"]+)"/g)) {
      expected.set(m[1], m[2]);
    }
    expect(expected.size).toBeGreaterThan(0);
    const texts = svgTexts(svg);

    await page.goto(`/?token=${TOKEN}`);
    await page
      .locator(".dlist .dl-row", {
        has: page.locator(".label", { hasText: new RegExp(`^${name}$`) }),
      })
      .click();
    const nodes = page.locator(".react-flow__node [data-guid][data-rect]");
    await expect(nodes.first()).toBeVisible();
    const drawn = await nodes.evaluateAll((els) =>
      els.map((e) => ({
        guid: e.getAttribute("data-guid"),
        rect: e.getAttribute("data-rect"),
        // compartment texts as drawn: headings, attribute rows (sign + space + rest), note lines
        rows: [...e.querySelectorAll(".dg-ctitle, .dg-row, .dg-nrow")].map((r) => {
          const sign = r.querySelector(".dg-vis")?.textContent;
          const text = r.textContent ?? "";
          return sign ? `${sign} ${text.slice(sign.length)}` : text;
        }),
        note: e.classList.contains("dg-note"),
      })),
    );
    let compared = 0;
    let rows = 0;
    for (const { guid, rect, rows: shown, note } of drawn) {
      if (!guid) continue;
      expect(expected.get(guid), `rect of ${guid}`).toBe(rect);
      if (!note) {
        const all = texts.get(guid) ?? [];
        expect(all.slice(all.length - shown.length), `rows of ${guid}`).toEqual(shown);
        rows += shown.length;
      }
      compared++;
    }
    expect(compared).toBeGreaterThan(0);
    // p2 holds no attributes (a class and two parts, drawn as generic boxes)
    if (name !== "identifier" && name !== "p2") expect(rows).toBeGreaterThan(0);
  });
}

test("properties", async ({ page }) => {
  await open(page);
  await expand(page, "L7");
  await openDiagram(page, "L7");
  // DataMessage is on the L7 diagram; the canvas shows it as "message::DataMessage".
  await page.locator(".react-flow__node .dg-name", { hasText: /^message::DataMessage$/ }).click();
  const rows = page.locator(".props table.grid tbody tr.arow");
  await expect(rows).toHaveCount(8);
  await expect(rows.and(page.locator("[data-name='body']")).locator("td.lk.on")).toHaveText("●");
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

for (const name of ["p6"]) {
  test(`${name} is read-only: server svg, no canvas`, async ({ page }) => {
    await open(page);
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

test("the theme switch cycles auto, light, dark and is remembered", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await open(page);
  const html = page.locator("html");
  const sw = page.getByRole("button", { name: /^Theme:/ });
  await expect(sw).toHaveText("◐ Auto");
  await expect(html).toHaveAttribute("data-theme", "dark");
  await sw.click();
  await expect(sw).toHaveText("☀ Light");
  await expect(html).toHaveAttribute("data-theme", "light");
  const light = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await sw.click();
  await expect(sw).toHaveText("☾ Dark");
  await expect(html).toHaveAttribute("data-theme", "dark");
  expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).not.toBe(
    light,
  );
  await page.emulateMedia({ colorScheme: "light" });
  await page.reload();
  await expect(sw).toHaveText("☾ Dark");
  await expect(html).toHaveAttribute("data-theme", "dark");
  await sw.click();
  await expect(sw).toHaveText("◐ Auto");
  await expect(html).toHaveAttribute("data-theme", "light");
});

test("an element's connectors name the class at each end", async ({ page }) => {
  await open(page);
  await expand(page, "core");
  await expand(page, "data");
  const label = (name: string) =>
    page
      .getByRole("treeitem")
      .locator(".label", { hasText: new RegExp(`^${name}$`) })
      .first();
  await label("IdentifierOrName").click();
  const table = page.locator(".props h2:text-is('Connectors') + table");
  await expect(table.getByRole("row").filter({ hasText: /Name\s*name/ })).toBeVisible();
  await table.getByRole("button", { name: "DataMessage" }).click();
  await expect(page.locator(".props .ptitle input[aria-label='Name']")).toHaveValue("DataMessage");
});

test("a package link expands the tree to it; a Diagrams link opens the diagram", async ({
  page,
}) => {
  await open(page);
  await expand(page, "core");
  await expand(page, "data");
  await page
    .getByRole("treeitem")
    .locator(".label", { hasText: /^IdentifierOrName$/ })
    .first()
    .click();
  // collapse the tree above it, then follow the Package link
  await row(page, "core").locator(".twisty").click();
  await expect(row(page, "data")).toBeHidden();
  await page.locator(".props").getByRole("button", { name: "Model::core::data" }).click();
  await expect(row(page, "data")).toBeVisible();
  await expect(row(page, "data")).toHaveAttribute("aria-selected", "true");
  await expect(row(page, "core")).toHaveAttribute("aria-expanded", "true");
  // the element again, then its diagram from the Diagrams row
  await page
    .getByRole("treeitem")
    .locator(".label", { hasText: /^IdentifierOrName$/ })
    .first()
    .click();
  await page.locator(".props .shown-on").getByRole("button", { name: "identifier" }).click();
  await expect(page.locator(".react-flow__node")).toHaveCount(5);
});
