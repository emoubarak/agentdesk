"use strict";
const { test, after } = require("node:test");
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
const opened = [];
after(() => opened.forEach(w => w.close()));

function page({ data, hash = "", serverData, term, gh } = {}) {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message));
  vc.on("error", e => errors.push(String(e)));
  let server = JSON.parse(JSON.stringify(serverData || data || { rev: 1, ui: { hide: { owners: [], repos: ["demo-user/cache"] } }, notes: {} }));
  const ghData = JSON.parse(JSON.stringify(gh || GH));
  const dom = new JSDOM(HTML, {
    url: "http://127.0.0.1:8421/" + hash, runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      const RealDate = w.Date;
      w.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [NOW.getTime()])) } static now() { return NOW.getTime() } };
      w.matchMedia = q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")) };
      w.confirm = () => true; w.prompt = () => null;
      w.EventSource = class { constructor(u) { this.url = u; if (u.includes("/clip")) w.__ce = this; else w.__es = this } close() {} };
      w.Notification = class { static permission = "granted"; static requestPermission = async () => "granted" };
      Object.defineProperty(w, "isSecureContext", { value: true });
      const A = class { constructor() {} fit() {} dispose() {} onContextLoss() {} };
      w.Terminal = class { constructor() { this.cols = 80; this.rows = 24; this.unicode = {} } loadAddon() {} open(el) { el.textContent = "xterm" } attachCustomKeyEventHandler() {} onData() {} onBinary() {} onResize() {} write() {} focus() {} dispose() {} };
      Object.assign(w, { FitAddon: { FitAddon: A }, WebLinksAddon: { WebLinksAddon: A }, ClipboardAddon: { ClipboardAddon: A }, Unicode11Addon: { Unicode11Addon: A }, WebglAddon: { WebglAddon: A } });
      w.WebSocket = class { constructor() {} send() {} close() {} };
      w.marked = { parse: t => "<p>" + t + "</p>" }; w.DOMPurify = { sanitize: x => x, addHook() {} };
      w.ResizeObserver = class { observe() {} }; w.scrollTo = () => {}; w.Document.prototype.hasFocus = () => true;
      w.fetch = async (u, o = {}) => {
        const url = new URL(u, "http://127.0.0.1:8421/"), m = (o.method || "GET").toUpperCase();
        calls.push({ m, path: url.pathname + url.search, body: o.body });
        const res = (status, body) => ({ ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body) });
        if (url.pathname === "/api/data" && m === "GET") return res(200, server);
        if (url.pathname === "/api/data" && m === "PUT") {
          const d = JSON.parse(o.body);
          if (d.rev !== server.rev) return res(409, { rev: server.rev });
          server = { ...d, rev: server.rev + 1 }; return res(200, { rev: server.rev });
        }
        if (url.pathname === "/api/gh") return res(200, ghData);
        if (url.pathname === "/api/gh/agent-prs") return res(200, { prs: [] });
        if (url.pathname === "/api/gh/closed-all") return res(200, { since: "2026-10-03", issues: [] });
        if (url.pathname === "/api/gh/closed") return res(200, []);
        if (url.pathname.startsWith("/api/gh/issues")) return res(200, { issues: [], truncated: false });
        if (url.pathname === "/api/term") return term ? res(200, { sessions: term, https: "" }) : res(403, { message: "terminals restricted" });
        if (url.pathname === "/api/term/hosts") return res(404, {});
        if (url.pathname === "/api/term/new") return res(200, { id: "t000000ff" });
        if (url.pathname === "/api/term/events" || url.pathname === "/api/term/clip") return res(200, {});
        if (url.pathname === "/api/term/lead") return res(200, { lead: true });
        if (url.pathname.startsWith("/api/term/")) return res(200, {});
        if (url.pathname === "/api/events") return res(200, { enabled: false, calendars: [], events: [] });
        if (url.pathname.startsWith("/api/files/")) return res(200, []);
        if (url.pathname === "/api/agents") return res(200, { instances: [], links: {} });
        return res(404, {});
      };
    },
  });
  opened.push(dom.window);
  const settle = async () => { for (let i = 0; i < 12; i++) { const t = Date.now(); await new Promise(r => setTimeout(r, i ? 150 : 60)); if (Date.now() - t < (i ? 190 : 85)) break } };
  return { dom, w: dom.window, d: dom.window.document, errors, calls, settle };
}

test("Sidebar: opening a terminal from a searched repo clears the search and restores the tree", async () => {
  const p = page({ hash: "#demo-user/tool", term: [] });
  await p.settle(); await p.settle();
  const rq = p.d.querySelector("#rq"), tree = () => p.d.querySelector("#tree");
  rq.value = "site"; rq.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  const row = tree().querySelector('[data-go="r:Acme-Agency/site"]');
  assert.ok(row, "the search filters the tree to the matching repository");
  assert.ok(!tree().querySelector('[data-go="r:demo-user/tool"]'));
  row.querySelector('[data-loc="terminal"]').click();
  await p.settle(); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/new").body), { repo: "Acme-Agency/site", kind: "shell" });
  assert.strictEqual(rq.value, "", "the search field is empty");
  assert.ok(tree().querySelector('[data-go="r:demo-user/tool"]'), "the unfiltered tree is back");
  assert.ok(tree().querySelector('[data-go="r:Acme-Agency/site"]'));
  assert.deepStrictEqual(p.errors, []);
});
