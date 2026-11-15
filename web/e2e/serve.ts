import { type ChildProcess, spawn } from "node:child_process";
import { copyFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { BASE_URL, PORT, TOKEN } from "./constants";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");

let server: ChildProcess | undefined;
let dir: string | undefined;

function stop() {
  if (server && server.exitCode === null) {
    try {
      process.kill(-(server.pid as number), "SIGKILL");
    } catch {
      server.kill("SIGKILL");
    }
  }
  if (dir) rmSync(dir, { recursive: true, force: true });
}

async function ready(): Promise<void> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (server?.exitCode != null) throw new Error(`eaedit serve exited (${server.exitCode})`);
    try {
      const res = await fetch(`${BASE_URL}/api/models?token=${TOKEN}`, {
        signal: AbortSignal.timeout(2000),
      });
      if (res.ok) return;
    } catch {
      // not listening yet
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error("eaedit serve did not come up within 60 s");
}

/** Whether something already answers on the port (a refused or silent connection is not an answer). */
async function answers(): Promise<boolean> {
  try {
    await fetch(`${BASE_URL}/`, { signal: AbortSignal.timeout(2000) });
    return true;
  } catch {
    return false;
  }
}

/** Serve a copy of the test model (the original is never opened) and tear it down afterwards. */
export default async function setup() {
  if (await answers()) {
    throw new Error(`port ${PORT} is busy: stop whatever serves it and run the tests again`);
  }
  dir = mkdtempSync(join(tmpdir(), "eaedit-e2e-"));
  const copy = join(dir, "nafv4.qea");
  copyFileSync(join(ROOT, "tests", "data", "nafv4.qea"), copy);
  server = spawn("uv", ["run", "eaedit", "serve", copy, "--port", String(PORT)], {
    cwd: ROOT,
    detached: true,
    stdio: "inherit",
    env: { ...process.env, EAEDIT_UI_TOKEN: TOKEN },
  });
  process.on("exit", stop);
  try {
    await ready();
  } catch (e) {
    stop();
    throw e;
  }
  return async () => stop();
}
