import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, onReadOnlyRefusal, send } from "./client";

const answer = (status: number, body: unknown) =>
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status }));

describe("a write refused as a reviewer's", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    onReadOnlyRefusal(() => {});
  });

  it("asks the page's role again (the browser opened the review link since)", async () => {
    const asked = vi.fn();
    onReadOnlyRefusal(asked);
    answer(403, { detail: "read-only review link" });
    await expect(send("POST", "/api/models/m/ops", {})).rejects.toBeInstanceOf(ApiError);
    expect(asked).toHaveBeenCalledTimes(1);
  });

  it("not for another refusal", async () => {
    const asked = vi.fn();
    onReadOnlyRefusal(asked);
    answer(403, { detail: "missing X-Eaedit header" });
    await expect(send("POST", "/api/models/m/ops", {})).rejects.toBeInstanceOf(ApiError);
    answer(400, { detail: "read-only review link" });
    await expect(send("POST", "/api/models/m/ops", {})).rejects.toBeInstanceOf(ApiError);
    expect(asked).not.toHaveBeenCalled();
  });
});
