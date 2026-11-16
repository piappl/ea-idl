import { type ChildProcess, spawn } from "node:child_process";
import { copyFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { PORT, REVIEW_TOKEN, TOKEN } from "./constants";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");

/** A temp directory holding a copy of the test model (the original is never opened). */
export function modelCopy(): { dir: string; model: string } {
  const dir = mkdtempSync(join(tmpdir(), "eaedit-e2e-"));
  const model = join(dir, "nafv4.qea");
  copyFileSync(join(ROOT, "tests", "data", "nafv4.qea"), model);
  return { dir, model };
}

export function kill(server: ChildProcess | undefined) {
  if (server && server.exitCode === null) {
    try {
      process.kill(-(server.pid as number), "SIGKILL");
    } catch {
      server.kill("SIGKILL");
    }
  }
}

async function ready(server: ChildProcess, base: string): Promise<void> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (server.exitCode != null) throw new Error(`eaedit serve exited (${server.exitCode})`);
    try {
      const res = await fetch(`${base}/api/models?token=${TOKEN}`, {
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
async function answers(base: string): Promise<boolean> {
  try {
    await fetch(`${base}/`, { signal: AbortSignal.timeout(2000) });
    return true;
  } catch {
    return false;
  }
}

/** The eaidl config of the test model: the canvas toolbox offers its IDL kinds. */
const IDL_CONFIG = join(ROOT, "tests", "data", "config.yaml");

/**
 * `eaedit serve model` (with the test model's IDL config) on `port`, once it answers; `extra` arguments go along
 * (`["--review", changes]` for a review-only session of a change package).
 */
export async function serve(
  model: string,
  port: number,
  extra: string[] = [],
): Promise<ChildProcess> {
  const base = `http://127.0.0.1:${port}`;
  if (await answers(base)) {
    throw new Error(`port ${port} is busy: stop whatever serves it and run the tests again`);
  }
  const args = [
    "run",
    "eaedit",
    "serve",
    model,
    "--idl-config",
    IDL_CONFIG,
    "--port",
    String(port),
    ...extra,
  ];
  const server = spawn("uv", args, {
    cwd: ROOT,
    detached: true,
    stdio: "inherit",
    env: { ...process.env, EAEDIT_UI_TOKEN: TOKEN, EAEDIT_UI_REVIEW_TOKEN: REVIEW_TOKEN },
  });
  try {
    await ready(server, base);
  } catch (e) {
    kill(server);
    throw e;
  }
  return server;
}

/** Serve a copy of the test model on BASE_URL for the specs and tear it down afterwards. */
export default async function setup() {
  const { dir, model } = modelCopy();
  let server: ChildProcess | undefined;
  const stop = () => {
    kill(server);
    rmSync(dir, { recursive: true, force: true });
  };
  process.on("exit", stop);
  try {
    server = await serve(model, PORT);
  } catch (e) {
    stop();
    throw e;
  }
  return async () => stop();
}
