import type { ChildProcess } from "node:child_process";
import { rmSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { TOKEN, WRITE } from "./constants";
import { kill, modelCopy, serve } from "./serve";

/** A server of its own (not the shared one): this spec restarts it. */
const PORT = 8800;
const BASE = `http://127.0.0.1:${PORT}`;
const API = `${BASE}/api/models/nafv4`;
const STORE = "Model::core::data::Store";

async function stop(server: ChildProcess | undefined) {
  if (!server || server.exitCode !== null) return;
  const exited = new Promise((r) => server.once("exit", r));
  kill(server);
  await exited;
}

test("after a restart the top bar offers the saved changes, and Resume brings them back", async ({
  page,
  request,
}) => {
  test.setTimeout(150_000);
  const { dir, model } = modelCopy();
  let server: ChildProcess | undefined;
  try {
    server = await serve(model, PORT);
    const open = await request.post(`${API}/session?token=${TOKEN}`, {
      headers: WRITE,
      data: { focus: [], policy: "connected" },
    });
    expect(open.ok()).toBe(true);
    for (const alias of ["one", "two"]) {
      const r = await request.post(`${API}/ops?token=${TOKEN}`, {
        headers: WRITE,
        data: { op: "update_element", args: { el: STORE, alias } },
      });
      expect(r.ok()).toBe(true);
    }
    await stop(server);
    server = await serve(model, PORT); // the same model and working file

    page.on("dialog", (d) => d.accept());
    await page.goto(`${BASE}/?token=${TOKEN}`);
    const resume = page.getByRole("button", { name: "Resume 2 saved changes" });
    await expect(resume).toBeVisible();
    await expect(page.getByRole("button", { name: "Discard them" })).toBeVisible();
    await resume.click();
    await expect(page.locator(".bar .pending")).toHaveText("● 2 pending");
    await expect(resume).toHaveCount(0);
  } finally {
    await stop(server);
    rmSync(dir, { recursive: true, force: true });
  }
});
