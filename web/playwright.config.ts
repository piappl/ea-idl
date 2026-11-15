import { existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";
import { BASE_URL } from "./e2e/constants";

/** PW_CHROMIUM_PATH, else the newest Chromium in the Playwright cache (no download needed). */
function chromium(): string | undefined {
  if (process.env.PW_CHROMIUM_PATH) return process.env.PW_CHROMIUM_PATH;
  const root = join(homedir(), ".cache", "ms-playwright");
  if (!existsSync(root)) return undefined;
  const revisions = readdirSync(root)
    .filter((d) => /^chromium-\d+$/.test(d))
    .sort((a, b) => Number(b.split("-")[1]) - Number(a.split("-")[1]));
  for (const rev of revisions) {
    for (const dir of ["chrome-linux64", "chrome-linux"]) {
      const exe = join(root, rev, dir, "chrome");
      if (existsSync(exe)) return exe;
    }
  }
  return undefined;
}

export default defineConfig({
  testDir: "e2e",
  testMatch: "*.spec.ts",
  globalSetup: "./e2e/serve.ts",
  workers: 1,
  timeout: 30_000,
  reporter: "list",
  use: {
    baseURL: BASE_URL,
    headless: true,
    launchOptions: { executablePath: chromium() },
  },
});
