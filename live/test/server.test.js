import { chmodSync, mkdtempSync, readFileSync, renameSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { request as httpRequest } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { createBoardServer, readApiKey } from "../src/server.mjs";

const SAMPLE_TEXT = readFileSync(new URL("./fixtures/board-sample.json", import.meta.url), "utf8");
const SAMPLE = JSON.parse(SAMPLE_TEXT);
const KEY = "unit-test-key-not-a-secret-0123456789abcdef";
const AUTH = { Authorization: `Bearer ${KEY}` };
const JSON_ACCEPT = { Accept: "application/json, text/event-stream", "Content-Type": "application/json", "MCP-Protocol-Version": "2025-06-18" };
const MARKER = SAMPLE.tasks[0].t;

let dir, boardFile, server, port;

beforeAll(async () => {
  dir = mkdtempSync(join(tmpdir(), "board-live-"));
  boardFile = join(dir, "board.json");
  server = createBoardServer({ apiKey: KEY, boardFile });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
});
afterAll(async () => {
  await new Promise((resolve) => server.close(resolve));
  rmSync(dir, { recursive: true });
});
beforeEach(() => {
  rmSync(boardFile, { force: true });
});

// Raw http: fetch would refuse to set Host, which is what tells the tunnel from this machine.
function raw(method, path, { headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const req = httpRequest({ host: "127.0.0.1", port, method, path, headers: { Host: `127.0.0.1:${port}`, Connection: "close", ...headers } }, (res) => {
      let text = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => (text += chunk));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, text }));
    });
    req.on("error", reject);
    req.end(body);
  });
}
const rpc = (method, params = {}, headers = AUTH) => raw("POST", "/mcp", { headers: { ...JSON_ACCEPT, ...headers }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }) });
const callBoard = (headers) => rpc("tools/call", { name: "get_board", arguments: {} }, headers);
const writeBoard = (text = SAMPLE_TEXT) => writeFileSync(boardFile, text);
const toolPayload = async (headers) => JSON.parse(JSON.parse((await callBoard(headers)).text).result.content[0].text);

describe("the listening socket", () => {
  it("is bound to loopback by the real entry point", () => {
    const source = readFileSync(new URL("../src/server.mjs", import.meta.url), "utf8");
    expect(source).toContain('const BIND_ADDRESS = "127.0.0.1"');
    expect(source).toMatch(/\.listen\(port, BIND_ADDRESS,/);
    expect(server.address().address).toBe("127.0.0.1");
  });
});

describe("POST /mcp through the official MCP client", () => {
  async function connect(headers) {
    const client = new Client({ name: "test", version: "1" });
    await client.connect(new StreamableHTTPClientTransport(new URL(`http://127.0.0.1:${port}/mcp`), { requestInit: { headers } }));
    return client;
  }

  it("connects with the key, lists one read-only tool, and returns the board", async () => {
    writeBoard();
    const client = await connect(AUTH);
    expect(client.getServerVersion().name).toBe("orch-board");
    const { tools } = await client.listTools();
    expect(tools.map((t) => t.name)).toEqual(["get_board"]);
    expect(tools[0].annotations).toMatchObject({ readOnlyHint: true, destructiveHint: false });
    const result = await client.callTool({ name: "get_board", arguments: {} });
    const payload = JSON.parse(result.content[0].text);
    expect(payload.board).toEqual(SAMPLE);
    await client.close();
  });

  it("refuses a client without the key", async () => {
    await expect(connect({ Authorization: "Bearer wrong" })).rejects.toThrow();
    await expect(connect({})).rejects.toThrow();
  });
});

describe("get_board", () => {
  it("carries the file's time, the board's revision and the server clock", async () => {
    writeBoard();
    const when = new Date("2026-11-06T01:02:03Z");
    utimesSync(boardFile, when, when);
    const before = Date.now();
    const payload = await toolPayload();
    expect(payload.updated_at).toBe(when.getTime());
    expect(payload.version).toBe(SAMPLE.rev ?? 0);
    expect(payload.bytes).toBe(statSync(boardFile).size);
    expect(payload.server_time).toBeGreaterThanOrEqual(before);
  });

  it("sees a newly swapped-in file on the next call", async () => {
    writeBoard();
    expect((await toolPayload()).board.rev ?? null).toBe(SAMPLE.rev ?? null);
    const next = `${boardFile}.tmp`;
    writeFileSync(next, JSON.stringify({ ...SAMPLE, rev: 4242 }));
    renameSync(next, boardFile);
    const payload = await toolPayload();
    expect(payload.version).toBe(4242);
    expect(payload.board.rev).toBe(4242);
  });

  it("answers null before the first write", async () => {
    const payload = await toolPayload();
    expect(payload.board).toBeNull();
    expect(payload.updated_at).toBeNull();
  });

  it("reports a broken file as a tool error, with none of its text", async () => {
    writeBoard('{"tasks": "cut off');
    const { result } = JSON.parse((await callBoard()).text);
    expect(result.isError).toBe(true);
    expect(result.content[0].text).not.toContain("cut off");
  });

  it("reports a board too large for a connector result instead of cutting it", async () => {
    writeBoard(JSON.stringify({ ...SAMPLE, pad: "x".repeat(150_000) }));
    const { result } = JSON.parse((await callBoard()).text);
    expect(result.isError).toBe(true);
    expect(result.content[0].text).toContain("characters");
  });

  it("refuses an unknown tool, and never changes the file", async () => {
    writeBoard();
    const before = statSync(boardFile).mtimeMs;
    const { result } = JSON.parse((await rpc("tools/call", { name: "set_board", arguments: {} })).text);
    expect(result.isError).toBe(true);
    await callBoard();
    expect(statSync(boardFile).mtimeMs).toBe(before);
    expect(readFileSync(boardFile, "utf8")).toBe(SAMPLE_TEXT);
  });
});

describe("the key", () => {
  beforeEach(() => writeBoard());

  it.each([
    ["no header", {}],
    ["a wrong key", { Authorization: "Bearer wrong" }],
    ["the key cut short", { Authorization: `Bearer ${KEY.slice(0, -1)}` }],
    ["the key with more after it", { Authorization: `Bearer ${KEY}x` }],
    ["another scheme", { Authorization: `Basic ${KEY}` }],
    ["no scheme", { Authorization: KEY }],
    ["lowercase scheme is still a wrong header", { Authorization: `bearer ${KEY}` }],
    ["an empty key", { Authorization: "Bearer " }],
  ])("answers 401 to %s and shows no data", async (_name, headers) => {
    const response = await raw("POST", "/mcp", { headers: { ...JSON_ACCEPT, ...headers }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "get_board", arguments: {} } }) });
    expect(response.status).toBe(401);
    expect(response.headers["www-authenticate"]).toBe("Bearer");
    expect(response.text).toBe('{"error":"unauthorized"}');
  });

  it("does not take the key in the URL", async () => {
    const response = await raw("POST", `/mcp?key=${KEY}`, { headers: JSON_ACCEPT, body: "{}" });
    expect(response.status).toBe(401);
    expect((await raw("POST", `/mcp/${KEY}`, { headers: { ...JSON_ACCEPT, ...AUTH }, body: "{}" })).status).toBe(404);
  });

  it("is checked before the method, and only POST is served with it", async () => {
    expect((await raw("GET", "/mcp")).status).toBe(401);
    for (const method of ["GET", "DELETE", "PUT"]) {
      const response = await raw(method, "/mcp", { headers: AUTH });
      expect(response.status).toBe(405);
      expect(response.headers.allow).toBe("POST");
    }
  });

  it("uses a constant-time compare whatever the length presented", async () => {
    const source = readFileSync(new URL("../src/server.mjs", import.meta.url), "utf8");
    expect(source).toContain("timingSafeEqual(sha256(presented), sha256(expected))");
    expect(source).not.toMatch(/match\[1\]\s*[!=]==/);
  });

  it("is never logged", async () => {
    const methods = ["log", "info", "warn", "error", "debug"].map((name) => vi.spyOn(console, name));
    await callBoard();
    await callBoard({ Authorization: "Bearer wrong" });
    await raw("GET", "/nothing", { headers: AUTH });
    for (const method of methods) {
      expect(method).not.toHaveBeenCalled();
      method.mockRestore();
    }
  });
});

describe("GET /", () => {
  const FROM_TUNNEL = { Host: "board-mcp.example.com", "Cf-Ray": "abc-NRT", "Cf-Connecting-Ip": "203.0.113.9" };
  beforeEach(() => writeBoard());

  it("serves the page with a per-response nonce to this machine", async () => {
    for (const host of [`127.0.0.1:${port}`, `localhost:${port}`]) {
      const response = await raw("GET", "/", { headers: { Host: host, Accept: "text/html" } });
      expect(response.status).toBe(200);
      expect(response.headers["content-type"]).toContain("text/html");
      const nonce = /nonce-([0-9a-f]+)/.exec(response.headers["content-security-policy"])[1];
      expect(response.text).toContain(`<script nonce="${nonce}">`);
      expect(response.text).not.toContain("__CSP_NONCE__");
    }
  });

  it("serves the data to the page by content type", async () => {
    const response = await raw("GET", "/", { headers: { Accept: "application/json" } });
    expect(response.status).toBe(200);
    expect(Number(response.headers["x-server-time"])).toBeGreaterThan(0);
    expect(JSON.parse(response.text).board).toEqual(SAMPLE);
    const again = await raw("GET", "/", { headers: { Accept: "application/json", "If-None-Match": response.headers.etag } });
    expect(again.status).toBe(304);
    expect(Number(again.headers["x-server-time"])).toBeGreaterThan(0);
  });

  it("answers 404 for the data before the first write", async () => {
    rmSync(boardFile);
    expect((await raw("GET", "/", { headers: { Accept: "application/json" } })).status).toBe(404);
  });

  it.each([
    ["the tunnel, which also connects from this machine", FROM_TUNNEL],
    ["the tunnel, even naming a local host", { Host: "127.0.0.1", "Cf-Ray": "abc-NRT" }],
    ["Cloudflare's headers on the local port", { "Cf-Connecting-Ip": "203.0.113.9" }],
    ["a public hostname without Cloudflare's headers", { Host: "board-mcp.example.com" }],
    ["DNS rebinding: a loopback address under another name", { Host: "attacker.example.com" }],
    ["the local name on another port", { Host: "127.0.0.1:1" }],
  ])("does not exist for %s, with or without the key", async (_name, headers) => {
    for (const accept of ["text/html", "application/json"]) {
      for (const auth of [{}, AUTH]) {
        const response = await raw("GET", "/", { headers: { ...headers, ...auth, Accept: accept } });
        expect(response.status).toBe(404);
        expect(response.text).toBe('{"error":"not_found"}');
      }
    }
  });

  it("still serves /mcp through the tunnel with the key, and only with it", async () => {
    const tunnel = { Host: "board-mcp.example.com", "Cf-Ray": "abc-NRT" };
    expect((await callBoard({ ...tunnel, ...AUTH })).status).toBe(200);
    expect((await callBoard(tunnel)).status).toBe(401);
  });
});

describe("there are no other routes", () => {
  beforeEach(() => writeBoard());

  it.each([
    ["GET", "/api/board"],
    ["PUT", "/api/board"],
    ["POST", "/"],
    ["PUT", "/"],
    ["DELETE", "/"],
    ["GET", "/mcp/"],
    ["GET", "/mcp-probe"],
    ["POST", "/mcp-probe"],
    ["GET", "/.well-known/oauth-protected-resource"],
    ["GET", "/.well-known/oauth-protected-resource/mcp"],
    ["GET", "/board.json"],
    ["GET", "/../board.json"],
    ["GET", "/favicon.ico"],
  ])("%s %s", async (method, path) => {
    const response = await raw(method, path, { headers: AUTH });
    expect(response.status).toBe(404);
    expect(response.text).toBe('{"error":"not_found"}');
  });
});

describe("readApiKey", () => {
  const file = () => join(dir, "key");
  afterEach(() => rmSync(file(), { force: true }));

  it("reads a private key file, without the newline", () => {
    writeFileSync(file(), `${KEY}\n`, { mode: 0o600 });
    expect(readApiKey(file())).toBe(KEY);
  });

  it("refuses a file others can read", () => {
    writeFileSync(file(), KEY, { mode: 0o600 });
    chmodSync(file(), 0o644);
    expect(() => readApiKey(file())).toThrow(/chmod 600/);
  });

  it("refuses a short key and a missing file, without showing the contents", () => {
    writeFileSync(file(), "short", { mode: 0o600 });
    expect(() => readApiKey(file())).toThrow(/at least 32/);
    expect(() => readApiKey(file())).not.toThrow(/short/);
    expect(() => readApiKey(join(dir, "missing"))).toThrow();
  });
});
