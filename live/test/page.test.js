// Runs the real page script in jsdom with a scripted fetch and a hand-driven clock.
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { buildArtifact } from "../scripts/build_artifact.mjs";
import { afterEach, describe, expect, it } from "vitest";

const HTML = readFileSync(new URL("../src/page.html", import.meta.url), "utf8");
const SAMPLE = JSON.parse(readFileSync(new URL("./fixtures/board-sample.json", import.meta.url), "utf8"));
const T0 = Date.UTC(2026, 10, 6, 6, 0, 0);
const MINUTE = 60000;
const open = [];

function response(status, body, headers = {}) {
  return {
    status,
    ok: status >= 200 && status < 300,
    type: "basic",
    headers: { get: (name) => ({ "X-Server-Time": String(headers.serverTime ?? 0), ETag: headers.etag ?? null })[name] ?? null },
    json: async () => body,
  };
}

const ok = (updatedAt, version = 1, board = SAMPLE, serverTime) =>
  response(200, { version, updated_at: updatedAt, bytes: 1, board }, { etag: `"${version}-${updatedAt}"`, serverTime: serverTime ?? updatedAt });

async function loadPage(replies, { claude, html = HTML } = {}) {
  const state = { now: T0, requests: [], intervals: [], replies: [...replies], hidden: false };
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    url: "https://board.test/",
    beforeParse(window) {
      window.Date.now = () => state.now;
      Object.defineProperty(window.document, "hidden", { get: () => state.hidden });
      window.setInterval = (fn, ms) => state.intervals.push({ fn, ms });
      if (claude) window.claude = claude;
      window.fetch = async (url, init) => {
        state.requests.push({ url, init });
        const next = state.replies.length > 1 ? state.replies.shift() : state.replies[0];
        if (next instanceof Error) throw next;
        return next;
      };
    },
  });
  open.push(dom);
  await settle(dom);
  const fire = async (ms) => {
    for (const interval of state.intervals.filter((i) => i.ms === ms)) interval.fn();
    await settle(dom);
  };
  return { dom, state, doc: dom.window.document, fire, poll: () => fire(15000), tick: () => fire(5000) };
}

async function settle(dom) {
  for (let i = 0; i < 5; i++) await new Promise((resolve) => dom.window.setTimeout(resolve, 0));
}

afterEach(() => {
  while (open.length) open.pop().window.close();
});

describe("rendering", () => {
  it("draws every column and the attention list from the real data shape", async () => {
    const { doc } = await loadPage([ok(T0)]);
    const columns = [...doc.querySelectorAll(".col")].map((c) => c.dataset.col);
    expect(columns).toEqual(["todo", "prog", "rev", "done"]);
    expect(doc.querySelectorAll(".ask").length).toBe(SAMPLE.asks.length);
    expect(doc.querySelectorAll(".u").length).toBe(SAMPLE.usage.length);
    const rendered = doc.querySelectorAll("#board .card, #blist .card").length;
    expect(rendered).toBe(SAMPLE.tasks.length);
    expect(doc.getElementById("live").textContent).toContain("版本 1");
  });

  it("escapes card text", async () => {
    const hostile = structuredClone(SAMPLE);
    hostile.tasks[hostile.tasks.length - 1].t = '<img src=x onerror="window.pwned=1">';
    const { dom, doc } = await loadPage([ok(T0, 1, hostile)]);
    expect(dom.window.pwned).toBeUndefined();
    expect(doc.querySelector("#board img")).toBeNull();
  });

  it("does not link a non-http result", async () => {
    const hostile = structuredClone(SAMPLE);
    hostile.tasks[hostile.tasks.length - 1].l = "javascript:alert(1)";
    const { doc } = await loadPage([ok(T0, 1, hostile)]);
    expect(doc.querySelector('a[href^="javascript"]')).toBeNull();
  });
});

describe("data age", () => {
  it("says how many minutes ago, and is calm while fresh", async () => {
    const { state, doc, tick } = await loadPage([ok(T0)]);
    expect(doc.getElementById("ago").textContent).toBe("資料 不到 1 分鐘前");
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
    state.now = T0 + 3 * MINUTE;
    await tick();
    expect(doc.getElementById("ago").textContent).toBe("資料 3 分鐘前");
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
    expect(doc.title).toBe("Orch Kanban");
  });

  it("stays calm at exactly 5 minutes and flags past 5 without any new data", async () => {
    const { state, doc, tick } = await loadPage([ok(T0)]);
    state.now = T0 + 5 * MINUTE;
    await tick();
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
    state.now = T0 + 5 * MINUTE + 1;
    await tick();
    const banner = doc.getElementById("staleBanner");
    expect(banner.hidden).toBe(false);
    expect(banner.textContent).toContain("5 分鐘沒更新");
    expect(banner.getAttribute("role")).toBe("alert");
    expect(doc.getElementById("ago").classList.contains("stale")).toBe(true);
    expect(doc.getElementById("freshness").className).toContain("red");
    expect(doc.title.startsWith("⚠")).toBe(true);
  });

  it("clears the flag when fresh data arrives", async () => {
    const { state, doc, poll, tick } = await loadPage([ok(T0)]);
    state.now = T0 + 9 * MINUTE;
    await tick();
    expect(doc.getElementById("staleBanner").hidden).toBe(false);
    state.replies = [ok(state.now, 2)];
    await poll();
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
    expect(doc.title).toBe("Orch Kanban");
  });

  it("measures age on the server's clock, so a wrong phone clock cannot hide staleness", async () => {
    // The phone runs 20 minutes behind the server; the data is 8 minutes old by the server's clock.
    const serverNow = T0 + 20 * MINUTE;
    const { doc } = await loadPage([ok(serverNow - 8 * MINUTE, 1, SAMPLE, serverNow)]);
    expect(doc.getElementById("ago").textContent).toBe("資料 8 分鐘前");
    expect(doc.getElementById("staleBanner").hidden).toBe(false);
  });
});

describe("polling", () => {
  it("polls every 15 seconds and sends the ETag back", async () => {
    const { state, poll } = await loadPage([ok(T0)]);
    expect(state.intervals.some((i) => i.ms === 15000)).toBe(true);
    expect(state.requests).toHaveLength(1);
    expect(state.requests[0].url).toBe("/");
    expect(state.requests[0].init.headers.Accept).toBe("application/json");
    await poll();
    expect(state.requests).toHaveLength(2);
    expect(state.requests[1].init.headers["If-None-Match"]).toBe(`"1-${T0}"`);
  });

  it("does not poll while hidden, and catches up when shown", async () => {
    const { dom, state, poll } = await loadPage([ok(T0)]);
    state.hidden = true;
    await poll();
    expect(state.requests).toHaveLength(1);
    state.hidden = false;
    dom.window.document.dispatchEvent(new dom.window.Event("visibilitychange"));
    await settle(dom);
    expect(state.requests).toHaveLength(2);
  });

  it("keeps the screen on 304 and takes new versions", async () => {
    const { state, doc, poll } = await loadPage([ok(T0)]);
    state.replies = [response(304, null, { serverTime: T0 + 1000 })];
    await poll();
    expect(doc.getElementById("live").textContent).toContain("版本 1");
    state.replies = [ok(T0 + 2000, 2)];
    await poll();
    expect(doc.getElementById("live").textContent).toContain("版本 2");
  });

  it("never steps backwards when KV answers with an older copy", async () => {
    const { state, doc, poll } = await loadPage([ok(T0, 5)]);
    state.replies = [ok(T0 - MINUTE, 4)];
    await poll();
    expect(doc.getElementById("live").textContent).toContain("版本 5");
  });

  it("keeps the old screen and the running age through a network failure", async () => {
    const { state, doc, poll } = await loadPage([ok(T0)]);
    const cards = doc.querySelectorAll("#board .card").length;
    state.now = T0 + 6 * MINUTE;
    state.replies = [new TypeError("Failed to fetch")];
    await poll();
    expect(doc.querySelectorAll("#board .card").length).toBe(cards);
    expect(doc.getElementById("freshness").textContent).toContain("連不上");
    expect(doc.getElementById("staleBanner").hidden).toBe(false);
  });

  it("keeps the old screen on a server error", async () => {
    const { state, doc, poll } = await loadPage([ok(T0)]);
    state.replies = [response(503, {})];
    await poll();
    expect(doc.getElementById("freshness").textContent).toContain("503");
    expect(doc.querySelectorAll("#board .card").length).toBeGreaterThan(0);
  });

  it("refuses a malformed board without wiping the screen, and retries it next poll", async () => {
    const { state, doc, poll } = await loadPage([ok(T0)]);
    const cards = doc.querySelectorAll("#board .card").length;
    state.replies = [ok(T0 + 1000, 2, { tasks: "nope" })];
    await poll();
    expect(doc.querySelectorAll("#board .card").length).toBe(cards);
    expect(doc.getElementById("freshness").textContent).toContain("格式不符");
    expect(doc.getElementById("live").textContent).toContain("版本 1");
    expect(state.requests.at(-1).init.headers["If-None-Match"]).toBe(`"1-${T0}"`);
  });
});

describe("edge states", () => {
  it("explains the empty state before the first push", async () => {
    const { doc } = await loadPage([response(404, { error: "no_data" })]);
    expect(doc.getElementById("freshness").textContent).toContain("還沒收到第一份資料");
    expect(doc.getElementById("ago").textContent).toBe("尚無資料");
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
  });
});

describe("through the connector", () => {
  // Stands in for the claude.ai viewer: records what the page asked for and lets a test deliver watch events.
  function viewer({ mcpAvailable = true } = {}) {
    const fake = { watches: [], calls: [], stopped: 0 };
    fake.mcp = {
      watchTool(server, tool, input, handler, options) {
        fake.watches.push({ server, tool, input, handler, options });
        return () => { fake.stopped += 1; };
      },
      callTool: async (server, tool, input) => {
        fake.calls.push({ server, tool, input });
        return fake.callResult;
      },
    };
    fake.claude = { use: async (name) => (name === "mcp" && mcpAvailable ? fake.mcp : null) };
    fake.send = (event) => fake.watches[0].handler(event);
    return fake;
  }
  const payload = (updatedAt, version = 1, board = SAMPLE, serverTime) => ({ version, updated_at: updatedAt, server_time: serverTime ?? updatedAt, bytes: 1, board });
  const data = (p, extra = {}) => ({ type: "data", result: { content: [], payload: p, ...extra } });
  const failure = (code, message = "details") => ({ type: "error", error: { code, message } });
  const cards = (doc) => doc.querySelectorAll("#board .card").length;

  async function open(options) {
    const fake = viewer(options);
    const page = await loadPage([], { claude: fake.claude });
    return { fake, ...page };
  }

  it("watches get_board at the 30 second floor and does not use fetch", async () => {
    const { fake, state } = await open();
    expect(fake.watches).toHaveLength(1);
    expect(fake.watches[0]).toMatchObject({ server: "Orch Board", tool: "get_board", input: null });
    expect(fake.watches[0].options.refetchInterval).toBe(30000);
    expect(state.requests).toHaveLength(0);
    expect(state.intervals.some((i) => i.ms === 15000)).toBe(false);
  });

  it("renders a delivered board and its age", async () => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0 - 2 * MINUTE, 7, SAMPLE, T0)));
    expect(cards(doc)).toBeGreaterThan(0);
    expect(doc.getElementById("ago").textContent).toBe("資料 2 分鐘前");
    expect(doc.getElementById("live").textContent).toContain("版本 7");
  });

  it("flags stale data from the server's clock, however old the phone's is", async () => {
    const serverNow = T0 + 20 * MINUTE;
    const { fake, doc } = await open();
    fake.send(data(payload(serverNow - 8 * MINUTE, 1, SAMPLE, serverNow)));
    expect(doc.getElementById("ago").textContent).toBe("資料 8 分鐘前");
    expect(doc.getElementById("staleBanner").hidden).toBe(false);
  });

  it("places a cached replay at the time it was stored", async () => {
    const { fake, doc } = await open();
    // Stored 10 minutes ago, when the data was one minute old: it is 11 minutes old now.
    const storedAt = T0 - 10 * MINUTE;
    fake.send(data(payload(storedAt - MINUTE, 1, SAMPLE, storedAt), { cache: { storedAt, revalidating: true } }));
    expect(doc.getElementById("ago").textContent).toBe("資料 11 分鐘前");
    fake.send(data(payload(T0, 2, SAMPLE, T0)));
    expect(doc.getElementById("ago").textContent).toBe("資料 不到 1 分鐘前");
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
  });

  it("does not step backwards when an older copy is delivered", async () => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0, 5)));
    fake.send(data(payload(T0 - MINUTE, 4)));
    expect(doc.getElementById("live").textContent).toContain("版本 5");
  });

  it("explains the empty board before the first push", async () => {
    const { fake, doc } = await open();
    fake.send(data(payload(null, 0, null, T0)));
    expect(doc.getElementById("freshness").textContent).toContain("還沒收到第一份資料");
  });

  it("keeps the screen on a malformed payload", async () => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0)));
    const before = cards(doc);
    fake.send({ type: "data", result: { content: [{ type: "text", text: "not json" }], payload: "not json" } });
    expect(cards(doc)).toBe(before);
    expect(doc.getElementById("freshness").textContent).toContain("看不懂");
  });

  it.each([
    ["server_unavailable", "連不上"],
    ["upstream_error", "連不上"],
    ["rate_limited", "連不上"],
    ["some_future_code", "連不上"],
    ["tool_error", "details"],
    ["bad_request", "需要修頁面"],
  ])("keeps last good data on %s", async (code, text) => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0)));
    const before = cards(doc);
    fake.send(failure(code));
    expect(cards(doc)).toBe(before);
    expect(doc.getElementById("freshness").textContent).toContain(text);
    expect(doc.getElementById("live").textContent).toContain("版本 1");
  });

  it.each([
    ["needs_reauth", "重新連接"],
    ["server_not_connected", "加入"],
    ["server_not_found", "重新加入"],
    ["selection_required", "不只一個"],
    ["not_in_manifest", "使用許可"],
    ["consent_required", "使用許可"],
    ["blocked_by_policy", "組織政策"],
  ])("retracts the board on %s and says how to fix it", async (code, text) => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0)));
    expect(cards(doc)).toBeGreaterThan(0);
    fake.send(failure(code));
    expect(doc.querySelectorAll(".card, .ask, .u").length).toBe(0);
    expect(doc.getElementById("log").textContent).toBe("");
    expect([...doc.querySelectorAll(".wrap > section")].every((s) => s.hidden)).toBe(true);
    expect(doc.getElementById("updated").textContent).toBe("");
    expect(doc.getElementById("freshness").textContent).toContain(text);
    expect(doc.getElementById("staleBanner").hidden).toBe(true);
    fake.send(data(payload(T0 + MINUTE, 2)));
    expect(cards(doc)).toBeGreaterThan(0);
    expect(doc.getElementById("live").textContent).toContain("版本 2");
    expect([...doc.querySelectorAll(".wrap > section")].some((s) => s.hidden)).toBe(false);
  });

  it("offers one approved read on approval_required", async () => {
    const { fake, dom, doc } = await open();
    fake.send(failure("approval_required"));
    expect(fake.calls).toHaveLength(0); // a watch never asks; only a click may
    fake.callResult = { content: [], payload: payload(T0, 3) };
    doc.querySelector("#freshness button").click();
    await settle(dom);
    expect(fake.calls).toEqual([{ server: "Orch Board", tool: "get_board", input: undefined }]);
    expect(cards(doc)).toBeGreaterThan(0);
    expect(doc.getElementById("live").textContent).toContain("版本 3");
  });

  it("stops watching when the signed-in account changed", async () => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0)));
    fake.send(failure("user_changed"));
    expect(fake.stopped).toBe(1);
    expect(cards(doc)).toBe(0);
  });

  it.each(["not_granted", "capability_disabled", "capability_removed"])("shows the no-connector view on %s", async (code) => {
    const { fake, doc } = await open();
    fake.send(data(payload(T0)));
    fake.send(failure(code));
    expect(cards(doc)).toBe(0);
    expect(doc.getElementById("freshness").textContent).toContain("跑不了 connector");
  });

  it("explains itself when this view has no connector capability, as a phone app may", async () => {
    const { fake, doc, state } = await open({ mcpAvailable: false });
    expect(fake.watches).toHaveLength(0);
    expect(state.requests).toHaveLength(0);
    expect(doc.getElementById("freshness").textContent).toContain("跑不了 connector");
  });
});

describe("the Artifact build", () => {
  const built = buildArtifact(HTML);

  it("follows the page contract", () => {
    expect(built.startsWith("<title>Orch Kanban</title>")).toBe(true);
    expect(built).not.toMatch(/<!doctype|<html|<head>|<\/head>|<body|<\/body>|<\/html>|__CSP_NONCE__|<link /i);
    expect(built).toContain('name="claude:viewport-fit-sides"');
  });

  it("has every color as a token used outside the token blocks", () => {
    const css = /<style>([\s\S]*?)<\/style>/.exec(built)[1];
    const rules = css.replace(/^\s*:root[^{]*\{[\s\S]*?\}\s*\}?/gm, "").replace(/@media \(prefers-color-scheme: dark\) \{ :root[\s\S]*?\} \}/, "");
    expect(rules.match(/#[0-9a-f]{3,8}\b/gi) ?? []).toEqual([]);
  });

  it("is what artifact/board.html holds", () => {
    expect(readFileSync(new URL("../artifact/board.html", import.meta.url), "utf8")).toBe(built);
  });
});
