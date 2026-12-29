"use strict";
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const ROOT = path.join(__dirname, "..");
const CFG = { bypass: true, agent: "agy-auto", remote: { id: "laptop", label: "Laptop" }, hub: "https://hub.example", loop: true, feed: "feed", usage: true,
  aliases: { planner: "calendar", daily: "day", weekly: "week", monthly: "month", halfyear: "6months", topush: "to-push", shells: "terminals" } };
const HTML = fs.readFileSync(process.env.DASH_HTML || path.join(ROOT, "index.html"), "utf8").replace("/*CFG*/{}", JSON.stringify(CFG));
const GH = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "gh.json"), "utf8"));
const NOW = new Date("2026-10-17T10:00:00");

function page() {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message));
  vc.on("error", e => errors.push(String(e)));
  let server = { rev: 1, ui: { hide: { owners: [], repos: ["demo-user/cache"] } }, notes: {} };
  const ghData = JSON.parse(JSON.stringify(GH));
  const dom = new JSDOM(HTML, {
    url: "http://127.0.0.1:8421/", runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      const RealDate = w.Date;
      w.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [NOW.getTime()])) } static now() { return NOW.getTime() } };
      w.matchMedia = q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")) };
      w.confirm = () => true; w.prompt = () => null;
      w.EventSource = class { constructor(u) { this.url = u } close() {} };
      w.Notification = class { constructor() {} static permission = "granted"; static requestPermission = async () => "granted" };
      Object.defineProperty(w, "isSecureContext", { value: true });
      w.Terminal = class { constructor() { this.cols = 80; this.rows = 24; this.unicode = {} } loadAddon() {} open(el) { el.textContent = "xterm" } attachCustomKeyEventHandler() {} onData() {} onBinary() {} onResize() {} write() {} focus() {} dispose() {} };
      w.__ws = []; w.WebSocket = class { constructor(u) { w.__ws.push(u) } send() {} close() {} };
      w.marked = { parse: t => "<p>" + t + "</p>" }; w.DOMPurify = { sanitize: x => x, addHook() {} };
      w.ResizeObserver = class { observe() {} }; w.scrollTo = () => {}; w.Document.prototype.hasFocus = () => true;
      w.fetch = async (u, o = {}) => {
        const url = new URL(u, "http://127.0.0.1:8421/"), m = (o.method || "GET").toUpperCase();
        calls.push({ m, path: url.pathname + url.search, body: o.body });
        const res = (status, body) => ({ ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body) });
        if (url.pathname === "/api/data" && m === "GET") return res(200, server);
        if (url.pathname === "/api/data" && m === "PUT") return res(200, { rev: server.rev + 1 });
        if (url.pathname === "/api/gh") return res(200, ghData);
        if (url.pathname === "/api/term") return res(200, { sessions: [], https: "" });
        if (url.pathname === "/api/term/hosts") return res(404, {});
        if (url.pathname === "/api/gh/agent-prs") return res(200, { prs: [] });
        if (url.pathname === "/api/term/new") return res(200, { id: "t000000ff" });
        if (url.pathname === "/api/term/seen") return res(200, {});
        if (url.pathname.startsWith("/api/local/")) return res(200, { message: "/x opened on laptop" });
        if (url.pathname === "/api/gh/closed-all") return res(200, { since: "2026-10-03", issues: [] });
        if (url.pathname === "/api/events") return res(200, { enabled: true, calendars: [], events: [] });
        if (url.pathname.startsWith("/api/files/")) return res(200, []);
        if (url.pathname === "/api/agents") return res(200, { instances: [], links: {} });
        return res(404, {});
      };
    },
  });
  const settle = async () => { for (let i = 0; i < 12; i++) { const t = Date.now(); await new Promise(r => setTimeout(r, i ? 150 : 60)); if (Date.now() - t < (i ? 190 : 85)) break } };
  return { dom, w: dom.window, d: dom.window.document, errors, calls, settle };
}

test("Sidebar search: opening a terminal from a searched repo clears the search and restores the repo list", async () => {
  const p = page();
  try {
    await p.settle(); await p.settle();
    const search = p.d.querySelector("#rq");
    search.value = "site";
    search.dispatchEvent(new p.w.Event("input", { bubbles: true }));
    await p.settle();
    assert.deepStrictEqual([...p.d.querySelectorAll("#tree .nav.repo")].map(x => x.dataset.go), ["r:Acme-Agency/site"], "search filters the sidebar to the matching repo");
    const btn = p.d.querySelector('#tree [data-go="r:Acme-Agency/site"] [data-loc="terminal"]');
    assert.ok(btn, "terminal button on the searched repo");
    btn.click();
    await p.settle(); await p.settle();
    const created = p.calls.find(x => x.path === "/api/term/new");
    assert.ok(created, "terminal creation requested");
    assert.deepStrictEqual(JSON.parse(created.body), { repo: "Acme-Agency/site", kind: "shell" });
    assert.strictEqual(search.value, "", "search field is empty");
    assert.strictEqual(p.w.eval("rQ"), "");
    assert.ok(p.d.querySelector('#tree [data-go="r:demo-user/tool"]'), "normal unfiltered repo list is back");
    assert.ok(p.d.querySelector('#tree [data-go="r:Acme-Agency/site"]'));
    assert.deepStrictEqual(p.errors, []);
  } finally {
    p.dom.window.close();
  }
});
