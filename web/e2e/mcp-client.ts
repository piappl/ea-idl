import { BASE_URL, TOKEN } from "./constants";

const HEADERS = {
  Authorization: `Bearer ${TOKEN}`,
  "Content-Type": "application/json",
  Accept: "application/json, text/event-stream",
};

/** The JSON-RPC message in a streamable-HTTP reply: a plain JSON body, or the `data:` line of an SSE one. */
type Reply = { result?: { content?: { text?: string }[] }; error?: unknown };

function parse(text: string, type: string): Reply {
  if (!type.includes("text/event-stream")) return JSON.parse(text);
  const data = text
    .split("\n")
    .filter((l) => l.startsWith("data:"))
    .map((l) => l.slice(5).trim())
    .pop();
  return JSON.parse(data ?? "{}");
}

/** A minimal MCP client over streamable HTTP at `/mcp` (bearer = the author token), named `client`. */
export async function mcpClient(client: string) {
  let id = 0;
  let session = "";
  const post = async (body: unknown, expectReply = true) => {
    const res = await fetch(`${BASE_URL}/mcp`, {
      method: "POST",
      headers: { ...HEADERS, ...(session ? { "mcp-session-id": session } : {}) },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`/mcp ${res.status}: ${await res.text()}`);
    session = res.headers.get("mcp-session-id") ?? session;
    const text = await res.text();
    return expectReply ? parse(text, res.headers.get("content-type") ?? "") : null;
  };
  const init = await post({
    jsonrpc: "2.0",
    id: ++id,
    method: "initialize",
    params: {
      protocolVersion: "2025-06-18",
      capabilities: {},
      clientInfo: { name: client, version: "1" },
    },
  });
  if (init?.error) throw new Error(JSON.stringify(init.error));
  await post({ jsonrpc: "2.0", method: "notifications/initialized" }, false);
  return {
    /** Call a tool; returns its text (an error reply included, as the agent would read it). */
    async call(name: string, args: Record<string, unknown> = {}): Promise<string> {
      const r = await post({
        jsonrpc: "2.0",
        id: ++id,
        method: "tools/call",
        params: { name, arguments: args },
      });
      if (r?.error) throw new Error(JSON.stringify(r.error));
      return (r?.result?.content ?? []).map((c: { text?: string }) => c.text ?? "").join("\n");
    },
  };
}
