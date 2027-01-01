"use strict";
const { test, after } = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const ROOT = path.join(__dirname, "..");
// the server injects the instance settings; here: a second machine, bypass kinds, an embedding hub and the agent loop all on
const CFG = { bypass: true, agent: "agy-auto", remote: { id: "laptop", label: "Laptop" }, hub: "https://hub.example", loop: true, feed: "feed", usage: true,
  aliases: { planner: "calendar", daily: "day", weekly: "week", monthly: "month", halfyear: "6months", topush: "to-push", shells: "terminals" } };
const HTML = fs.readFileSync(process.env.DASH_HTML || path.join(ROOT, "index.html"), "utf8").replace("/*CFG*/{}", JSON.stringify(CFG));
const GH = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "gh.json"), "utf8"));
const NOW = new Date("2026-10-17T10:00:00");
const opened = [];
after(() => opened.forEach(w => w.close()));

function page({ data, hash = "", serverData, agents, term, gh, phone, stt, hosts, sw, view } = {}) {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message));
  vc.on("error", e => errors.push(String(e)));
  let server = JSON.parse(JSON.stringify(serverData || data || { rev: 1, ui: { hide: { owners: [], repos: ["demo-user/cache"] } }, notes: {} }));
  let ghData = JSON.parse(JSON.stringify(gh || GH));
  const dom = new JSDOM(HTML, {
    url: "http://127.0.0.1:8421/" + hash, runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      if (view !== "chat") w.localStorage.tvdef = "term"; // most tests open the Chat themselves; view: "chat" is the real default
      w.TextEncoder = TextEncoder; w.TextDecoder = TextDecoder;
      const RealDate = w.Date;
      w.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [NOW.getTime()])) } static now() { return NOW.getTime() } };
      w.matchMedia = q => ({ matches: !!phone && /coarse|max-width/.test(q), media: q, addEventListener() {}, removeEventListener() {} });
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")) };
      w.confirm = () => true; w.prompt = () => null;
      w.__notifs = [];
      w.EventSource = class { constructor(u) { this.url = u; if (u.includes("/clip")) w.__ce = this; else w.__es = this } emit(l) { this.onmessage?.({ data: JSON.stringify(l) }) } close() {} };
      w.Notification = class { constructor(t, o) { w.__notifs.push({ t, ...o }) } static permission = "granted"; static requestPermission = async () => "granted" };
      Object.defineProperty(w, "isSecureContext", { value: true });
      w.__shown = [];
      if (sw) {
        const reg = { getNotifications: async f => w.__shown.filter(n => !f?.tag || n.tag === f.tag),
          showNotification: async (title, o) => { w.__shown = w.__shown.filter(n => n.tag !== o.tag); const n = { title, ...o, close() { w.__shown = w.__shown.filter(x => x !== n) } }; w.__shown.push(n) } };
        let sub = null;
        reg.pushManager = { getSubscription: async () => sub, subscribe: async o => sub = { options: o, toJSON: () => ({ endpoint: "https://fcm.googleapis.com/x" }), unsubscribe: async () => { sub = null } } };
        Object.defineProperty(w.navigator, "serviceWorker", { value: { ready: Promise.resolve(reg), register: async () => reg, getRegistration: async () => reg, addEventListener() {} } });
      }
      w.__clip = "";
      try { Object.defineProperty(w.navigator, "clipboard", { value: { writeText: async t => { w.__clip = t } }, configurable: true }); } catch {}
      const A = class { constructor(a, b) { if (b?.writeText) w.__clipWrite = b.writeText } fit() {} dispose() {} onContextLoss() {} };
      w.Terminal = class { constructor() { this.cols = 80; this.rows = 24; this.unicode = {}; this.options = { fontSize: 13 } } loadAddon() {} open(el) { el.textContent = "xterm" } attachCustomKeyEventHandler() {} onData(cb) { this.ondata = cb } onBinary() {} onResize() {} write() {} focus() {} dispose() {} paste(v) { this.pasted = (this.pasted || "") + v } };
      Object.assign(w, { FitAddon: { FitAddon: A }, WebLinksAddon: { WebLinksAddon: A }, ClipboardAddon: { ClipboardAddon: A }, Unicode11Addon: { Unicode11Addon: A }, WebglAddon: { WebglAddon: A } });
      w.__ws = []; w.WebSocket = class { constructor(u) { this.url = u; w.__ws.push(u) } send() {} close() {} };
      w.marked = { parse: t => "<p>" + t + "</p>" }; w.DOMPurify = { sanitize: x => x, addHook() {} };
      w.ResizeObserver = class { observe() {} }; w.scrollTo = () => {}; w.Document.prototype.hasFocus = () => true;
      w.fetch = async (u, o = {}) => {
        const url = new URL(u, "http://127.0.0.1:8421/"), m = (o.method || "GET").toUpperCase();
        calls.push({ m, path: url.pathname + url.search, body: o.body });
        const res = (status, body, raw) => ({ ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(body)), text: async () => raw !== undefined ? raw : JSON.stringify(body) });
        if (url.pathname === "/api/data" && m === "GET") return res(200, server);
        if (url.pathname === "/api/data" && m === "PUT") {
          const d = JSON.parse(o.body);
          if (d.rev !== server.rev) return res(409, { rev: server.rev });
          server = { ...d, rev: server.rev + 1 }; return res(200, { rev: server.rev });
        }
        if (url.pathname === "/api/gh") return res(200, ghData);
        if (url.pathname === "/api/gh/new-repo" && m === "POST") {
          const b = JSON.parse(o.body), full = b.owner + "/" + b.name;
          ghData = { ...ghData, owners: ghData.owners.map(ow => ow.login !== b.owner ? ow : { ...ow, repos: [
            { full, name: b.name, desc: b.desc, url: "https://github.com/" + full, private: b.private, archived: false, fork: false,
              pushed: "2026-10-17T10:00:00Z", issuesOn: true, write: true, open: 0, local: null, prs: [], issues: [] }, ...ow.repos] }) };
          return res(200, { full, name: b.name, url: "https://github.com/" + full, private: b.private });
        }
        if (url.pathname === "/api/term") return term ? res(200, { sessions: term, https: "", stt }) : res(403, { message: "terminals restricted" });
        if (url.pathname === "/api/term/hosts") return hosts ? res(200, hosts) : res(404, {});
        if (url.pathname === "/api/gh/agent-prs") return res(200, { prs: w.__aprs || [] });
        if (url.pathname === "/api/term/push") return res(200, m === "GET" ? { key: "AQID" } : { id: "phone1" });
        if (url.pathname === "/api/term/note") return w.__note ? res(200, w.__note) : res(404, {});
        if (url.pathname === "/api/term/launch") return w.__launchKo ? res(409, { message: "sleep is running in this terminal: stop it first" }) : res(200, {});
        if (url.pathname === "/api/term/new") {
          const b = JSON.parse(o.body), a = b.assign && (b.assign.harness === "auto" ? { harness: "agy", model: "gemini-medium", effort: "" } : b.assign);
          return res(200, { id: "t000000ff", ...(a ? { kind: "agy", issue: b.n, assign: a } : {}) });
        }
        if (url.pathname === "/api/term/upload") {
          const nm = decodeURIComponent((o.headers || {})["X-File-Name"] || "shot.png");
          const ext = (nm.split(".").pop() || "").toLowerCase();
          const kind = ({ pdf: "pdf", md: "markdown", txt: "text", png: "image", jpg: "image", mp4: "video" })[ext] || "file";
          return res(200, { path: "/home/dev/.local/share/agentdesk/term-images/20261228-145955-ab12-" + nm.replace(/\s+/g, "-"), name: nm, kind });
        }
        if (url.pathname === "/api/term/media") {
          if (url.searchParams.get("meta") === "1") {
            const sha = (w.__mediaSha || {})[url.searchParams.get("p") || ""];
            return sha ? res(200, { sha }) : res(404, {});
          }
          return res(404, {});
        }
        if (url.pathname === "/api/term/file") {
          const fp = url.searchParams.get("p") || "";
          if (fp.endsWith(".pdf")) return res(200, {}, "%PDF-1.4");
          if (fp.endsWith(".md")) return res(200, {}, "# Plan\n\nHello **world**");
          return res(200, {}, "print(1)\n");
        }
        if (url.pathname === "/api/term/list") {
          const dir = url.searchParams.get("p") || "";
          const fs0 = w.__folders || {};
          const f = fs0[dir] || fs0[dir.replace(/^~\//, "/home/dev/")];
          return f ? res(200, { path: dir, files: f, total: f.length }) : res(404, {});
        }
        if (url.pathname === "/api/term/seen") return res(200, {});
        if (url.pathname === "/api/term/rename") return res(200, { name: JSON.parse(o.body).name });
        if (url.pathname === "/api/term/order") return res(200, {});
        if (url.pathname === "/api/term/chat") return res(200, w.__chat || { session: "s1", items: [], next: 0 });
        if (url.pathname === "/api/term/answer") return res(200, w.__answer || { dlg: null });
        if (url.pathname === "/api/term/say" || url.pathname === "/api/term/interrupt") return res(200, {});
        if (url.pathname === "/api/term/cmds") return res(200, { model: "claude-opus-5-5", loading: false, efforts: ["low", "medium", "high", "xhigh", "max"],
          models: [{ id: "opus", name: "opus" }, { id: "claude-opus-5-5", name: "Opus 5.5" }, { id: "claude-sonnet-5-5", name: "Sonnet 5.5" }],
          mcp: [{ name: "fal-ai", status: "connected" }, { name: "claude.ai Canva", status: "needs-auth" }],
          cmds: [{ n: "clear", l: "clear", d: "New conversation", k: "Command", ui: "" }, { n: "mcp", l: "mcp", d: "MCP servers", k: "Command", ui: "tui" },
                 { n: "model", l: "model", d: "Switch model", k: "Command", ui: "tui" }, { n: "plugin", l: "plugin", d: "Plugins", k: "Command", ui: "tui" },
                 { n: "souvenir", l: "souvenir", d: "Search by meaning", k: "Skill", ui: "" },
                 { n: "mcp__fal-ai__generate-image", l: "fal-ai:generate-image", d: "", k: "MCP fal-ai", ui: "" }] });
        if (url.pathname.startsWith("/api/local/")) return res(200, { message: w.__localMsg || "/x opened on laptop" });
        if (url.pathname === "/api/term/clip") return res(200, {});
        if (url.pathname === "/api/term/here") return res(200, { known: true });
        if (url.pathname === "/api/term/lead") return res(200, { lead: w.__lead !== false });
        if (url.pathname === "/api/gh/closed-all") return res(200, { since: "2026-10-03", issues: [{ n: 5, title: "Closed", url: "", created: "2026-10-14T10:00:00Z", closed: "2026-10-15T10:00:00Z", reason: "completed", repo: "demo-user/tool", labels: [] }] });
        if (url.pathname === "/api/gh/closed") return res(200, []);
        if (url.pathname === "/api/events") return res(200, { enabled: true, calendars: [{ id: "perso", name: "Perso", color: "#0090ff", own: false }], sync: { ok: true },
          events: [{ title: "Meeting", start: "2026-10-17T09:00:00Z", end: "2026-10-17T10:00:00Z", allDay: false, cal: "Personal", color: "#0090ff", where: "", note: "Link https://example.com", href: "/a/b.ics", etag: "x", calId: "personal", rec: false, recId: null, repo: "demo-user/tool", shared: false, ro: false },
                   { title: "CA3", start: "2026-10-15", end: "2026-10-25", allDay: true, cal: "books", color: "#f76b15", where: "", note: "", href: "/a/c.ics", etag: "y", calId: "books", rec: false, recId: null, repo: "", shared: false, ro: true }] });
        if (url.pathname === "/api/file-preview") {
          const nm = url.searchParams.get("name") || "";
          if (nm.endsWith(".docx")) return res(200, { kind: "markdown", text: "# Doc\n\nText" });
          if (nm.endsWith(".xlsx")) return res(200, { kind: "sheets", sheets: [{ name: "Sheet1", rows: [["A", "B"], ["1", "2"]] }] });
          if (nm.endsWith(".zip")) return res(200, { kind: "archive", entries: [{ name: "a.txt", size: 12, dir: false }, { name: "dir/", size: 0, dir: true }] });
          return res(415, { message: "No preview" });
        }
        if (url.pathname.startsWith("/api/files/")) {
          const rest = url.pathname.slice("/api/files/".length).split("/");
          if (rest.length === 1) return res(200, (w.__files && rest[0] === "demo-user__tool") ? w.__files : []);
          const nm = decodeURIComponent(rest.slice(1).join("/"));
          if (nm.endsWith(".md")) return res(200, {}, "# Hello\n\n**world**");
          if (nm.endsWith(".pdf")) return res(200, {}, "%PDF-1.4");
          if (nm.endsWith(".html")) return res(200, {}, "<!doctype html><h1>Hello page</h1>");
          return res(200, {}, "col1,col2\n1,2\n");
        }
        if (url.pathname === "/api/agents") return res(200, agents || { instances: [], links: {} });
        if (url.pathname === "/api/claude-usage") return res(200, w.__usage || {
          antigravity: {
            plan: "Antigravity",
            limits: [{ kind: "weekly_all", group: "weekly", percent: 49, resets_at: "2026-10-24T10:00:00", active: true }],
            five_hour: { percent: 100, resets_at: "2026-10-17T11:17:00" },
          },
          claude: {
            plan: "Claude",
            limits: [{ kind: "weekly_all", group: "weekly", percent: 31, resets_at: "2026-10-21T10:00:00", active: true }],
            five_hour: { percent: 12, resets_at: "2026-10-17T13:30:00" },
          },
          opencode: {
            plan: "OpenCode",
            limits: [{ kind: "weekly_all", group: "weekly", percent: 66, resets_at: "2026-10-19T10:00:00", active: true }],
            five_hour: { percent: 0, resets_at: "2026-10-17T15:00:00" },
            monthly: { percent: 42, resets_at: "2026-11-16T10:00:00" },
            subscription: { name: "OpenCode Go", date: "2026-11-16T10:00:00", ends: false, estimate: true },
          },
          codex: {
            plan: "Codex",
            limits: [{ kind: "monthly", group: "monthly", percent: 5, resets_at: "2026-11-07T10:00:00", active: true }],
            five_hour: null,
            subscription: { name: "ChatGPT Go", date: "2026-12-02T10:00:00", ends: true, estimate: false },
          },
          grok: { error: "Grok CLI is not signed in on this PC: run `grok login`." },
        });
        if (url.pathname === "/api/assign") return res(200, w.__assign || { auto: { harness: "agy", model: "gemini-medium", effort: "", tier: 1, tiers: 3, signals: [] }, harnesses: {
          claude: { label: "Claude", models: ["opus", "sonnet"], efforts: ["low", "high", "max"] }, agy: { label: "Antigravity", models: ["gemini-medium"], efforts: ["low", "high"] },
          opencode: { label: "opencode", models: ["opencode-go/muse"], efforts: ["high", "max"] } } });
        if (url.pathname === "/api/agent-chain") return res(200, { writable: true, chain: "", agyModels: ["gemini-4-carbon-medium"], opencodeModels: { "opencode-go": ["muse", "glm"] } });
        if (url.pathname === "/api/agents/stop") return w.__stopKo ? res(502, { message: "Browsie unreachable" }) : res(200, { message: "schedule stopped" });
        return res(404, {});
      };
    },
  });
  opened.push(dom.window);
  const settle = async () => { for (let i = 0; i < 12; i++) { const t = Date.now(); await new Promise(r => setTimeout(r, i ? 150 : 60)); if (Date.now() - t < (i ? 190 : 85)) break } };
  return { dom, w: dom.window, d: dom.window.document, errors, calls, settle, server: () => server, setServer: s => { server = s } };
}

const until = async f => { for (let t = Date.now(); !f() && Date.now() - t < 8000;) await new Promise(r => setTimeout(r, 40)) };

test("All issues: Needs you, status on every card, filters, hidden issues counted", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const main = p.d.querySelector("#main").textContent;
  assert.deepStrictEqual(p.errors, []);
  assert.match(main, /Needs you 3/);
  assert.match(main, /Due within 7 days/);
  assert.match(main, /To review/);
  assert.match(main, /PRs with failing CI/);
  assert.match(main, /1 in hidden projects/);
  assert.match(main, /1 closed, \d+ created in 7 days/);
  const st = [...p.d.querySelectorAll("#res [data-grp=status]")].map(s => s.value);
  assert.deepStrictEqual(st.sort(), ["", "", "status:in-progress", "status:to-review"]);
  assert.ok(!/Backlog|Kanban/.test(p.d.body.textContent), "no jargon in the labels");
  assert.match(main, /Updated (just now|\d+ (min|h|days)|yesterday)/);
  assert.ok(!p.d.body.textContent.includes("AGENCY-ACME"));
  const nav = p.d.querySelector("#views [data-go='@all']");
  assert.strictEqual(nav.querySelector("small.has").textContent, "3");
  assert.strictEqual(nav.querySelector(".tot").textContent, "4");
});

test("All issues: list folded under Needs you, state kept, opened by a filter and by \"/\"", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const fold = () => p.d.querySelector("#allfold");
  assert.strictEqual(fold().open, false);
  assert.match(fold().querySelector("summary").textContent, /All open issues 4/);
  fold().querySelector("summary").click(); await p.settle(); await p.settle();
  assert.strictEqual(fold().open, true);
  await until(() => p.server().ui.allOpen === true);
  assert.strictEqual(p.server().ui.allOpen, true);
  fold().querySelector("summary").click(); await p.settle(); await p.settle();
  await until(() => p.server().ui.allOpen === false);
  assert.strictEqual(p.server().ui.allOpen, false);
  p.d.body.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "/", bubbles: true }));
  assert.strictEqual(fold().open, true);
  assert.strictEqual(p.d.activeElement.id, "q");
  p.d.activeElement.blur(); p.w.eval('db.ui.allOpen=false;filt.st.add("doing");render()');
  assert.strictEqual(fold().open, true);
});

test("Account page: its list stays unfolded", async () => {
  const p = page({ hash: "#org:Acme-Agency" });
  await p.settle(); await p.settle();
  assert.strictEqual(p.d.querySelector("#allfold"), null);
  assert.ok(p.d.querySelector("#res .iss"));
});

test("Embedded: the parent theme wins without overwriting the setting; standalone nothing changes", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const say = (theme, origin = "https://hub.example") => p.w.dispatchEvent(new p.w.MessageEvent("message", { origin, data: { hub: "theme", theme } }));
  const t = () => p.d.documentElement.dataset.theme;
  p.w.eval('db.ui.theme="dark";render()');
  say("light", "https://elsewhere.example"); assert.strictEqual(t(), "dark");
  say("light"); assert.strictEqual(t(), "light");
  p.w.eval("render()"); assert.strictEqual(t(), "light");
  say(null); assert.strictEqual(t(), undefined);
  assert.strictEqual(p.w.eval("db.ui.theme"), "dark");
  assert.ok(!p.d.documentElement.classList.contains("in-hub"));
});

test("Filters: in progress, to triage, flat sort by due date", async () => {
  const p = page();
  await p.settle(); await p.settle();
  p.d.querySelector("[data-fst=doing]").click(); await p.settle();
  assert.strictEqual(p.d.querySelectorAll("#res .iss").length, 1);
  p.d.querySelector("[data-clear]").click(); await p.settle();
  p.d.querySelector("[data-ftri]").click(); await p.settle();
  assert.deepStrictEqual([...p.d.querySelectorAll("#res .iss")].map(x => x.dataset.i).sort(), ["2", "3", "7"]);
  p.d.querySelector("[data-clear]").click(); await p.settle();
  const s = p.d.querySelector("#sortBy"); s.value = "due"; s.dispatchEvent(new p.w.Event("change", { bubbles: true })); await p.settle();
  assert.strictEqual(p.d.querySelector("#res .iss").dataset.i, "1", "the nearest due date first");
  assert.strictEqual(p.d.querySelectorAll("#res .grp").length, 0, "flat list");
});

test("Repository page, board view, issue dialog", async () => {
  const p = page({ hash: "#demo-user/tool" });
  await p.settle(); await p.settle();
  assert.match(p.d.querySelector("#main").textContent, /Pull requests/);
  p.d.querySelector("[data-view=kanban]").click(); await p.settle();
  const cols = [...p.d.querySelectorAll(".kcol h4")].map(h => h.textContent.trim().replace(/\s+\d+$/, ""));
  assert.deepStrictEqual(cols, ["To do", "In progress", "To review", "Done"]);
  p.d.querySelector('.kc[data-kn="1"] .t').click(); await p.settle();
  assert.ok(p.d.querySelector("#iDlg").open);
  assert.strictEqual(p.d.querySelector("#iSt").value, "status:in-progress");
  assert.strictEqual(p.d.querySelector("#iPrio").value, "prio:high");
  assert.strictEqual(p.d.querySelector("#iDue").value, "2026-10-18");
  assert.deepStrictEqual(p.errors, []);
});

test("New repository: in the chosen org, name cleaned, then the project opens", async () => {
  const p = page({ hash: "#Acme-Agency/site" });
  await p.settle(); await p.settle();
  p.d.querySelector("#repoBtn").click(); await p.settle();
  assert.ok(p.d.querySelector("#rDlg").open);
  assert.deepStrictEqual(p.w.eval('pkOpts("rOwner").map(o => o.v)'), ["demo-user", "Acme-Agency"]);
  assert.strictEqual(p.d.querySelector("#rOwner").value, "Acme-Agency", "the account of the viewed project is offered");
  const name = p.d.querySelector("#rName");
  name.value = "my project"; name.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  assert.strictEqual(name.value, "my-project", "a space becomes \"-\"");
  assert.match(p.d.querySelector("#rPrev").textContent, /https:\/\/github\.com\/Acme-Agency\/my-project, private/);
  p.d.querySelector("#rDesc").value = "Site client";
  p.d.querySelector("#rSave").click(); await p.settle(); await p.settle();
  const c = p.calls.find(x => x.path === "/api/gh/new-repo");
  assert.deepStrictEqual(JSON.parse(c.body), { owner: "Acme-Agency", name: "my-project", desc: "Site client", private: true, readme: true });
  assert.ok(!p.d.querySelector("#rDlg").open);
  assert.strictEqual(p.w.location.hash, "#Acme-Agency/my-project", "the new project opens");
  assert.match(p.d.querySelector("#main").textContent, /No open issues/);
  assert.ok(p.d.querySelector('[data-go="r:Acme-Agency/my-project"]'), "it is in the sidebar");
  const gh = JSON.parse(JSON.stringify(GH));
  gh.owners.find(o => o.login === "Acme-Agency").canCreate = false;
  const q = page({ gh });
  await q.settle(); await q.settle();
  q.d.querySelector("[data-newrepo]").click(); await q.settle();
  assert.deepStrictEqual(q.w.eval('pkOpts("rOwner").map(o => o.v)'), ["demo-user"]);
  assert.deepStrictEqual(p.errors.concat(q.errors), []);
});

test("Account page: the name shows its issues only, the chevron folds, the address can be shared", async () => {
  const p = page();
  await p.settle(); await p.settle();
  p.d.querySelector('[data-go="o:Acme-Agency"] .nm').click(); await p.settle();
  assert.strictEqual(p.w.location.hash, "#org:Acme-Agency");
  assert.match(p.d.querySelector("#main h2").textContent, /Acme-Agency/);
  const txt = p.d.querySelector("#main").textContent;
  assert.match(txt, /1 open issue/);
  assert.ok(!/demo-user\/tool|All issues/.test(txt), "no issue from the other accounts");
  assert.ok(p.d.querySelector('[data-go="o:Acme-Agency"].on'), "account highlighted in the sidebar");
  assert.ok(!p.d.querySelector("#main .ownh"), "no repeated account header");
  p.d.querySelector('[data-go="o:Acme-Agency"] .ch').click(); await p.settle();
  assert.strictEqual(p.w.location.hash, "#org:Acme-Agency");
  assert.ok(!p.d.querySelector('aside [data-go="r:Acme-Agency/site"]'), "repositories folded");
  // address opened directly
  const q = page({ hash: "#org:demo-user" });
  await q.settle(); await q.settle();
  assert.match(q.d.querySelector("#main h2").textContent, /demo-user/);
  assert.match(q.d.querySelector("#main").textContent, /3 open issues/);
  const r = page({ hash: "#org:unknown" });
  await r.settle(); await r.settle();
  assert.match(r.d.querySelector("#main").textContent, /Account not found/);
  assert.deepStrictEqual(p.errors.concat(q.errors, r.errors), []);
});

test("Calendar: day, week, month, 6 months, aliased addresses redirected", async () => {
  const T = [["day", "daily", "2026-10-17", /^Today, Saturday,? 17 October 2026$/], ["week", "weekly", "2026-10-12", /^12–18 October 2026$/],
             ["month", "monthly", "2026-10", /^October 2026$/], ["6months", "halfyear", "2026-10", /^October 2026 – March 2027$/]];
  for (const [en, alias, d, re] of T) {
    for (const h of [`#calendar/${en}/${d}`, `#planner/${alias}/${d}`]) {
      const p = page({ hash: h });
      await p.settle(); await p.settle();
      assert.deepStrictEqual(p.errors, [], h);
      assert.match(p.d.querySelector("h2").textContent, re, h);
      assert.strictEqual(p.w.location.hash, `#calendar/${en}/${d}`, "address rewritten: " + h);
    }
  }
  const p = page({ hash: "#calendar/day/2026-10-17" });
  await p.settle(); await p.settle();
  assert.ok(p.d.querySelector(".tge"), "event placed in the hour grid");
  assert.ok(p.d.querySelector(".dnote a[href='https://example.com']"), "clickable link in the notes");
});

test("Address aliases (old bookmarks, installed app): same screen, address rewritten", async () => {
  for (const [old, re] of [["#topush", /^#to-push$/], ["#shells", /^#terminals$/], ["#planner", /^#calendar\/(list$|(day|week|month|6months)\/)/], ["#planner/weekly", /^#calendar\/week\//]]) {
    const p = page({ hash: old, term: [] });
    await p.settle(); await p.settle();
    assert.deepStrictEqual(p.errors, [], old);
    assert.match(p.w.location.hash, re, old);
  }
  const p = page({ hash: "#topush" });
  await p.settle(); await p.settle();
  assert.match(p.d.querySelector("#main h2").textContent, /To push/);
});

test("Double click in the hour grid: new event at that time", async () => {
  const p = page({ hash: "#calendar/day/2026-10-17" });
  await p.settle(); await p.settle();
  const col = p.d.querySelector(".tgc"), h0 = +p.d.querySelector(".tg").dataset.h0;
  col.dispatchEvent(new p.w.MouseEvent("dblclick", { bubbles: true, clientY: 2 * 44 }));
  assert.ok(p.d.querySelector("#eDlg").open);
  assert.strictEqual(p.d.querySelector("#eT1").value, String(h0 + 2).padStart(2, "0") + ":00");
  assert.strictEqual(p.d.querySelector("#eD1").value, "2026-10-17");
});

test("Conflict between two machines: the other one's settings are not overwritten", async () => {
  const p = page({ data: { rev: 1, ui: { hide: { owners: [], repos: [] }, fold: { a: true } }, notes: {} } });
  await p.settle(); await p.settle();
  p.setServer({ rev: 2, ui: { hide: { owners: [], repos: ["x/alpha"] }, fold: { a: true, b: true } }, notes: { k: "note distante" } });
  const ui = p.w.eval("db.ui"); ui.hide.repos.push("x/beta"); ui.fold.a = false;
  await p.w.eval("flush()"); await p.settle(); await p.settle();
  const s = p.server().ui;
  assert.deepStrictEqual(s.hide.repos.sort(), ["x/alpha", "x/beta"]);
  assert.deepStrictEqual(s.fold, { a: false, b: true });
  assert.strictEqual(p.server().notes.k, "note distante");
});

test("Background refresh error shown with the last copy", async () => {
  const p = page();
  await p.settle(); await p.settle();
  p.w.eval(`gh.error={code:401,message:"GitHub 401 : Bad credentials"};render()`);
  assert.match(p.d.querySelector("#main").textContent, /GitHub rejected the dashboard token/);
});

test("Settings changed elsewhere are reread", async () => {
  const p = page();
  await p.settle(); await p.settle();
  p.setServer({ rev: 9, ui: { hide: { owners: [], repos: [] }, theme: "light" }, notes: {} });
  await p.w.eval("refreshData()"); await p.settle();
  assert.strictEqual(p.w.document.documentElement.dataset.theme, "light");
  assert.strictEqual(p.w.eval("db.rev"), 9);
});

test("Due date and Markdown", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const ev = s => p.w.eval(s);
  assert.strictEqual(ev(`dueOf({body:"x\\n\\n**Due:** 2026-11-02"})`), "2026-11-02");
  assert.strictEqual(ev(`withDue("text","2026-01-05")`), "text\n\n**Due:** 2026-01-05");
  assert.strictEqual(ev(`bodyNoDue("text\\n\\ndue: 2026-01-05")`), "text");
  const h = ev(`md("# Title\\n- [x] done\\n- **bold** \`code\`\\n\\n<script>alert(1)</script> https://a.example [link](javascript:x)")`);
  assert.ok(!h.includes("<script>"));
  assert.ok(h.includes('<a href="https://a.example"'));
  assert.ok(!h.includes('href="javascript'));
  assert.match(h, /<b>bold<\/b>/);
  const piege = ev(`md("[doc](https://x.y/https://a/onmouseover=location='javascript:alert%281%29'//)")`);
  const box = p.d.createElement("div"); box.innerHTML = piege;
  const attrs = [...box.querySelectorAll("*")].flatMap(e => [...e.attributes].map(x => x.name));
  assert.deepStrictEqual([...new Set(attrs)].sort(), ["href", "rel", "target"]);
});

// Issues are no longer assigned to browsie from here: those already linked keep their state, and their schedule can be stopped.
const BROWSIE = { key: "browsie", label: "Browsie", ok: true, error: "", paused: "", profiles: [{ name: "acme", notes: "" }, { name: "ephemere", notes: "" }], engines: [{ key: "sonnet", label: "Claude Sonnet 5.5" }] };
const BROWSIE_LINKS = {
  "demo-user/tool#2": { inst: "browsie", profile: "acme", kind: "task", id: 12, when: "now", next: null, ended: false, status: "a_valider", word: "to review", question: "Click Publish", takeover: "http://pc:8095/t/abc", url: "http://pc:8090/#taches/12" },
  "demo-user/tool#3": { inst: "browsie", profile: "acme", kind: "schedule", id: 4, when: "every Monday at 09:00", next: new Date("2026-10-19T09:00:00").getTime() / 1000, ended: false, status: "planifiee", word: "scheduled", question: "", takeover: "", url: "" } };

test("browsie: a linked issue keeps its state on the row, its details in the issue and its run in the calendar", async () => {
  const p = page({ hash: "#demo-user/tool", agents: { instances: [BROWSIE], links: BROWSIE_LINKS } });
  await p.settle(); await p.settle();
  const tag = p.d.querySelector('.iss[data-i="2"] .tag.jv');
  assert.match(tag.textContent, /to review · Take over/);
  assert.strictEqual(tag.getAttribute("href"), "http://pc:8095/t/abc");
  assert.match(p.d.querySelector('.iss[data-i="3"] .tag.jv').textContent, /scheduled · every Monday at 09:00/);
  p.d.querySelector('.iss[data-i="2"] .t').click(); await p.settle();
  assert.ok(!p.d.querySelector("#iAgentsBox").hidden);
  const st = p.d.querySelector("#iAgentsSt");
  assert.match(st.textContent, /Assigned to Browsie, profile acme/);
  assert.match(st.textContent, /Browsie asks: Click Publish/);
  assert.strictEqual(st.querySelector("a.pri").getAttribute("href"), "http://pc:8095/t/abc");
  assert.strictEqual(p.d.querySelector("#jStop"), null, "a single task has no schedule to stop");
  p.d.querySelector("#iDlg").close();
  p.w.scrollTo = () => {}; p.w.location.hash = "#calendar/week/2026-10-19"; await p.settle(); await p.settle();
  assert.match(p.d.querySelector("#main").textContent, /Browsie: Old issue #3/);
  assert.deepStrictEqual(p.errors, []);
});

test("browsie: the schedule of a linked issue is stopped from the issue, and stays when browsie refuses", async () => {
  const p = page({ hash: "#demo-user/tool", agents: { instances: [BROWSIE], links: BROWSIE_LINKS } });
  await p.settle(); await p.settle();
  p.d.querySelector('.iss[data-i="3"] .t').click(); await p.settle();
  assert.match(p.d.querySelector("#iAgentsSt").textContent, /Next run: Monday,? 19 October/);
  p.w.__stopKo = true;
  p.d.querySelector("#jStop").click(); await p.settle();
  assert.ok(!p.d.querySelector("#jStop").disabled, "can be tried again");
  assert.ok(p.d.querySelector('.iss[data-i="3"] .tag.jv'));
  p.w.__stopKo = false;
  p.d.querySelector("#jStop").click(); await p.settle();
  const sent = p.calls.filter(c => c.path === "/api/agents/stop");
  assert.deepStrictEqual(sent.map(c => [c.m, JSON.parse(c.body)]), [["POST", { repo: "demo-user/tool", n: 3 }], ["POST", { repo: "demo-user/tool", n: 3 }]]);
  assert.ok(p.d.querySelector("#iAgentsBox").hidden);
  p.d.querySelector("#iDlg").close(); await p.settle(); // the page behind is redrawn once the dialog is closed
  assert.strictEqual(p.d.querySelector('.iss[data-i="3"] .tag.jv'), null);
  assert.deepStrictEqual(p.errors, []);
});

test("browsie: nothing offers to assign an issue to it, even with a reachable instance", async () => {
  const p = page({ hash: "#demo-user/tool", agents: { instances: [BROWSIE], links: {} } });
  await p.settle(); await p.settle();
  assert.doesNotMatch(p.d.querySelector("#main").textContent, /Browsie/, "no default profile on the project page");
  p.d.querySelector('.iss[data-i="1"] .t').click(); await p.settle();
  const dlg = p.d.querySelector("#iDlg");
  assert.ok(dlg.open);
  assert.ok(dlg.querySelector("#iClaude"), "Assign to agent stays");
  assert.deepStrictEqual([...dlg.querySelectorAll("button")].map(b => b.textContent).filter(t => /browsie/i.test(t)), []);
  assert.ok(p.d.querySelector("#iAgentsBox").hidden);
  assert.deepStrictEqual(p.errors, []);
});

test("browsie: with an unreachable or paused instance, linked issues keep their last known state", async () => {
  const off = { ...BROWSIE, ok: false, error: "Browsie unreachable", profiles: [], engines: [] };
  const pause = { ...BROWSIE, key: "second-instance", label: "second-instance", ok: false, paused: "paused on purpose since 17/11/2026", profiles: [], engines: [] };
  const p = page({ hash: "#demo-user/tool", agents: { instances: [off, pause], links: BROWSIE_LINKS } });
  await p.settle(); await p.settle();
  assert.match(p.d.querySelector('.iss[data-i="2"] .tag.jv').textContent, /to review/);
  p.d.querySelector('.iss[data-i="3"] .t').click(); await p.settle();
  assert.match(p.d.querySelector("#iAgentsSt").textContent, /every Monday at 09:00/);
  assert.deepStrictEqual(p.errors, []);
});

// ---------- assign an issue to an agent: Auto, or a harness, model and effort ----------
const openIss = async (p, n) => { await p.settle(); await p.settle(); p.d.querySelector(`.iss[data-i="${n}"] .t`).click(); await p.settle() };
const pickVals = (p, id) => p.w.eval(`pkOpts("${id}").map(o => o.v)`);
const setPick = (p, id, v) => { const el = p.d.querySelector("#" + id); el.click(); [...p.d.querySelectorAll("#pickMenu .popt")][pickVals(p, id).indexOf(v)].click() };

test("Assign to agent: the main click sends Auto, the agent shows on the issue and its terminal", async () => {
  const p = page({ hash: "#demo-user/tool", term: [] });
  await openIss(p, 1);
  const main = p.d.querySelector("#iClaude"), box = main.parentElement;
  assert.ok(!main.hidden && !p.d.querySelector("#iPickB").hidden);
  assert.strictEqual(p.w.getComputedStyle(box).display, "inline-flex");
  assert.notStrictEqual(p.w.getComputedStyle(box).width, "1px", "not the 1px divider of the other bars");
  main.click(); await p.settle();
  const sent = JSON.parse(p.calls.find(c => c.path === "/api/term/new").body);
  assert.deepStrictEqual([sent.repo, sent.n, sent.assign], ["demo-user/tool", 1, { harness: "auto" }]);
  assert.match(p.w.eval("runTag({n:1},'demo-user/tool')"), /Antigravity, gemini-medium/);
  assert.strictEqual(p.w.eval("runTag({n:2},'demo-user/tool')"), "");
  assert.match(p.w.eval("termBar('demo-user/tool')"), /class="tspec"[^>]*>gemini-medium</);
  assert.deepStrictEqual(p.errors, []);
});

test("Assign to agent: the picker follows the harness and remembers the last choice of the repository", async () => {
  const p = page({ hash: "#demo-user/tool", term: [] });
  await openIss(p, 1);
  const open = async () => { p.d.querySelector("#iPickB").click(); await p.settle() };
  await open();
  assert.strictEqual(p.w.eval('PK.get("aHar").v'), "auto", "Auto is the first choice");
  assert.match(p.d.querySelector("#aHint").textContent, /Auto now: Antigravity, gemini-medium \(tier 1 of 3\)/);
  assert.ok(p.d.querySelector("#aModBox").hidden && p.d.querySelector("#aEffBox").hidden);
  setPick(p, "aHar", "opencode");
  assert.deepStrictEqual([...pickVals(p, "aMod")], ["", "opencode-go/muse"]);
  assert.match(p.d.querySelector("#aHint").textContent, /Choose a model to set the effort/);
  setPick(p, "aHar", "claude");
  assert.deepStrictEqual([...pickVals(p, "aMod")], ["", "opus", "sonnet"]);
  setPick(p, "aMod", "opus"); setPick(p, "aEff", "max");
  p.d.querySelector("#aGo").click(); await p.settle(); await new Promise(r => setTimeout(r, 400));
  assert.deepStrictEqual(JSON.parse(p.calls.find(c => c.path === "/api/term/new").body).assign, { harness: "claude", model: "opus", effort: "max" });
  assert.deepStrictEqual(p.server().ui.assign, { "demo-user/tool": { harness: "claude", model: "opus", effort: "max" } });
  p.w.eval('go("r:demo-user/tool")'); p.w.eval("openIssue('demo-user/tool',findIssue('demo-user/tool',2))"); await p.settle();
  await open();
  assert.deepStrictEqual(["aHar", "aMod", "aEff"].map(k => p.w.eval(`PK.get("${k}").v`)), ["claude", "opus", "max"]);
  assert.deepStrictEqual(p.errors, []);
});

test("Assign to agent: no button on an issue opened by someone else, nor an empty frame", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  gh.owners[0].repos.find(r => r.full === "demo-user/tool").issues.find(i => i.n === 1).author = "stranger";
  const p = page({ hash: "#demo-user/tool", gh });
  await openIss(p, 1);
  assert.ok(p.d.querySelector("#iClaude").hidden && p.d.querySelector("#iPickB").hidden);
  assert.match(HTML, /\.asplit:not\(:has\(button:not\(\[hidden\]\)\)\)\{display:none\}/);
  assert.deepStrictEqual(p.errors, []);
});

test("Coding chain: saving keeps every entry of the loop, the ones Auto cannot open too", async () => {
  const chain = "grok:grok-4.7:medium,codex:gpt-6-luna:high,local:local-model,opencode-go/muse#high,claude:claude-haiku-5-5:high,agy:gemini-4-carbon-medium";
  const p = page({ hash: "#loop", data: { rev: 1, ui: { hide: { owners: [], repos: [] }, loop: { fix_chain: chain, review_first_chain: "codex:gpt-6-luna:high,grok:grok-4.7:low", fix_hard_chain: "grok:grok-4.7:high" } }, notes: {} } });
  await p.settle(); await p.settle();
  p.w.eval('loopTab="models";renderLoop()'); await p.settle(); await p.settle();
  assert.strictEqual(p.d.querySelectorAll("#loopFixRows .chainrow").length, 6);
  p.d.querySelector("[data-loop-save]").click(); await new Promise(r => setTimeout(r, 400)); await p.settle();
  const l = p.server().ui.loop;
  assert.strictEqual(l.fix_chain, chain);
  assert.strictEqual(l.review_first_chain, "codex:gpt-6-luna:high,grok:grok-4.7:low");
  assert.strictEqual(l.fix_hard_chain, "grok:grok-4.7:high");
  p.w.eval('loopChains.fix=[];chainPaint()');
  assert.match(p.d.querySelector("#loopFixRows").textContent, /Auto uses the default agent/);
  p.w.eval('CFG.loop=false;chainPaint()');
  assert.strictEqual(p.d.querySelector("#loopFixRows").textContent, "No tier: Auto uses the default agent.");
  assert.deepStrictEqual(p.errors, []);
});

test("Project icons: own asset first, fallback icon, configurable per repo, shown in terminals", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) {
    if (r.full === "demo-user/tool") { r.local = "clean"; r.icon = { assets: ["public/favicon.svg", "public/icon-192.png"], asset: "public/favicon.svg", suggest: "folder", color: "#0090ff" }; }
    if (r.full === "Acme-Agency/site") { r.local = "clean"; r.icon = { assets: [], asset: null, suggest: "globe", color: "#12a594" }; }
  }
  const T = (id, created) => ({ id, repo: "demo-user/tool", kind: "claude", created, state: "", t: 0, msg: "", unseen: false, name: "" });
  const p = page({ gh, hash: "#terminals", term: [T("t00000001", 1), T("t00000002", 2)] });
  await p.settle(); await p.settle(); await p.settle();
  await until(() => p.d.querySelector('#tbar .tab .ric'));
  const tab = p.d.querySelector('#tbar .tab[data-tsel="t00000001"]');
  const img = tab.querySelector(".ric");
  assert.ok(img && img.tagName === "IMG", "own asset shown in the terminal tab");
  assert.strictEqual(img.getAttribute("src"), "/api/repo-icon?repo=demo-user%2Ftool&p=public%2Ffavicon.svg");
  assert.ok(p.d.querySelector('#tree [data-go="r:demo-user/tool"] img.ric'), "own asset in the sidebar");
  const site = p.d.querySelector('#tree [data-go="r:Acme-Agency/site"] .ric');
  assert.ok(site && site.classList.contains("lc") && site.querySelector("svg"), "no asset: matching drawn icon");
  p.d.querySelector("#setBtn").click(); await p.settle();
  const s = p.d.querySelector("#sDlg");
  assert.ok(s.querySelector("#ricList .ricrow"));
  const pick = s.querySelector('.pick[data-pick="ric|demo-user__tool"]');
  assert.ok(pick, "icon picker per project");
  pick.dispatchEvent(new p.w.MouseEvent("click", { bubbles: true, detail: 1 })); await p.settle();
  const route = [...p.d.querySelectorAll("#pickMenu .popt")].find(o => o.textContent === "Route");
  assert.ok(route, "drawn icons offered");
  assert.ok([...p.d.querySelectorAll("#pickMenu .popt")].some(o => o.textContent === "public/favicon.svg"), "project assets offered");
  route.click(); await p.settle();
  await until(() => p.server().ui.repoIcons && p.server().ui.repoIcons["demo-user/tool"] === "lucide:route");
  assert.ok(s.querySelector('.ricrow[data-ricrow="demo-user__tool"] .ricprev .ric.lc'), "preview follows the choice");
  const cb = s.querySelector("#setRicTerm");
  cb.checked = false; cb.dispatchEvent(new p.w.Event("change", { bubbles: true }));
  await p.settle();
  await until(() => p.server().ui.termIcons === false);
  s.querySelector("[data-close]").click(); await p.settle(); await p.settle();
  assert.strictEqual(p.d.querySelector("#tbar .tab .ric"), null, "hidden in terminals once turned off");
  assert.ok(p.d.querySelector('#tree [data-go="r:demo-user/tool"] .ric.lc svg'), "sidebar icon still there, now the chosen one");
  p.d.querySelector("#setBtn").click(); await p.settle();
  const cb2 = p.d.querySelector("#setRicSide");
  cb2.checked = false; cb2.dispatchEvent(new p.w.Event("change", { bubbles: true }));
  await p.settle();
  await until(() => p.server().ui.sideIcons === false);
  p.d.querySelector("#sDlg [data-close]").click(); await p.settle(); await p.settle();
  assert.strictEqual(p.d.querySelector('#tree [data-go="r:demo-user/tool"] .ric'), null, "hidden in the project list too");
  assert.deepStrictEqual(p.errors, []);
});

test("Terminals: tabs renamed and moved, stable numbers", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) if (r.full === "demo-user/tool") r.local = "clean";
  const T = (id, created, extra) => ({ id, repo: "demo-user/tool", kind: "claude", created, state: "", t: 0, msg: "", unseen: false, name: "", ...extra });
  const p = page({ gh, hash: "#demo-user/tool/terminal", term: [T("t00000001", 1), T("t00000002", 2), T("t00000003", 3, { kind: "shell" })] });
  await p.settle(); await p.settle(); await p.settle();
  const names = () => [...p.d.querySelectorAll("#tbar .tab span")].map(x => x.textContent);
  const tab = id => p.d.querySelector(`#tbar .tab[data-tsel="${id}"]`);
  assert.deepStrictEqual(names(), ["tool 1", "tool 2", "tool 3"]);
  assert.strictEqual(tab("t00000001").getAttribute("draggable"), "true");
  const click = el => el.dispatchEvent(new p.w.MouseEvent("click", { bubbles: true, detail: 1 }));
  click(tab("t00000002")); await p.settle(); click(tab("t00000002"));
  const inp = p.d.querySelector("#tbar .tab .tren");
  assert.ok(inp, "input field in the tab");
  assert.strictEqual(inp.value, "tool 2");
  p.w.__es.emit([T("t00000001", 1, { state: "busy" }), T("t00000002", 2), T("t00000003", 3, { kind: "shell" })]); await p.settle();
  assert.ok(p.d.querySelector("#tbar .tab .tren") === inp, "the bar is not redrawn while typing");
  inp.value = "<b>x</b>";
  inp.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Enter", bubbles: true })); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(c => c.path === "/api/term/rename").body), { id: "t00000002", name: "<b>x</b>" });
  assert.deepStrictEqual(names(), ["tool 1", "<b>x</b>", "tool 2"], "name as text; the others stay numbered among themselves");
  assert.ok(!p.d.querySelector("#tbar .tab b"));
  assert.match(tab("t00000001").querySelector(".ts").className, /busy/, "state received while typing is shown afterwards");
  tab("t00000003").focus(); tab("t00000003").dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "F2", bubbles: true }));
  const i2 = p.d.querySelector("#tbar .tab .tren");
  assert.strictEqual(i2.value, "tool 2"); i2.value = "zzz";
  i2.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true })); await p.settle();
  assert.strictEqual(p.calls.filter(c => c.path === "/api/term/rename").length, 1);
  assert.strictEqual(p.d.activeElement, tab("t00000003"), "Escape gives focus back to the tab");
  const dt = { types: ["application/x-dashboard-tab"], setData() {}, effectAllowed: "", dropEffect: "" };
  const drag = (type, el, x) => { const e = new p.w.Event(type, { bubbles: true, cancelable: true }); e.dataTransfer = dt; e.clientX = x; e.clientY = 5; el.dispatchEvent(e); return e };
  const src = tab("t00000001"), dst = tab("t00000003");
  dst.getBoundingClientRect = () => ({ left: 200, right: 300, top: 0, bottom: 20, width: 100, height: 20 });
  drag("dragstart", src, 0);
  assert.ok(drag("dragover", dst, 290).defaultPrevented, "drop allowed on tabs");
  assert.deepStrictEqual([...p.d.querySelectorAll("#tbar .tab")].map(x => x.dataset.tsel), ["t00000002", "t00000003", "t00000001"], "the place opens up live");
  drag("drop", dst, 290); drag("dragend", src, 290); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(c => c.path === "/api/term/order").body), { ids: ["t00000002", "t00000003", "t00000001"] });
  assert.deepStrictEqual(names(), ["<b>x</b>", "tool 2", "tool 1"]);
  p.w.__es.emit([T("t00000002", 2, { name: "<b>x</b>" }), T("t00000003", 3, { kind: "shell" }), T("t00000001", 1), T("t00000004", 4)]); await p.settle();
  assert.deepStrictEqual(names(), ["<b>x</b>", "tool 2", "tool 1", "tool 3"]);
  const n = p.calls.filter(c => c.path === "/api/term/order").length;
  drag("dragstart", tab("t00000003"), 0); drag("dragover", tab("t00000002"), 0); drag("dragend", tab("t00000003"), 0); await p.settle();
  assert.strictEqual(p.calls.filter(c => c.path === "/api/term/order").length, n);
  const before = [...p.d.querySelectorAll("#tbar .tab")].map(x => x.dataset.tsel);
  tab(before[1]).focus(); tab(before[1]).dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "ArrowLeft", ctrlKey: true, shiftKey: true, bubbles: true })); await p.settle();
  assert.deepStrictEqual([...p.d.querySelectorAll("#tbar .tab")].map(x => x.dataset.tsel), [before[1], before[0], ...before.slice(2)]);
  assert.strictEqual(p.d.activeElement?.dataset.tsel, before[1], "focus follows the moved tab");
  const k = () => p.d.activeElement.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "ArrowRight", ctrlKey: true, shiftKey: true, bubbles: true }));
  const n0 = p.calls.filter(c => c.path === "/api/term/order").length;
  k(); k(); await p.settle(); await p.settle();
  const sent = p.calls.filter(c => c.path === "/api/term/order").slice(n0).map(c => JSON.parse(c.body).ids);
  assert.strictEqual(sent.length, 2);
  assert.deepStrictEqual(sent[1], [...p.d.querySelectorAll("#tbar .tab")].map(x => x.dataset.tsel));
  assert.deepStrictEqual(sent[1], [before[0], before[2], before[1], ...before.slice(3)], "the tab moved two places forward");
  assert.deepStrictEqual(p.errors, []);
});

test("Terminals: project tab, status dots, notification when Claude finished", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) if (r.full === "demo-user/tool") r.local = "clean";
  const T = (id, kind, state, extra) => ({ id, repo: "demo-user/tool", kind, created: 1792280000, state, t: 1792280100, msg: "", unseen: false, ...extra });
  const p = page({ gh, term: [T("t00000001", "claude", "wait", { msg: "Claude veut lancer Bash" }), T("t00000002", "shell", "")] });
  await p.settle(); await p.settle();
  assert.deepStrictEqual(p.errors, []);
  const nav = p.d.querySelector('[data-go="@term"]');
  assert.ok(nav, "Terminals entry in the sidebar");
  assert.match(nav.getAttribute("aria-label"), /an agent is waiting in 1/);
  assert.ok(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.wait'), "orange dot on the project");
  assert.strictEqual(p.d.title, "(1) agentdesk");
  nav.click(); await p.settle(); await p.settle();
  assert.deepStrictEqual([...p.d.querySelectorAll("#tbar .tab span")].map(x => x.textContent), ["tool 1", "tool 2"]);
  assert.match(p.d.querySelector('#tbar [data-tsel="t00000001"]').title, /Claude is waiting for you: Claude veut lancer Bash/);
  assert.ok(p.d.querySelector("#tbar [data-tmenu]"), "new terminal also in the Terminals view");
  await until(() => p.w.__ws.length);
  assert.ok(p.w.__ws.length, "terminal attached from the Terminals view");
  p.d.querySelector('#tbar [data-tsel="t00000002"]').click(); await p.settle();
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t00000002"]'));
  p.w.location.hash = "#demo-user/tool/terminal/t00000001"; await p.settle();
  assert.strictEqual(p.w.location.hash, "#demo-user/tool/terminal");
  assert.ok(p.d.querySelector("#main").classList.contains("tm"));
  assert.deepStrictEqual([...p.d.querySelectorAll("#tbar .tab span")].map(x => x.textContent), ["tool 1", "tool 2"]);
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t00000001"]'), "the chosen terminal is open");
  await until(() => p.w.__ws.some(u => u.includes("t00000001")));
  assert.ok(p.w.__ws.some(u => /^ws:\/\/127\.0\.0\.1:8421\/api\/term\/ws\?id=t00000001&cols=80&rows=24&page=[a-z0-9]+$/.test(u)));
  p.w.__es.emit([T("t00000001", "claude", "wait"), T("t00000002", "shell", "")]);
  p.d.querySelector('[data-go="@all"]').click(); await p.settle();
  p.w.__es.emit([T("t00000001", "claude", "done", { t: 1792280200, unseen: true }), T("t00000002", "shell", "")]); await p.settle();
  await until(() => p.w.__notifs.length);
  assert.deepStrictEqual(p.w.__notifs.map(n => [n.t, n.tag]), [["Claude has finished (tool 1)", "t00000001"]]);
  assert.strictEqual(p.w.__notifs[0].data.url, "/#demo-user/tool/terminal/t00000001", "a click on the notification leads back to the project terminal");
  assert.ok(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.done'), "green dot until it has been looked at");
  // new terminal
  p.d.querySelector('[data-go="r:demo-user/tool"]').click(); await p.settle();
  p.d.querySelector('[data-rtab="term"]').click(); await p.settle();
  p.d.querySelector('#tbar [data-tmenu]').click(); await p.settle();
  assert.deepStrictEqual([...p.d.querySelectorAll("#tmenu [data-tkind]")].map(o => o.dataset.tkind), ["shell", "agy-auto", "agy", "claude", "claude-ask", "opencode-auto", "opencode", "pi"]);
  assert.strictEqual(p.d.querySelectorAll("#tmenu .byp").length, 3, "the three \"bypass\" entries are marked");
  assert.strictEqual(p.d.querySelector('#tbar [data-tmenu]').getAttribute("aria-expanded"), "true");
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true })); await p.settle();
  assert.ok(!p.d.querySelector("#tmenu"), "Escape closes the menu");
  p.d.querySelector('#tbar [data-tmenu]').click(); await p.settle();
  p.d.querySelector('#tmenu [data-tkind="shell"]').click(); await p.settle();
  assert.ok(!p.d.querySelector("#tmenu"), "the choice closes the menu");
  const c = p.calls.find(x => x.path === "/api/term/new");
  assert.deepStrictEqual(JSON.parse(c.body), { repo: "demo-user/tool", kind: "shell" });
  assert.ok(p.calls.some(x => x.path === "/api/term/seen"), "terminal looked at: noted on the server (no more notification)");
  assert.ok(p.d.querySelector('#tbar [data-tsel="t00000001"] .ts.done') && p.d.querySelector('[data-go="r:demo-user/tool"] .ts.done'), "looked at: the green dot stays on the tab until Claude resumes");
  assert.match(p.w.__es.url, /^\/api\/term\/events\?page=[a-z0-9]{8,}&notif=1$/, "the page introduces itself to the server");
  assert.match(p.w.__ce.url, /^\/api\/term\/clip\?page=[a-z0-9]{8,}$/, "shared clipboard stream opened");
  p.w.__clipWrite("c", "COPIED_FROM_TERMINAL"); await p.settle();
  const cc = p.calls.find(x => x.path === "/api/term/clip" && x.m === "POST");
  assert.ok(cc, "the copy goes to the server");
  assert.strictEqual(JSON.parse(cc.body).text, "COPIED_FROM_TERMINAL");
  assert.match(JSON.parse(cc.body).page, /^[a-z0-9]{8,}$/);
  p.w.__ce.emit({ text: "FROM_THE_OTHER_DEVICE" }); await p.settle();
  assert.strictEqual(p.w.__clip, "FROM_THE_OTHER_DEVICE", "the other device's copy is copied here");
  assert.ok(p.calls.some(x => x.path === "/api/term/here" && JSON.parse(x.body).act === true), "its clicks count as activity");
  p.w.__lead = false;
  p.w.__es.emit([T("t00000001", "claude", "wait", { t: 1792280300, msg: "Bash ?" }), T("t00000002", "shell", "")]); await p.settle();
  assert.strictEqual(p.w.__notifs.length, 1, "the user is on another device: no notification here");
  p.w.__lead = true;
  p.w.__es.emit([T("t00000001", "claude", "wait", { t: 1792280400, msg: "Bash ?" }), T("t00000002", "shell", "")]); await p.settle();
  assert.deepStrictEqual(p.w.__notifs.map(n => n.t), ["Claude has finished (tool 1)", "Claude is waiting for you (tool 1)"]);
  assert.deepStrictEqual(p.errors, []);
});

test("Terminals view without a project: the new terminal opens in ~/repos", async () => {
  const p = page({ hash: "#terminals", term: [] });
  await p.settle(); await p.settle();
  const b = p.d.querySelector('#tbar [data-tmenu]');
  assert.match(b.getAttribute("aria-label"), /in ~\/repos$/, "the button says where the terminal opens");
  b.click(); await p.settle(); p.d.querySelector('#tmenu [data-tkind="shell"]').click(); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/new").body), { repo: "~/repos", kind: "shell" });
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t000000ff"]'), "the new terminal is open");
  assert.strictEqual(p.d.querySelector("#tbar .tab span").textContent, "~/repos", "terminal of ~/repos: named after its folder");
  assert.ok(p.d.querySelector("#tbar > .ttabs .tab"), "the tabs are in the scrolling area");
  assert.ok(p.d.querySelector("#tbar > .tctl [data-tmenu]"), "the \"+ New\" button is outside the scrolling area");
  p.d.querySelector('[data-go="@all"]').click(); await p.settle();
  p.w.location.hash = "#shells/t000000ff"; await p.settle(); await p.settle();
  assert.ok(p.d.querySelector("#main.tmall > .termhost #tbar"), "back on the Terminals view: the terminal alone, no title or text above");
  assert.ok(!p.d.querySelector("#main h2, #main .sub"));
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t000000ff"]'), "the notification's terminal is chosen");
  assert.deepStrictEqual(p.errors, []);
});

test("Remote machine: new-terminal menu, machine choice, tagged terminal", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) if (r.full === "demo-user/tool") r.local = "clean";
  const hosts = { laptop: { ok: true, checking: false, programs: ["claude-ask", "claude", "agy", "agy-auto", "opencode", "opencode-auto"], reason: "" } };
  const p = page({ gh, term: [], hosts });
  await p.settle(); await p.settle();
  p.w.location.hash = "#terminals"; await p.settle(); await p.settle();
  p.d.querySelector("#tbar [data-tmenu]").click(); await p.settle();
  const surf = p.d.querySelector('#tmenu [data-thost="laptop"]');
  assert.ok(surf && !surf.disabled, "Laptop offered and reachable");
  assert.strictEqual(p.d.querySelector('#tmenu [data-thost=""]').getAttribute("aria-checked"), "true", "this machine by default");
  assert.ok(!p.d.querySelector("#tmenu .tfut"), "no Laptop mention on this machine");
  surf.click(); await p.settle();
  assert.strictEqual(p.d.querySelector('#tmenu [data-thost="laptop"]').getAttribute("aria-checked"), "true");
  const kinds = [...p.d.querySelectorAll("#tmenu [data-tkind]")].map(o => o.dataset.tkind);
  assert.ok(kinds.includes("shell") && kinds.includes("claude"), "programs available on the Laptop");
  assert.ok(!kinds.includes("pi"), "pi is not installed on the Laptop");
  assert.match(p.d.querySelector("#tmenu .tfut").textContent, /Laptop/);
  p.d.querySelector('#tmenu [data-tkind="shell"]').click(); await p.settle(); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.filter(x => x.path === "/api/term/new").pop().body), { repo: "~/repos", kind: "shell", host: "laptop" });
  const tab = p.d.querySelector("#tbar .tab.on");
  assert.strictEqual(tab.querySelector(".thost").textContent, "Laptop");
  assert.match(tab.title, /Runs on Laptop/);
  assert.match(p.d.querySelector("#tbar .tcur").textContent, /Laptop/);
  assert.deepStrictEqual(p.errors, []);
});

test("Remote machine unreachable: option greyed out with the reason", async () => {
  const hosts = { laptop: { ok: false, checking: false, programs: [], reason: "Laptop is unreachable" } };
  const p = page({ term: [], hosts });
  await p.settle(); await p.settle();
  p.w.location.hash = "#terminals"; await p.settle(); await p.settle();
  p.d.querySelector("#tbar [data-tmenu]").click(); await p.settle();
  const surf = p.d.querySelector('#tmenu [data-thost="laptop"]');
  assert.ok(surf.disabled, "Laptop greyed out when it does not answer");
  assert.match(surf.title, /Laptop is unreachable/);
  assert.deepStrictEqual(p.errors, []);
});

test("Phone: machine choice in the new-terminal sheet", async () => {
  const hosts = { laptop: { ok: true, checking: false, programs: ["claude-ask", "claude", "agy", "agy-auto", "opencode", "opencode-auto"], reason: "" } };
  const p = page({ term: [], phone: true, hosts }), w = p.w, calls = p.calls, wait = p.settle, $ = s => p.d.querySelector(s);
  await wait(); await wait();
  w.eval('go("@term")'); await wait();
  $("[data-tmenu]").dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
  assert.ok($("#tSheet").open);
  const surf = $('#tSheet .chips.mach [data-shhost="laptop"]');
  assert.ok(surf && !surf.disabled, "Laptop in the sheet");
  surf.click(); await wait();
  const chips = [...p.d.querySelectorAll("#tSheet .chips.prog [data-shk]")].map(x => x.dataset.shk);
  assert.ok(chips.includes("claude") && !chips.includes("pi"), "Laptop programs only");
  const b = $('#tSheet [data-shgo]:not([data-shgo="~/repos"])');
  b.click(); await wait();
  assert.deepStrictEqual(JSON.parse(calls.filter(x => x.path === "/api/term/new").pop().body), { repo: b.dataset.shgo, kind: "shell", host: "laptop" });
  assert.deepStrictEqual(p.errors, []);
});

test("Notification of a terminal outside any project leads to the Terminals view", async () => {
  const T = (state, extra) => ({ id: "t000000aa", repo: "~/repos", kind: "claude", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, ...extra });
  const p = page({ hash: "#demo-user/tool", term: [T("busy")] });
  await p.settle(); await p.settle();
  p.w.__es.emit([T("busy")]);
  p.w.__es.emit([T("done", { t: 1792280200, unseen: true })]); await p.settle();
  assert.strictEqual(p.w.__notifs.at(-1).data.url, "/#terminals/t000000aa");
  assert.strictEqual(p.w.__notifs.at(-1).t, "Claude has finished (~/repos)");
});

test("Turn over with a command still running: shown as finished at once, notified when the hold ends", async () => {
  const T = (state, extra) => ({ id: "t000000aa", repo: "demo-user/tool", kind: "claude", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, bg: 0, hold: false, ...extra });
  const p = page({ hash: "#agenda", term: [T("busy")], sw: true });
  await p.settle(); await p.settle();
  const emit = async (...a) => { p.w.__es.emit([T(...a)]); await p.settle(); await p.settle() };
  await emit("busy");
  const end = { t: 1792280200, unseen: true, bg: 1 };
  await emit("done", { ...end, hold: true });
  const dot = p.w.document.querySelector(".ts.bg");
  assert.ok(dot, "its own dot, not the working one");
  assert.match(dot.title, /has finished, a command is still running/);
  assert.strictEqual(p.w.document.querySelector(".ts.busy"), null);
  assert.strictEqual(p.w.__shown.length, 0, "no notification yet");
  await emit("done", end);
  assert.strictEqual(p.w.__shown.length, 1, "nothing resumed: notified");
  await emit("done", end);
  assert.strictEqual(p.w.__shown.length, 1);
  assert.deepStrictEqual(p.errors, []);
});

test("Notification: says the subject, the result and what is asked, then leaves once the terminal was looked at", async () => {
  const T = (state, extra) => ({ id: "t000000aa", repo: "demo-user/tool", kind: "claude", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, ...extra });
  const p = page({ hash: "#agenda", term: [T("busy")], sw: true });
  await p.settle(); await p.settle();
  const emit = async (...a) => { p.w.__es.emit([T(...a)]); await p.settle(); await p.settle() };
  const shown = () => p.w.__shown.map(n => [n.title, n.body]);
  await emit("busy");
  p.w.__note = { subject: "SEO audit", result: "The report is ready.", ask: "Send it?" };
  await emit("done", { t: 1792280200, unseen: true });
  assert.deepStrictEqual(shown(), [["Your call: SEO audit", "Send it?\nThe report is ready.\nClaude · tool"]]);
  assert.strictEqual(p.w.__shown[0].renotify, true, "a second end of the same terminal alerts again");
  await emit("done", { t: 1792280200, unseen: false });
  assert.deepStrictEqual(shown(), [], "looked at on another device: gone here too");
  p.w.__note = { subject: "SEO audit", result: "Sent.", ask: "" };
  await emit("done", { t: 1792280300, unseen: true });
  assert.deepStrictEqual(shown(), [["Done: SEO audit", "Sent.\nClaude · tool"]]);
  await emit("busy", { t: 1792280400 });
  assert.deepStrictEqual(shown(), [], "the agent works again: the old result is gone");
  await emit("wait", { t: 1792280500, msg: "Claude wants to run Bash" });
  assert.deepStrictEqual(shown(), [["Needs you: SEO audit", "Claude wants to run Bash\nClaude · tool"]]);
  assert.strictEqual(p.w.__shown[0].requireInteraction, true, "a question stays on screen");
  p.w.__es.emit([]); await p.settle();
  assert.deepStrictEqual(shown(), [], "terminal closed");
  assert.deepStrictEqual(p.errors, []);
});

test("Phone: subscribes to pushes, leaves the notification to the server once hidden, can be turned off", async () => {
  const T = (state, extra) => ({ id: "t000000aa", repo: "demo-user/tool", kind: "claude", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, ...extra });
  const p = page({ hash: "#agenda", term: [T("busy")], sw: true, phone: true });
  const posts = () => p.calls.filter(c => c.path === "/api/term/push" && c.m === "POST").map(c => JSON.parse(c.body));
  await p.settle(); await p.settle(); await p.settle();
  assert.deepStrictEqual(posts(), [{ sub: { endpoint: "https://fcm.googleapis.com/x" } }]);
  assert.ok(p.calls.some(c => c.path === "/api/term/here" && JSON.parse(c.body).push === "phone1"), "the page says which phone it is on");
  p.w.__es.emit([T("busy")]); await p.settle();
  Object.defineProperty(p.d, "hidden", { value: true, configurable: true });
  p.w.__es.emit([T("done", { t: 1792280200, unseen: true })]); await p.settle(); await p.settle();
  assert.deepStrictEqual(p.w.__shown, [], "hidden: the server pushes, not the page");
  Object.defineProperty(p.d, "hidden", { value: false, configurable: true });
  p.w.__es.emit([T("done", { t: 1792280300, unseen: true })]); await p.settle(); await p.settle();
  assert.strictEqual(p.w.__shown.length, 1, "on screen: the page notifies");
  p.w.eval("openSet()");
  assert.strictEqual(p.d.querySelector("#pushSt").textContent, "On for this phone");
  const c = p.d.querySelector("#setPush"); c.checked = false; c.dispatchEvent(new p.w.Event("change", { bubbles: true })); await p.settle(); await p.settle();
  assert.deepStrictEqual(posts().at(-1), { off: "phone1" });
  assert.strictEqual(p.d.querySelector("#pushSt").textContent, "Off");
  assert.deepStrictEqual(p.errors, []);
  const q = page({ hash: "#agenda", term: [T("busy")], sw: true });
  await q.settle(); await q.settle(); q.w.eval("openSet()");
  assert.ok(!q.d.querySelector("#setPush") && !q.calls.some(c => c.path === "/api/term/push"), "a computer never subscribes");
});

test("pi terminal dots: the extension writes the state, the page says Pi", async () => {
  const T = (state, extra) => ({ id: "t000000ab", repo: "demo-user/tool", kind: "pi", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, agent: "Pi", ...extra });
  const p = page({ hash: "#demo-user/tool/terminal", term: [T("busy")] });
  await p.settle(); await p.settle();
  assert.match(p.d.querySelector('#tbar [data-tsel="t000000ab"] .ts').title, /Pi is working/, "blue dot on the tab: pi is working");
  assert.match(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.busy').title, /Pi is working/, "project dot: Pi, not Claude");
  p.d.querySelector('[data-go="@all"]').click(); await p.settle();
  p.w.__es.emit([T("busy")]);
  p.w.__es.emit([T("done", { t: 1792280200, msg: "Pi has finished", unseen: true })]); await p.settle();
  assert.strictEqual(p.w.__notifs.at(-1).t, "Pi has finished (tool)", "the notification says Pi, not Claude");
  p.w.__es.emit([T("wait", { t: 1792280300, msg: "Pi asks: keep the file?", ask: true })]); await p.settle();
  assert.match(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.wait').title, /Pi is waiting for you/);
});

test("opencode terminal dots: the extension writes the state, the page says opencode", async () => {
  const T = (state, extra) => ({ id: "t000000ad", repo: "demo-user/tool", kind: "opencode", created: 1792280000, state, t: 1792280100, msg: "", unseen: false, agent: "opencode", ...extra });
  const p = page({ hash: "#demo-user/tool/terminal", term: [T("busy")] });
  await p.settle(); await p.settle();
  assert.match(p.d.querySelector('#tbar [data-tsel="t000000ad"] .ts').title, /opencode is working/, "blue dot on the tab: opencode is working");
  assert.match(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.busy').title, /opencode is working/, "project dot: opencode, not Claude");
  p.d.querySelector('[data-go="@all"]').click(); await p.settle();
  p.w.__es.emit([T("busy")]);
  p.w.__es.emit([T("done", { t: 1792280200, msg: "opencode has finished", unseen: true })]); await p.settle();
  assert.strictEqual(p.w.__notifs.at(-1).t, "opencode has finished (tool)", "the notification says opencode, not Claude");
  p.w.__es.emit([T("wait", { t: 1792280300, msg: "opencode is waiting for your answer (bash)", ask: true })]); await p.settle();
  assert.match(p.d.querySelector('[data-go="r:demo-user/tool"] .ts.wait').title, /opencode is waiting for you/);
});

test("Clone or open in VS Code: the server message becomes a toast", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) if (r.full === "demo-user/tool") r.local = "clean";
  const p = page({ hash: "#demo-user/tool", gh });
  await p.settle(); await p.settle();
  p.d.querySelector('[data-loc="code"]').click(); await p.settle();
  assert.strictEqual(p.d.querySelector("#toastT").textContent, "Opened on laptop", "the server answers \"… opened on laptop\"");
  const q = page({ hash: "#demo-user/cache" });
  await q.settle(); await q.settle();
  q.w.__localMsg = "already cloned";
  q.d.querySelector('[data-loc="clone"]').click(); await q.settle();
  assert.strictEqual(q.d.querySelector("#toastT").textContent, "Already cloned.");
  assert.deepStrictEqual(p.errors.concat(q.errors), []);
});

test("Terminal buttons of a list: the terminal opens in the page", async () => {
  const p = page({ hash: "#demo-user/tool", term: [] });
  await p.settle(); await p.settle();
  p.d.querySelector('[data-loc="terminal"]').click(); await p.settle(); await p.settle();
  assert.ok(!p.calls.some(x => x.path === "/api/local/terminal"));
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/new").body), { repo: "demo-user/tool", kind: "shell" });
  assert.strictEqual(p.w.location.hash, "#terminals", "Terminals view, not the project tab");
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t000000ff"]'), "the new terminal is open");
});

test("Phone: the terminal button of a project opens a shell", async () => {
  const gh = JSON.parse(JSON.stringify(GH));
  for (const o of gh.owners) for (const r of o.repos) if (r.full === "demo-user/tool") r.local = "clean";
  const p = page({ hash: "#demo-user/tool", gh, phone: true, term: [] });
  await p.settle(); await p.settle();
  p.d.querySelector('[data-loc="terminal"]').click(); await p.settle(); await p.settle();
  assert.ok(!p.d.querySelector("#tSheet").open, "no choice sheet");
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/new").body), { repo: "demo-user/tool", kind: "shell" });
  assert.equal(p.w.location.hash, "#terminals");
  assert.deepStrictEqual(p.errors, []);
});

test("Terminals: device without access has no tab; project not cloned offers to clone", async () => {
  const p = page({ hash: "#demo-user/tool" });
  await p.settle(); await p.settle();
  assert.ok(!p.d.querySelector('[data-rtab="term"]'));
  assert.ok(!p.d.querySelector('[data-go="@term"]'));
  const q = page({ hash: "#demo-user/cache/terminal", term: [] });
  await q.settle(); await q.settle();
  assert.match(q.d.querySelector(".termhost").textContent, /Not cloned on this PC/);
  assert.deepStrictEqual([p.errors, q.errors], [[], []]);
});

test("Sidebar: hide it, Ctrl+B brings it back, choice kept", async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const p = page();
  await p.settle(); await p.settle();
  const b = p.d.body;
  assert.ok(!b.classList.contains("side-off"), "sidebar shown at start");
  const btn = p.d.querySelector("#sideBtn");
  assert.strictEqual(btn.getAttribute("aria-expanded"), "true");
  btn.click(); await p.settle(); await wait(260);
  assert.ok(b.classList.contains("side-off"), "the top button hides the sidebar");
  assert.strictEqual(btn.getAttribute("aria-expanded"), "false");
  assert.strictEqual(p.d.activeElement.id, "sideShow", "the keyboard moves to the button that brings it back");
  assert.strictEqual(p.d.querySelector("#side").inert, true, "hidden links no longer take the keyboard");
  const put = p.calls.filter(x => x.path === "/api/data" && x.m === "PUT").pop();
  assert.strictEqual(JSON.parse(put.body).ui.side, "off", "the choice is written to data.json");
  p.d.body.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "b", ctrlKey: true, bubbles: true }));
  await p.settle();
  assert.ok(!b.classList.contains("side-off"), "Ctrl+B brings the sidebar back");
  assert.strictEqual(p.d.activeElement.id, "sideBtn");
  const q = page({ data: { rev: 1, ui: { side: "off", hide: { owners: [], repos: [] } }, notes: {} } });
  await q.settle(); await q.settle();
  assert.ok(q.d.body.classList.contains("side-off"));
  q.d.querySelector("#sideShow").click(); await q.settle(); await wait(260);
  assert.ok(!q.d.body.classList.contains("side-off"));
  assert.strictEqual(JSON.parse(q.calls.filter(x => x.path === "/api/data" && x.m === "PUT").pop().body).ui.side, "on");
  const r = page();
  await r.settle(); await r.settle();
  const t = r.d.createElement("input"); r.d.body.append(t); t.focus();
  t.dispatchEvent(new r.w.KeyboardEvent("keydown", { key: "b", ctrlKey: true, bubbles: true }));
  assert.ok(!r.d.body.classList.contains("side-off"));
  assert.deepStrictEqual(p.errors.concat(q.errors, r.errors), []);
});

test("Claude terminal: switch to the Chat view, conversation read, message sent", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "busy", t: 0, msg: "", unseen: false, chat: true },
                                              { id: "t00000002", repo: "~/repos", kind: "shell", created: 1792280001, state: "", t: 0, msg: "", unseen: false, chat: false }] });
  await p.settle(); await p.settle();
  assert.ok(p.d.querySelector('#tbar [data-tview="chat"]'), "the switch is on every terminal, a shell included");
  p.d.querySelector('#tbar [data-tsel="t00000001"]').click(); await p.settle();
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "user", text: "Hi <b>you</b>" }, { id: "2", role: "assistant", text: "I am looking." }, { id: "2b", role: "thinking", text: "I compare both.", fold: true },
    { id: "3", role: "tool", tool: "tu1", name: "Bash", summary: "ls", input: { command: "ls" } },
    { id: "4", role: "result", tool: "tu1", text: "file", error: false }, { id: "5", role: "system", text: "/model opus" },
    { id: "6", role: "user", text: "Second question" }, { id: "7", role: "assistant", text: "First part." },
    { id: "8", role: "tool", tool: "tu2", name: "Bash", summary: "pwd", input: { command: "pwd" } }, { id: "9", role: "assistant", text: "Final answer." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat");
  assert.ok(c && !c.hidden, "the Chat view is shown");
  assert.ok(p.calls.some(x => x.path === "/api/term/chat?id=t00000001"), "the conversation is read");
  assert.strictEqual(c.querySelector(".cm.u .bub").textContent, "Hi <b>you</b>", "its text is escaped, not interpreted");
  assert.strictEqual(c.querySelector(".cm.a p").textContent, "I am looking.");
  assert.match(c.querySelector(".act.thk").textContent, /Thinking.*I compare both\./, "reasoning folded with the actions");
  assert.deepStrictEqual([...c.querySelectorAll(".cm.a")].map(x => [x.textContent.trim(), x.classList.contains("note")]),
    [["I am looking.", true], ["First part.", true], ["Final answer.", false]], "only the answer keeps the card");
  assert.strictEqual(c.querySelector(".act:not(.thk) .acv").textContent, "Command", "action verb");
  assert.strictEqual(c.querySelector(".act:not(.thk) .acg").textContent, "ls");
  assert.ok(!c.querySelector(".act .tst").classList.contains("run"), "result received: the action is no longer running");
  assert.match(c.querySelector(".act:not(.thk) .tb").textContent, /file/);
  assert.match(c.querySelector(".acts > summary").textContent, /Command ls/, "a single action: itself in the summary");
  assert.ok(!c.querySelector(".typing").hidden, "Claude is working: the three dots show");
  assert.ok(c.querySelector(".csend").classList.contains("stop"), "empty input while it works: the button stops Claude");
  assert.ok(p.d.querySelector('#tbar [data-tview="chat"][aria-pressed="true"]'));
  assert.ok(p.d.querySelector(".termhost.chatmode"), "phone key bar hidden in Chat");
  const cb = [...c.querySelectorAll(".cmc")];
  assert.strictEqual(cb.length, 2, "one button per Claude turn");
  assert.ok(c.querySelector(".cm.a + .cmc"), "below the end of the turn");
  cb[0].click(); assert.strictEqual(p.w.__clip, "I am looking.", "premier tour");
  cb[1].click(); assert.strictEqual(p.w.__clip, "First part.\n\nFinal answer.", "last whole turn, without the previous one");
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/interrupt").body), { id: "t00000001" });
  c.querySelector("textarea").value = "Two lines\nof text"; c.querySelector("textarea").dispatchEvent(new p.w.Event("input"));
  assert.ok(!c.querySelector(".csend").classList.contains("stop"), "text typed: the button sends");
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/say").body), { id: "t00000001", text: "Two lines\nof text" });
  assert.strictEqual(c.querySelector("textarea").value, "", "input cleared");
  assert.ok(c.querySelector(".cm.u.pend"), "queued message");
  p.w.__es.emit([{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "wait", t: 1, msg: "Claude veut lancer Bash", unseen: false, chat: true, ask: true }]); await p.settle();
  assert.ok(c.querySelector("textarea").disabled, "input blocked during the question");
  assert.match(c.querySelector(".cst").textContent, /Claude veut lancer Bash/);
  assert.ok(!c.querySelector(".cst button"), "nothing sends to the terminal view");
  p.w.__es.emit([{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "busy", t: 2, msg: "", unseen: false, chat: true, ask: false }]); await p.settle();
  assert.ok(!c.querySelector("textarea").disabled, "question settled: the input comes back");
  p.d.querySelector('#tbar [data-tview="term"]').click(); await p.settle();
  assert.ok(c.hidden, "Chat view hidden");
  assert.ok(!p.d.querySelector(".termhost.chatmode"));
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: Claude's progress notes, its answer and its reasoning are told apart", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "busy", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  const tool = n => [{ id: "t" + n, role: "tool", tool: "tu" + n, name: "Bash", summary: "ls", input: { command: "ls" } }, { id: "r" + n, role: "result", tool: "tu" + n, text: "ok", error: false }];
  p.w.__chat = { session: "s1", next: 100, items: [{ id: "1", role: "user", text: "Fix it" }, { id: "2", role: "note", text: "Cause found, I fix it." }, ...tool(1),
    { id: "3", role: "assistant", text: "I run the tests.", note: true }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), kinds = () => [...c.querySelectorAll(".cm.a")].map(x => x.classList.contains("note"));
  assert.deepStrictEqual(kinds(), [true, true], "progress is a note at once, before the next action");
  assert.ok(!/Thinking/.test(c.querySelector(".msgs").textContent), "a note is never labelled Thinking");
  assert.ok(!c.querySelector(".cmc"), "no Copy button under a note while it works");
  p.w.__chat = { session: "s1", next: 200, items: [...tool(2), { id: "4", role: "assistant", text: "Fixed.", note: false }, ...tool(3)] };
  await new Promise(r => setTimeout(r, 1350)); await p.settle();
  assert.deepStrictEqual(kinds(), [true, true, false], "the answer stays an answer, even if an action follows");
  assert.strictEqual(c.querySelectorAll(".cmc").length, 1);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: OpenRouter spend shown beside OpenCode working", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "opencode", created: 1792280000, state: "busy", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.__chat = { session: "s1", next: 200, cost: 0.4851569, items: [{ id: "1", role: "user", text: "Hi" }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const ty = p.d.querySelector(".tchat .typing"), tc = ty.querySelector(".tcost");
  assert.ok(!ty.hidden, "OpenCode is working");
  assert.strictEqual(ty.querySelector(".wt").textContent, "opencode is working…");
  assert.strictEqual(tc.hidden, false, "the OpenRouter spend is shown");
  assert.strictEqual(tc.textContent, "$0.49");
  p.w.__chat = { session: "s1", next: 201, cost: 0.9, items: [] };
  await new Promise(r => setTimeout(r, 1350)); await p.settle();
  assert.strictEqual(tc.textContent, "$0.90", "the spend follows the conversation");
  assert.deepStrictEqual(p.errors, []);
  const q = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "opencode", created: 1792280000, state: "busy", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await q.settle(); await q.settle();
  q.w.__chat = { session: "s1", next: 200, cost: 0, items: [{ id: "1", role: "user", text: "Hi" }] };
  q.d.querySelector('#tbar [data-tview="chat"]').click(); await q.settle(); await q.settle();
  assert.strictEqual(q.d.querySelector(".tchat .typing .tcost").hidden, true, "no mounted cost: nothing shown");
  assert.deepStrictEqual(q.errors, []);
});

const DLG = o => ({ title: "", step: "", tabs: [], body: [], options: [], foot: "", adjust: false, input: false, go: null, back: "", keys: [{ k: "Escape", label: "Cancel" }],
  across: false, toggle: "Enter", amend: false, hold: "", filter: false, more: false, turn: false, sig: "s1", ...o });
const OPT = (label, o) => ({ label, desc: "", cur: false, check: null, ...o });
const CLAUDE = o => ({ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "claude", live: true, ...o });
const answers = p => p.calls.filter(x => x.path === "/api/term/answer").map(x => JSON.parse(x.body));

for (const phone of [false, true]) test(`Terminals open in the Chat (${phone ? "phone" : "computer"}), the terminal view stays one click away`, async () => {
  const p = page({ phone, view: "chat", hash: "#terminals", term: [CLAUDE(), { ...CLAUDE(), id: "t00000002", kind: "shell", chat: "", live: false }] });
  await p.settle(); await p.settle();
  const c = () => p.d.querySelector(".tchat:not([hidden])");
  assert.ok(c(), "the Chat is shown at once");
  assert.ok(p.d.querySelector('#tbar [data-tview="chat"][aria-pressed="true"]'));
  await new Promise(r => setTimeout(r, 900));
  assert.strictEqual(p.w.__ws.length, 0, "no terminal attached behind it: its size does not follow this page");
  p.d.querySelector('#tbar [data-tsel="t00000001"]').click(); await p.settle();
  p.d.querySelector('#tbar [data-tview="term"]').click(); await p.settle(); await p.settle();
  assert.ok(!c(), "terminal view on request");
  await until(() => p.w.__ws.length);
  assert.match(p.w.__ws[0], /id=t00000001.*&claim=1/, "it takes the size of this screen");
  p.w.__es.emit([CLAUDE({ state: "busy" }), { ...CLAUDE(), id: "t00000002", kind: "shell", chat: "", live: false }]); await p.settle();
  assert.ok(!c(), "the choice is kept for this terminal");
  p.d.querySelector('#tbar [data-tsel="t00000002"]').click(); await p.settle();
  assert.ok(c(), "the others still open in the Chat");
  assert.deepStrictEqual(p.errors, []);
});

test("Settings: terminals can open in the terminal view on this device", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  await p.settle(); await p.settle();
  p.d.querySelector("#setBtn").click(); await p.settle();
  const b = k => p.d.querySelector(`#sDlg [data-tvdef="${k}"]`);
  assert.ok(b("chat").classList.contains("on"));
  b("term").click(); await p.settle();
  assert.ok(b("term").classList.contains("on") && !b("chat").classList.contains("on"));
  assert.strictEqual(p.w.localStorage.tvdef, "term");
  p.d.querySelector("#sDlg [data-close]").click(); p.w.eval("paintTerm()"); await p.settle(); await p.settle();
  assert.ok(!p.d.querySelector(".tchat:not([hidden])"), "the open terminal follows");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a question is answered in place of the composer", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE({ state: "wait", ask: true, msg: "Claude asks" })] });
  const q = DLG({ title: "Color", body: [{ code: false, text: "Which <color>?" }], options: [OPT("Blue", { cur: true, desc: "Calm" }), OPT("Green"), OPT("Type something else", { free: true })] });
  p.w.__chat = { session: "s1", items: [], next: 1, live: "claude", dlg: q };
  await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), box = c.querySelector(".cask");
  assert.ok(!box.hidden && c.classList.contains("asking"), "the card takes the place of the composer");
  assert.strictEqual(box.querySelector(".q").textContent, "Which <color>?", "its text is escaped");
  assert.deepStrictEqual([...box.querySelectorAll("[data-cpick] span")].map(x => x.textContent), ["BlueCalm", "Green"], "the free line is a text field");
  p.w.__answer = { dlg: null }; p.w.__chat = { session: "s1", items: [], next: 2, live: "claude", dlg: null };
  box.querySelector('[data-cpick="1"]').click(); await p.settle(); await p.settle();
  assert.deepStrictEqual(answers(p), [{ id: "t00000001", sig: "s1", pick: 1 }]);
  assert.ok(box.hidden && !c.classList.contains("asking"), "answered: the composer is back");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: own answer, draft kept apart, refused when the question changed", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  p.w.__chat = { session: "s1", items: [], next: 1, live: "claude", dlg: null };
  await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), box = c.querySelector(".cask"), ta = c.querySelector(".cin textarea");
  ta.value = "My next message"; ta.dispatchEvent(new p.w.Event("input"));
  const q = DLG({ title: "Create file", amend: true, body: [{ code: true, text: "1 hello" }, { code: false, text: "Create it?" }], options: [OPT("Yes", { cur: true }), OPT("No")] });
  p.w.__chat = { session: "s1", items: [], next: 2, live: "claude", dlg: q };
  await until(() => !box.hidden);
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.ok(!p.calls.some(x => x.path === "/api/term/say") && !answers(p).length, "what was being written does not answer the question");
  const f = box.querySelector("[data-cfree]");
  assert.match(f.placeholder, /refuse/);
  f.value = "use another name"; f.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  const q2 = { ...q, sig: "s2", body: [{ code: false, text: "Another one?" }] };
  p.w.__answer = { dlg: q2, stale: true }; p.w.__chat = { session: "s1", items: [], next: 3, live: "claude", dlg: q2 };
  box.querySelector("[data-cfs]").click(); await p.settle();
  assert.deepStrictEqual(answers(p), [{ id: "t00000001", sig: "s1", text: "use another name" }]);
  assert.match(p.d.body.textContent, /question changed/);
  assert.match(box.textContent, /Another one\?/, "the new question is shown");
  p.w.__answer = { dlg: null }; p.w.__chat = { session: "s1", items: [], next: 4, live: "claude", dlg: null };
  await until(() => !box.classList.contains("wait")); box.querySelector('[data-cpick="0"]').click(); await p.settle(); await p.settle();
  assert.strictEqual(ta.value, "My next message", "the draft is still there");
  assert.ok(!ta.disabled);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: several choices, steps, menu with two outcomes, unreadable screen", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  p.w.__chat = { session: "s1", items: [], next: 1, live: "claude", dlg: DLG({ tabs: [{ label: "Color", done: true, on: false }, { label: "Pages", done: false, on: true }, { label: "Submit", done: false, on: false }], back: "Left", go: { pick: 2, label: "Next" },
    body: [{ code: false, text: "Which pages?" }], options: [OPT("Home", { check: true }), OPT("Cart", { check: false, cur: true }), OPT("Next", { next: true })] }) };
  await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), box = c.querySelector(".cask"), idle = () => until(() => !box.classList.contains("wait"));
  assert.deepStrictEqual([...box.querySelectorAll('[role="checkbox"]')].map(x => x.getAttribute("aria-checked")), ["true", "false"]);
  assert.strictEqual(box.querySelector(".cat .on").textContent, "Pages");
  p.w.__answer = { dlg: p.w.__chat.dlg };
  box.querySelector(".cak .pri").click(); await p.settle(); await idle();
  box.querySelector('[data-ckey="Left"]').click(); await p.settle(); await idle();
  assert.deepStrictEqual(answers(p).map(({ pick, key }) => pick ?? key), [2, "Left"]);
  const menu = DLG({ title: "Select model", sig: "m", hold: "Save", adjust: true, foot: "  Medium effort ←/→ to adjust", keys: [{ k: "s", label: "Use this session only" }, { k: "Escape", label: "Cancel" }], options: [OPT("Opus"), OPT("Haiku", { cur: true })] });
  p.w.__chat = { session: "s1", items: [], next: 2, live: "claude", dlg: menu }; p.w.__answer = { dlg: menu };
  await until(() => /Select model/.test(box.textContent));
  assert.strictEqual(box.querySelector(".cao.on").textContent, "Haiku", "the current choice is marked");
  box.querySelector('[data-cpick="0"]').click(); await p.settle(); await idle();
  assert.deepStrictEqual(answers(p).pop(), { id: "t00000001", sig: "m", pick: 0, hold: true }, "picking does not save: the outcome is a button");
  assert.match(box.querySelector(".cak").textContent, /Medium effort.*Use this session only.*Cancel.*Save/);
  p.w.__chat = { session: "s1", items: [], next: 3, live: "claude", dlg: null, raw: "some unknown screen", lost: true }; p.w.__answer = { dlg: null };
  box.querySelector('[data-ckey="Escape"]').click();
  await until(() => box.querySelector(".csc"));
  assert.strictEqual(box.querySelector(".csc").textContent, "some unknown screen", "shown as it is after a few seconds, with the keys");
  assert.ok(box.querySelector('.ckeys [data-ckey="Enter"]'));
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: an answer being written never lands in the next question", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  const Q = (sig, t) => DLG({ sig, body: [{ code: false, text: t }], options: [OPT("Blue", { cur: true }), OPT("Type something", { free: true })] });
  let n = 1; const show = dlg => { p.w.__chat = { session: "s1", items: [], next: ++n, live: "claude", dlg } };
  show(Q("q1", "Color?")); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), box = c.querySelector(".cask"), ta = c.querySelector(".cin textarea"), f = () => box.querySelector("[data-cfree]");
  f().focus(); f().value = "dark purple"; f().dispatchEvent(new p.w.Event("input", { bubbles: true }));
  show(Q("q2", "Pages?")); await until(() => /Pages/.test(box.textContent));
  assert.strictEqual(f().value, "", "answered elsewhere: the field of the next question is empty");
  assert.strictEqual(ta.value, "dark purple", "what was written is kept in the message box");
  assert.match(p.d.body.textContent, /in the message box/);
  show(Q("q1", "Color?")); await until(() => /Color/.test(box.textContent));
  assert.deepStrictEqual([f().value, ta.value], ["dark purple", ""], "the same question again: back in its field");
  p.w.__answer = { dlg: null }; show(null);
  box.querySelector('[data-cpick="0"]').click(); await p.settle(); await p.settle();
  assert.strictEqual(ta.value, "", "another choice was made: nothing left behind");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a permission that does not fit says so; keys for a raw screen do not answer a question", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  p.w.__chat = { session: "s1", items: [], next: 1, live: "claude", dlg: DLG({ title: "Permission", cut: 55, body: [{ code: true, text: "51 print(51)" }], options: [OPT("Yes", { cur: true }), OPT("No")] }) };
  await p.settle(); await p.settle();
  const box = p.d.querySelector(".tchat .cask");
  assert.match(box.querySelector(".cas").firstElementChild.textContent, /^55 lines are not shown/, "first thing read, above the text");
  p.w.__answer = { dlg: null };
  for (let i = 2; i < 6; i++) { p.w.__chat = { session: "s1", items: [], next: i, live: "claude", dlg: null, raw: "screen", lost: true }; await new Promise(r => setTimeout(r, 1300)) }
  box.querySelector('[data-ckey="NPage"]').click(); await p.settle();
  assert.deepStrictEqual(answers(p).pop(), { id: "t00000001", sig: "raw", key: "NPage" });
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a password asked by a command is hidden and never kept", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE({ kind: "shell", chat: "", live: false })] });
  const sh = o => ({ session: "", items: [], next: null, live: "", dlg: null, shell: { text: "Password:", busy: true, full: false, cmd: "sudo", secret: true, ...o } });
  p.w.__chat = sh(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), ta = c.querySelector(".cin textarea");
  assert.ok(c.classList.contains("secret"), "masked by the style sheet"); assert.match(ta.placeholder, /Password/);
  ta.value = "hunter2"; ta.dispatchEvent(new p.w.Event("input"));
  assert.ok(!JSON.stringify({ ...p.w.sessionStorage, ...p.w.localStorage }).includes("hunter2"), "not in the saved drafts");
  p.w.__chat = sh({ text: "$", busy: false, cmd: "", secret: false });
  await until(() => !c.classList.contains("secret"));
  assert.strictEqual(ta.value, "", "not left in clear once the prompt is over");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a terminal without agent shows its command line and runs what is typed", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE({ kind: "shell", chat: "", live: false })] });
  p.w.__chat = { session: "", items: [], next: null, live: "", dlg: null, shell: { text: "~/repos $", busy: false, full: false, cmd: "" } };
  await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), ta = c.querySelector(".cin textarea"), send = async v => { ta.value = v; ta.dispatchEvent(new p.w.Event("input")); c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle() };
  assert.strictEqual(c.querySelector(".cshell pre").textContent, "~/repos $");
  assert.strictEqual(c.querySelectorAll(".claunch [data-launch]").length, 4, "agents one touch away, on a computer too");
  assert.strictEqual(ta.placeholder, "Type a command");
  await send("git status");
  assert.deepStrictEqual(JSON.parse(p.calls.find(x => x.path === "/api/term/say").body), { id: "t00000001", text: "git status", shell: true });
  assert.ok(!c.querySelector(".pend"), "no message bubble: the output shows the command");
  p.w.__chat = { session: "", items: [], next: null, live: "", dlg: null, shell: { text: "~/repos $ sleep 9", busy: true, full: false, cmd: "sleep" } };
  await until(() => c.querySelector(".csend").classList.contains("stop"));
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.deepStrictEqual(answers(p), [{ id: "t00000001", sig: "", key: "C-c" }], "the button stops the command");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a message written for an agent that quit is not run as a command at the first press", async () => {
  const p = page({ view: "chat", hash: "#terminals", term: [CLAUDE()] });
  p.w.__chat = { session: "s1", items: [], next: 1, live: "claude", dlg: null };
  await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), ta = c.querySelector(".cin textarea"), says = () => p.calls.filter(x => x.path === "/api/term/say").length;
  ta.value = "rm the old files"; ta.dispatchEvent(new p.w.Event("input"));
  p.w.__chat = { session: "s1", items: [], next: 2, live: "", dlg: null, shell: { text: "$", busy: false, full: false, cmd: "" } };
  await until(() => c.classList.contains("shell"));
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.strictEqual(says(), 0); assert.match(p.d.body.textContent, /No agent runs here any more/);
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.strictEqual(says(), 1, "sent on the second press");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: the jump-to-bottom button hides when collapsed tools remove the scroll", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  const ros = [];
  p.w.ResizeObserver = class { constructor(cb) { this.cb = cb; ros.push(this) } observe() {} };
  p.w.__chat = { session: "s1", next: 120, items: [{ id: "1", role: "assistant", text: "Done." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), cl = c.querySelector(".cl"), down = c.querySelector(".cdown");
  let sh = 1200, ch = 400, st = 0;
  Object.defineProperties(cl, { scrollHeight: { get: () => sh, configurable: true }, clientHeight: { get: () => ch, configurable: true },
    scrollTop: { get: () => st, set: v => { st = Math.max(0, Math.min(v, Math.max(0, sh - ch))) }, configurable: true } });
  cl.scrollTo = o => { st = o.top ?? 0 };
  // a tall tool is open and the user scrolled up: the button offers the way back
  sh = 2000; st = 0;
  cl.dispatchEvent(new p.w.Event("pointerdown")); cl.dispatchEvent(new p.w.Event("scroll"));
  assert.strictEqual(down.hidden, false, "away from the bottom with a scroll: button shown");
  // the tool folds back, the conversation no longer scrolls: no button left behind
  p.w.__chat = { session: "s1", next: 121, items: [{ id: "2", role: "assistant", text: "Short." }] };
  sh = 300; st = 0;
  ros.forEach(r => r.cb([])); await p.settle();
  assert.strictEqual(down.hidden, true, "no vertical scroll: button hidden");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: \"/\" menu (commands, model, MCP servers)", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), ta = c.querySelector("textarea"), pop = c.querySelector(".cpop");
  assert.ok(p.calls.some(x => x.path === "/api/term/cmds?id=t00000001"), "commands read when the Chat opens");
  const type = async v => { ta.value = v; ta.dispatchEvent(new p.w.Event("input")); await p.settle(); };
  const key = async k => { ta.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true })); await p.settle(); };
  const names = () => [...pop.querySelectorAll(".cpi b")].map(b => b.textContent);
  await type("/");
  assert.ok(!pop.hidden, "\"/\" opens the menu");
  assert.strictEqual(ta.getAttribute("aria-expanded"), "true");
  assert.deepStrictEqual(names(), ["/clear", "/mcp", "/model", "/plugin", "/souvenir", "/fal-ai:generate-image"]);
  const rows = [...pop.querySelectorAll(".cpi")];
  assert.ok(!rows.slice(0, 4).some(x => x.querySelector("small")), "built-in commands (k = Command): no label");
  assert.match(rows[4].textContent, /Skill/, "a skill carries its label");
  await type("/gen");
  assert.deepStrictEqual(names(), ["/fal-ai:generate-image"], "MCP prompt found by a word of its name");
  await key("Tab");
  assert.strictEqual(ta.value, "/mcp__fal-ai__generate-image ", "Tab completes with the name Claude expects");
  assert.ok(pop.hidden, "arguments: no more menu");
  await type("/mod"); await key("Enter");
  assert.strictEqual(ta.value, "/model ");
  assert.deepStrictEqual(names(), ["opus", "claude-opus-5-5", "claude-sonnet-5-5"]);
  assert.match(pop.querySelectorAll(".cpi")[1].textContent, /current/, "current model marked");
  await key("ArrowDown"); await key("ArrowDown"); await key("Enter"); await p.settle();
  assert.deepStrictEqual(JSON.parse(p.calls.filter(x => x.path === "/api/term/say").pop().body), { id: "t00000001", text: "/model claude-sonnet-5-5" });
  assert.ok(!c.hidden, "/model with a name: stay in the Chat");
  await type("/cle"); c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle();
  assert.strictEqual(JSON.parse(p.calls.filter(x => x.path === "/api/term/say").pop().body).text, "/clear");
  await type("/cl"); await key("Escape");
  assert.ok(pop.hidden, "Escape closes the menu");
  assert.ok(!p.calls.some(x => x.path === "/api/term/interrupt"), "Escape in the menu does not interrupt Claude");
  await type("/mcp");
  await key("Tab");
  assert.deepStrictEqual(names(), ["fal-ai", "claude.ai Canva"]);
  assert.match(pop.textContent, /needs sign-in/);
  await key("Enter"); await p.settle(); await p.settle();
  assert.strictEqual(JSON.parse(p.calls.filter(x => x.path === "/api/term/say").pop().body).text, "/mcp");
  assert.ok(!c.hidden, "/mcp opens a window: it shows in the Chat");
  assert.ok(p.d.querySelector('#tbar [data-tview="chat"][aria-pressed="true"]'));
  assert.deepStrictEqual(p.errors, []);
});

test("Sidebar: repository search also finds hidden ones", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const rq = p.d.querySelector("#rq"), tree = () => p.d.querySelector("#tree");
  assert.ok(!tree().querySelector('[data-go="r:demo-user/cache"]'), "the hidden repository is not in the tree without a search");
  rq.value = "cac"; rq.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  const row = tree().querySelector('[data-go="r:demo-user/cache"]');
  assert.ok(row, "the hidden repository comes out of the search");
  assert.match(row.textContent, /hidden/);
  assert.ok(row.querySelector('.rowact [data-loc]'), "VS Code / Terminal (or Clone) buttons on the row, as in the tree");
  assert.ok(!tree().querySelector('[data-go="r:demo-user/tool"]'), "repositories that do not match disappear");
  rq.value = "acme site"; rq.dispatchEvent(new p.w.Event("input", { bubbles: true }));   // several words: account + repo
  assert.ok(tree().querySelector('[data-go="r:Acme-Agency/site"]'));
  rq.value = "zzzz"; rq.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  assert.match(tree().textContent, /No repo matches/);
  rq.value = "cac"; rq.dispatchEvent(new p.w.Event("input", { bubbles: true }));
  rq.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Enter", bubbles: true })); await p.settle();
  assert.strictEqual(p.w.location.hash, "#demo-user/cache");
  rq.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  assert.strictEqual(rq.value, "");
  assert.ok(tree().querySelector('[data-go="r:demo-user/tool"]'), "the tree comes back after Escape");
});

test("Sidebar: an account whose repos are all hidden disappears, edit mode shows it", async () => {
  const p = page({ data: { rev: 1, ui: { hide: { owners: [], repos: ["Acme-Agency/site"] } }, notes: {} } });
  await p.settle(); await p.settle();
  const tree = () => p.d.querySelector("#tree");
  assert.ok(tree().querySelector('[data-go="o:demo-user"]'), "the other account stays");
  assert.ok(!tree().querySelector('[data-go="o:Acme-Agency"]'), "the account with every repo hidden is gone");
  p.d.querySelector("#editBtn").click(); await p.settle();
  assert.ok(tree().querySelector('[data-go="o:Acme-Agency"]'), "edit mode still shows it to unhide its repos");
  tree().querySelector('[data-hidr="Acme-Agency/site"]').click(); await p.settle();
  p.d.querySelector("#editBtn").click(); await p.settle();
  assert.ok(tree().querySelector('[data-go="o:Acme-Agency"]'), "the account comes back once a repo is shown");
  assert.ok(tree().querySelector('[data-go="r:Acme-Agency/site"]'));
  assert.deepStrictEqual(p.errors, []);
});

test("Phone: bottom bar, new-terminal sheet, buttons never take focus", async () => {
  const p = page({ term: [], phone: true }), w = p.w, calls = p.calls, wait = p.settle, $ = s => p.d.querySelector(s);
  await wait(); await wait();
  assert.ok($("[data-pnav]"), "\"Projects\" in the bottom bar");
  assert.ok($('#views [data-go="@term"]'), "\"Terminals\" always there, even with no open terminal");
  w.eval('go("@term")'); await wait();
  $("[data-tmenu]").dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
  assert.ok($("#tSheet").open, "\"+\" opens the sheet");
  assert.equal($('#tSheet [aria-checked="true"]').dataset.shk, "shell", "Terminal chosen at start: tapping a project opens a terminal, not the last agent");
  const b = $('#tSheet [data-shgo]:not([data-shgo="~/repos"])'); assert.ok(b, "a cloned project offered"); const full = b.dataset.shgo;
  b.click(); await wait();
  const c = calls.filter(x => x.path === "/api/term/new").pop();
  assert.deepEqual(JSON.parse(c.body), { repo: full, kind: "shell" });
  assert.ok(!$("#tSheet").open, "the sheet closes"); assert.equal(w.eval("cur"), "@term");
  const ev = new w.MouseEvent("pointerdown", { bubbles: true, cancelable: true });
  $(".tbar .tcur").dispatchEvent(ev); assert.ok(ev.defaultPrevented, "a button of the window does not close the keyboard");
  const ta = $(".tcomp textarea"); ta.focus(); const h = w.innerHeight;
  Object.defineProperty(w, "innerHeight", { value: h - 300, configurable: true }); w.dispatchEvent(new w.Event("resize"));
  assert.ok(w.document.body.classList.contains("tkbd"));
  Object.defineProperty(w, "innerHeight", { value: h, configurable: true }); w.dispatchEvent(new w.Event("resize"));
  assert.ok(!w.document.body.classList.contains("tkbd")); assert.notEqual(w.document.activeElement, ta);
  const host = $(".termhost"); ta.focus(); w.eval("render()"); assert.equal($(".termhost"), host); assert.equal(w.document.activeElement, ta);
});

test("Phone: the program chips of the new-terminal sheet choose what opens", async () => {
  const p = page({ term: [], phone: true }), w = p.w, calls = p.calls, wait = p.settle, $ = s => p.d.querySelector(s);
  await wait(); await wait();
  w.eval('go("@term")'); await wait();
  $("[data-tmenu]").dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
  assert.equal($('#tSheet [data-shk][aria-checked="true"]').dataset.shk, "shell");
  $('#tSheet [data-shk="claude"]').click(); await wait();
  assert.equal($('#tSheet [data-shk="claude"]').getAttribute("aria-checked"), "true", "chosen chip is selected");
  assert.equal($('#tSheet [data-shk="shell"]').getAttribute("aria-checked"), "false");
  const b = $('#tSheet [data-shgo]:not([data-shgo="~/repos"])');
  b.click(); await wait();
  assert.deepStrictEqual(JSON.parse(calls.filter(x => x.path === "/api/term/new").pop().body), { repo: b.dataset.shgo, kind: "claude" });
  assert.ok(!$("#tSheet").open);
  assert.deepStrictEqual(p.errors, []);
});

test("Phone: agent launch buttons only on a blank (shell) terminal", async () => {
  const T = (id, kind) => ({ id, repo: "demo-user/tool", kind, created: 1792280000, state: "", t: 0, msg: "", unseen: false });
  const p = page({ phone: true, term: [T("t00000001", "claude")] });
  await p.settle(); await p.settle(); await p.settle();
  p.w.eval('go("@term")'); await p.settle(); await p.settle();
  assert.ok(p.d.querySelector('#tbar .tab.on[data-tsel="t00000001"]'));
  assert.equal(p.d.querySelectorAll(".tband [data-launch]").length, 0, "agent terminal: no launch buttons");
  p.w.__es.emit([T("t00000001", "claude"), T("t00000002", "shell")]); await p.settle(); await p.settle();
  p.d.querySelector('#tbar .tab[data-tsel="t00000002"]').click(); await p.settle(); await p.settle();
  const b = [...p.d.querySelectorAll(".tband [data-launch]")].map(x => x.dataset.launch);
  assert.deepStrictEqual(b, ["claude-ask", "opencode", "agy", "pi"], "shell terminal: launch buttons shown");
  p.d.querySelector('#tbar .tab[data-tsel="t00000001"]').click(); await p.settle(); await p.settle();
  assert.equal(p.d.querySelectorAll(".tband [data-launch]").length, 0);
  assert.deepStrictEqual(p.errors, []);
});

test("Phone: launch buttons go away while an agent runs in the shell, and come back when it quits", async () => {
  const T = live => ({ id: "t00000001", repo: "demo-user/tool", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "claude", live });
  const p = page({ phone: true, term: [T(false)] });
  p.w.__chat = { session: "s1", next: 1, items: [{ id: "1", role: "user", text: "Hi" }] };
  await p.settle(); await p.settle(); await p.settle();
  p.w.eval('go("@term")'); await p.settle(); await p.settle();
  const n = sel => p.d.querySelectorAll(sel + " [data-launch]").length;
  for (const [view, sel] of [["term", ".tband"], ["chat", ".tchat .claunch"]]) {
    p.d.querySelector(`#tbar [data-tview="${view}"]`).click(); await p.settle(); await p.settle();
    assert.equal(n(sel), 4, view + ": blank shell, buttons shown");
    p.w.__es.emit([T(true)]); await p.settle(); await p.settle();
    assert.equal(n(sel), 0, view + ": Claude runs, no buttons");
    p.w.__es.emit([T(false)]); await p.settle(); await p.settle();
    assert.equal(n(sel), 4, view + ": Claude quit, buttons back");
  }
  assert.deepStrictEqual(p.errors, []);
});

test("Launch button: the agent starts in this terminal, no other one opens, and the buttons leave at the press", async () => {
  for (const phone of [true, false]) for (const view of ["chat", "term"]) {
    if (!phone && view === "term") continue; // the band of the terminal view is for touch screens
    const p = page({ phone, hash: phone ? undefined : "#terminals", term: [{ id: "t00000001", repo: "demo-user/tool", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "", live: false }] });
    p.w.__chat = { session: "", items: [], next: null, live: "", dlg: null, shell: { text: "$", busy: false, full: false, cmd: "" } };
    await p.settle(); await p.settle(); await p.settle();
    if (phone) { p.w.eval('go("@term")'); await p.settle(); await p.settle() }
    p.d.querySelector(`#tbar [data-tview="${view}"]`)?.click(); await p.settle(); await p.settle();
    const sel = (view === "chat" ? ".tchat .claunch" : ".tband") + " [data-launch]", n = () => p.d.querySelectorAll(sel).length;
    await until(() => n() === 4);
    p.w.__launchKo = true; p.d.querySelector(sel).click(); await p.settle(); await p.settle();
    assert.equal(n(), 4, "refused: the buttons come back");
    p.w.__launchKo = false; p.d.querySelector(sel).click();
    assert.equal(n(), 0, view + ": gone at the press"); await p.settle(); await p.settle();
    assert.equal(n(), 0);
    assert.deepStrictEqual(JSON.parse(p.calls.filter(x => x.path === "/api/term/launch").pop().body), { id: "t00000001", kind: "claude-ask" });
    assert.ok(!p.calls.some(x => x.path === "/api/term/new"), "no new terminal");
    assert.deepStrictEqual(p.errors, []);
  }
});

test("#overview goes to All issues; #loop is a dedicated tab with PRs and ready issues", async () => {
  const gh = JSON.parse(JSON.stringify(GH)), rs = gh.owners.flatMap(o => o.repos), shown = rs.find(r => r.issues.length);
  const base = shown.issues[0], hid = rs.find(r => r.full === "demo-user/cache");
  shown.issues = Array.from({ length: 12 }, (_, k) => ({ ...base, n: 500 + k, title: "T" + k, labels: [{ name: "ready", color: "fff" }, ...(k === 11 ? [{ name: "prio:high", color: "f00" }] : [])] }));
  if (hid) hid.issues = [{ ...base, n: 999, repo: hid.full, title: "Hidden", labels: [{ name: "ready", color: "fff" }, { name: "prio:high", color: "f00" }], updated: "2027-01-01T00:00:00Z" }];
  const p = page({ hash: "#overview", gh });
  const pr = { n: 1, title: "PR locale", url: "https://github.com/x/1", draft: false, created: "2026-10-10T10:00:00Z", repo: shown.full, ci: "success", fixes: 35, verdict: "Bon", checks: ["a", "b"], model: "Qwen4 Heretic", reviewModel: "qwen4-35b-heretic" };
  p.w.__aprs = [pr, { ...pr, title: "Hidden PR", url: "https://github.com/x/2", repo: "demo-user/cache" }];
  await p.settle(); await p.settle(); await p.settle();
  assert.deepStrictEqual(p.errors, []);
  assert.strictEqual(p.w.location.hash, "");
  assert.strictEqual(p.d.querySelector("#main h2").textContent, "All issues");
  assert.strictEqual(p.d.querySelector("#views [data-go='@over']"), null);
  assert.ok(!p.calls.some(c => /agent-prs|overview|\/api\/loop/.test(c.path)), "nothing is read while on All issues");
  p.d.querySelector("#views [data-go='@loop']").click();
  await p.settle(); await p.settle(); await p.settle();
  const m = p.d.querySelector("#loopbody"), txt = m.textContent;
  assert.match(txt, /PR locale/); assert.doesNotMatch(txt, /Hidden PR|Hidden/);
  assert.match(txt, /Fixes issue #35/); assert.match(txt, /2 points to check/);
  assert.strictEqual(m.querySelector(".ovpr .tag.mdl").textContent, "Qwen4 Heretic");
  assert.match(m.querySelector(".ovpr summary").textContent, /Pre-review, qwen4-35b-heretic, 2 points to check/);
  assert.strictEqual(m.querySelectorAll(".iss").length, 10);
  assert.match(m.querySelector(".iss .t").textContent, /^T11/);
});

test("Dictation: no button when the server has no stt.py", async () => {
  const s = { id: "t00000001", repo: "demo-user/tool", kind: "shell", created: 1, state: "", t: 0, msg: "", unseen: false };
  for (const [stt, n] of [[undefined, 1], [false, 0]]) {
    const p = page({ hash: "#terminals", term: [s], stt });
    await p.settle(); await p.settle();
    assert.strictEqual(p.d.querySelectorAll("[data-tmic]").length, n);
    assert.deepStrictEqual(p.errors, []);
  }
});

test("Chat: the answer of a turn keeps its media", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "user", text: "make the board" }, { id: "2", role: "assistant", text: "I generate `/tmp/plan1.png`." },
    { id: "3", role: "tool", tool: "tu1", name: "Bash", summary: "gen", input: { command: "gen" } }, { id: "4", role: "result", tool: "tu1", text: "ok", error: false },
    { id: "5", role: "assistant", text: "Done: `/tmp/board.png`" }, { id: "6", role: "turn" },
    { id: "7", role: "tool", tool: "tu2", name: "Bash", summary: "git commit", input: { command: "git commit" } }, { id: "8", role: "result", tool: "tu2", text: "ok", error: false },
    { id: "9", role: "assistant", text: "Committed." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const a = [...p.d.querySelectorAll(".tchat .cm.a")];
  assert.strictEqual(a.length, 3);
  assert.ok(!p.d.querySelector(".tchat .cmed"), "no media deck is appended below answers");
  assert.deepStrictEqual([...a[0].querySelectorAll(".cfile.k-image")].map(x => x.getAttribute("title")), ["/tmp/plan1.png"], "cited image is an inline chip");
  assert.deepStrictEqual([...a[1].querySelectorAll(".cfile.k-image")].map(x => x.getAttribute("title")), ["/tmp/board.png"], "final answer before the hook keeps its file chip");
  assert.ok(!p.d.querySelector(".tchat .cm[data-role='turn'], .tchat .cm:empty"), "the end of turn is not shown");
});

test("Chat: bare file names under a folder cited apart are shown", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "user", text: "a banner" },
    { id: "2", role: "assistant", text: "Files in `/home/x/repo/docs/linkedin/` (Laptop : `/mnt/pc/docs/linkedin/`) :\n- `a-photo.png` : dark\n- `/tmp/b.png` : cream" }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const chips = [...p.d.querySelectorAll(".tchat .cm.a .cfile.k-image")];
  assert.deepStrictEqual(chips.map(c => c.getAttribute("title")), ["a-photo.png", "/tmp/b.png"]);
  assert.deepStrictEqual(JSON.parse(chips[0].dataset.d), ["/home/x/repo/docs/linkedin/", "/mnt/pc/docs/linkedin/"], "bare file carries the cited folders");
  assert.strictEqual(p.w.eval('fURL("t00000001", "/tmp/b.png", ["/a/"]).includes("&d=")'), false, "absolute path: no folder");
  assert.ok(!p.d.querySelector(".tchat .cmed"), "no media deck is appended");
});

test("Chat: a folder cited in the answer lists its media files and names them in place", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  const dir = "/home/dev/Partage/ecoute-locale";
  const files = ["chanson-A.mp3", "foule-A.mp3", "souffle-A.mp3", "voix-A.mp3", "voix-B.mp3"].map(n => ({ n, k: "audio", s: 100 }));
  files.push({ n: "notes.md", k: "markdown", s: 10 });
  p.w.__folders = { [dir]: files };
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Tout est dans `" + dir + "` (5 mp3, `~/Partage/ecoute-locale`), clé dans `notes.md`. À toi : `voix-A` à `voix-B`, `foule-*`." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  await new Promise(r => setTimeout(r, 60));
  assert.strictEqual(msg.querySelector(".cfolder"), null, "a cited folder is not listed on its own");
  assert.ok(!msg.textContent.includes(dir), "raw folder path is replaced inline");
  const chips = [...msg.querySelectorAll(".cfile.k-folder")];
  assert.deepStrictEqual(chips.map(c => c.textContent), ["ecoute-locale", "ecoute-locale"], "both spellings become folder chips");
  chips[0].click(); await p.settle(); await p.settle();
  const box = msg.querySelector(".cfolder");
  assert.ok(box && !box.hidden, "clicking the folder chip lists the folder on demand");
  assert.strictEqual(box.querySelector(".cfhead b").textContent, "ecoute-locale");
  const audios = [...box.querySelectorAll("figure.mf.a audio")].map(a => new URL(a.getAttribute("src"), "http://x").searchParams.get("p"));
  assert.deepStrictEqual(audios.map(x => x.split("/").pop()), ["chanson-A.mp3", "foule-A.mp3", "souffle-A.mp3", "voix-A.mp3", "voix-B.mp3"], "every media file in the folder is listed");
  assert.strictEqual(box.querySelectorAll(".fcard.k-markdown").length, 1, "the folder lists all its files, including notes.md");
  const stems = [...msg.querySelectorAll(".cfile.k-audio")].map(x => [x.textContent, x.getAttribute("title")]);
  assert.deepStrictEqual(stems.map(x => x[0]), ["voix-A.mp3", "voix-B.mp3"], "bare names become clickable audio chips");
  assert.strictEqual(stems[0][1], "~/Partage/ecoute-locale/voix-A.mp3");
  chips[0].click(); assert.strictEqual(box.hidden, true, "clicking the folder chip folds the panel");
  chips[1].click(); assert.strictEqual(box.hidden, false, "either spelling reopens it");
  msg.querySelector(".cfile.k-audio").click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "the audio chip opens the preview");
  assert.match(p.d.querySelector("#fBody audio").getAttribute("src"), /voix-A\.mp3/);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: approximate values (~3,5 M, ~0,80 $) are not taken for folders", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 120, items: [{ id: "1", role: "assistant", text:
    "| Poste | Tokens | Coût |\n| --- | --- | --- |\n| Réparations, tests | ~3,5 M | ~0,80 $ |\n| Vérification | ~2,7 M | ~0,90 $ |\n\nEnviron 0,55 $ et ~3 M de plus." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelectorAll(".cfile.k-folder").length, 0, "no folder chip for approximate numbers");
  assert.strictEqual(msg.querySelector(".cfolder"), null, "no folder panel requested");
  assert.match(msg.textContent, /~3,5 M/);
  assert.match(msg.textContent, /~0,80 \$/);
  assert.match(msg.textContent, /~2,7 M/);
  assert.match(msg.textContent, /~0,90 \$/);
  assert.strictEqual(p.w.eval('JSON.stringify(folderPaths("~3,5 M ~0,80 $ ~/demo /home/dev/Partage/ecoute-locale"))'), JSON.stringify(["~/demo", "/home/dev/Partage/ecoute-locale"]));
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a code folder with documents stays folded until its folder chip is clicked", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__folders = { "/home/dev/repos/demo/out": [{ n: "plan.pdf", k: "pdf", s: 20 }, { n: "rapport.md", k: "markdown", s: 10 }] };
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Les livrables sont dans `~/repos/demo/out`." }] }; // public-ok: fictive test path
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  await until(() => msg.querySelector(".cfile.k-folder"));
  await new Promise(r => setTimeout(r, 60));
  assert.strictEqual(msg.querySelector(".cfolder"), null, "documents in a repo folder are not expanded on their own");
  msg.querySelector(".cfile.k-folder").click(); await p.settle();
  const box = msg.querySelector(".cfolder");
  assert.ok(box && !box.hidden, "the click lists the folder");
  assert.deepStrictEqual([...box.querySelectorAll(".fcard .fnm")].map(x => x.textContent), ["plan.pdf", "rapport.md"]);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: linked images preview inline, plain paths are shown once (two spellings of one path)", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "agy-auto", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "agy" }] });
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  await p.settle(); await p.settle();
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "user", text: "regarde ~/src/x/docs/hero.png" , images: ["/home/dev/src/x/docs/hero.png"] },
    { id: "2", role: "assistant", text: "composé en [hero.png](file:///home/dev/repos/browsie/docs/assets/hero.png) et [browsie.png](file:///home/dev/repos/emoubarak/assets/browsie.png)" },
    { id: "3", role: "assistant", text: "Saved at ~/src/x/docs/shot.png, also /home/dev/src/x/docs/shot.png, and ![view](/tmp/view.png)" }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat");
  assert.strictEqual(c.querySelectorAll(".cm.u .bimgs img").length, 1, "same user image in ~/ and /home/ spellings: one thumbnail");
  const a = [...c.querySelectorAll(".cm.a")];
  assert.ok(!c.querySelector(".cm.a .cmed"), "no media deck is appended below answers");
  const ch0 = [...a[0].querySelectorAll(".cfile.k-image")];
  assert.deepStrictEqual(ch0.map(x => x.textContent), ["hero.png", "browsie.png"], "media file links become interactive image chips");
  assert.deepStrictEqual(ch0.map(x => x.getAttribute("title")), ["~/repos/browsie/docs/assets/hero.png", "~/repos/emoubarak/assets/browsie.png"]); // public-ok: fictive test path
  assert.ok(!/\/home\/dev\/repos/.test(a[0].textContent), "linked image paths stay hidden from the text");
  const ch1 = [...a[1].querySelectorAll(".cfile.k-image")];
  assert.deepStrictEqual(ch1.map(x => x.getAttribute("title")), ["~/src/x/docs/shot.png", "/tmp/view.png"], "one path in two spellings becomes one chip; a markdown image becomes a chip");
  assert.ok(!/\/home\/dev\/src\/x\/docs\//.test(a[1].textContent), "plain media paths are hidden from the text");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: ouvre-dossier commands and raw paths are not shown; the file is a clickable chip", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  await p.settle(); await p.settle();
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Alternatives classées : détail dans `/home/dev/scratch/voix-agentdesk-alternatives.md` (`ouvre-dossier /home/dev/scratch/voix-agentdesk-alternatives.md` ; Surface : `/mnt/laptop/home/dev/scratch/voix-agentdesk-alternatives.md`), liens versés au registre." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.ok(!/ouvre-dossier/.test(msg.textContent), "no ouvre-dossier command in the chat");
  assert.ok(!/Surface/.test(msg.textContent), "the Surface clause is hidden too");
  assert.ok(!/\/home\/dev|\/mnt\/laptop/.test(msg.textContent), "no raw paths in the text");
  const chips = [...msg.querySelectorAll(".cfile")];
  assert.ok(chips.length >= 1 && chips.every(x => x.textContent === "voix-agentdesk-alternatives.md"), "file chips show the file name only");
  assert.ok(!/\[.*\]\(file:/.test(msg.textContent), "no raw markdown left in the text");
  chips[0].click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "clicking the chip opens the file preview");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: Surface clauses are hidden, no path and no markdown", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "agy-auto", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "agy" }] });
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  await p.settle(); await p.settle();
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Prêts et ouverts dans [script-et-devis.md](file:///home/dev/work/launch/script-et-devis.md) (`Surface : /mnt/laptop/work/launch/script-et-devis.md`)." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.ok(!/\/home\/dev|\/mnt\/laptop/.test(msg.textContent), "no raw path in the visible text");
  assert.ok(!/\]\(file:/.test(msg.textContent), "no raw markdown link in the visible text");
  assert.strictEqual(msg.querySelectorAll(".cfile").length, 1, "the file link is a chip");
  assert.ok(!/Surface/.test(msg.textContent), "the Surface clause is hidden entirely");
  assert.ok(!/\(\)/.test(msg.textContent), "no empty parentheses left behind");
  assert.match(msg.textContent, /script-et-devis\.md/, "the file name stays in the link");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: Antigravity items", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "agy-auto", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "agy" }] });
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  await p.settle(); await p.settle();
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "0", role: "user", text: "look at this capture", images: ["/home/dev/.gemini/brain/x/shot.png"] },
    { id: "1.t", role: "thinking", text: "Long reflection line without line breaks", fold: true },
    { id: "1.0", role: "tool", tool: "2", name: "TodoWrite", summary: "✓ Step 1", input: { todos: "✓ Step 1\n▸ Step 2\n✗ Step 3\n· Step 4" } },
    { id: "2", role: "result", tool: "2", text: "OK", error: false },
    { id: "1.1", role: "tool", tool: "3", name: "MultiEdit", summary: "/home/dev/a.py", input: { file_path: "/home/dev/a.py", edits: [{ old_string: "a", new_string: "b" }, { old_string: "c", new_string: "d" }] } },
    { id: "3", role: "result", tool: "3", text: "ok", error: false },
    { id: "1.2", role: "tool", tool: "4", name: "Read", summary: "/home/dev/a.py", input: { file_path: "/home/dev/a.py", start_line: 10, end_line: 25 } },
    { id: "4", role: "result", tool: "4", text: "code", error: false },
    { id: "1.3", role: "tool", tool: "5", name: "TaskManage", summary: "kill task-14", input: { action: "kill", task_id: "task-14", summary: "kill task-14" } },
    { id: "5", role: "result", tool: "5", text: "killed", error: false },
    { id: "1.4", role: "tool", tool: "6", name: "mcp__fal-ai__search_models", summary: "upscale", input: { query: "upscale" } },
    { id: "6", role: "result", tool: "6", text: "ok", error: false },
    { id: "7", role: "assistant", text: "Fixed in [term.py](file:///home/dev/repos/dashboard/term.py#L10-L20), see [doc](https://example.com) and [shot.png](file:///home/dev/scratch/shot.png) (not https://evil.example/x.png)." }
  ] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat");
  const uimg = c.querySelector(".cm.u .bimgs img");
  assert.ok(uimg && uimg.getAttribute("src").includes("shot.png"), "user image thumbnail shown");
  const acts = [...c.querySelectorAll(".act:not(.thk)")];
  assert.strictEqual(acts[0].querySelector(".acv").textContent, "Task list");
  assert.strictEqual(acts[0].querySelector(".acg").textContent, "1/4, Step 2");
  const tlis = [...acts[0].querySelectorAll(".ctodos li")];
  assert.deepStrictEqual(tlis.map(x => [x.className, x.textContent]), [["done", "✓Step 1"], ["run", "▸Step 2"], ["ko", "✗Step 3"], ["", "·Step 4"]]);
  // MultiEdit: two del/add pairs
  assert.strictEqual(acts[1].querySelectorAll("pre.del").length, 2);
  assert.strictEqual(acts[1].querySelectorAll("pre.add").length, 2);
  assert.strictEqual(acts[2].querySelector(".acg").textContent, "~/a.py:10-25");
  assert.strictEqual(acts[2].querySelector(".tb .fp").textContent, "~/a.py (L10–25)");
  assert.strictEqual(acts[3].querySelector(".acv").textContent, "Background task");
  assert.strictEqual(acts[4].querySelector(".acv").textContent, "fal-ai search_models");
  const msg = c.querySelector(".cm.a");
  const cfiles = [...msg.querySelectorAll(".cfile")];
  assert.deepStrictEqual(cfiles.map(x => x.textContent), ["term.py", "shot.png"]);
  assert.strictEqual(cfiles[0].getAttribute("title"), "~/repos/dashboard/term.py:10-20");
  assert.ok(cfiles[0].querySelector("svg.i") && cfiles[1].querySelector("svg.i"), "each file chip carries a file-type icon");
  const links = [...msg.querySelectorAll("a:not(.mdl):not(.cmed a)")];
  assert.deepStrictEqual(links.map(a => a.getAttribute("href")), ["https://example.com", "https://evil.example/x.png"]);
  assert.ok(links.every(a => a.getAttribute("target") === "_blank" && a.getAttribute("href").startsWith("https://")));
  const meds = [...msg.querySelectorAll(".cmed")];
  assert.strictEqual(meds.length, 0, "no media deck is appended below the answer");
  assert.strictEqual(cfiles[1].getAttribute("title"), "~/scratch/shot.png", "file:// image link is an inline chip");
  assert.ok(!msg.textContent.includes("/home/dev/scratch"), "linked image path stays hidden");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: linked video previews inline; documents show type icon and file name only", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "agy-auto", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "agy" }] });
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  await p.settle(); await p.settle();
  const V = "/home/dev/repos/browsie/browsie-videos/launch-trailer/rendu/2026-12-28-browsie-launch-trailer.mp4";
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Fait : trailer dans [2026-12-28-browsie-launch-trailer.mp4](file://" + V + ") (`Surface : /mnt/laptop/repos/browsie/browsie-videos/launch-trailer/rendu/2026-12-28-browsie-launch-trailer.mp4`), rapport [~/src/x/out/rapport.pdf](file:///home/dev/src/x/out/rapport.pdf) et [/home/dev/out/notes.md](file:///home/dev/out/notes.md)." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelectorAll(".cmed").length, 0, "no video player is appended below the answer");
  const vids = [...msg.querySelectorAll(".cfile.k-video")];
  assert.strictEqual(vids.length, 1, "the video is a clickable chip, once even with a mounted spelling and a copy");
  assert.strictEqual(vids[0].getAttribute("title"), "~/repos/browsie/browsie-videos/launch-trailer/rendu/2026-12-28-browsie-launch-trailer.mp4"); // public-ok: fictive test path
  assert.ok(!/\/mnt\/laptop|\/home\/dev\/repos/.test(msg.textContent), "no raw paths left in the visible text");
  assert.match(msg.textContent, /2026-12-28-browsie-launch-trailer\.mp4/, "the file name stays readable in the sentence");
  const pdf = msg.querySelector(".cfile.k-pdf"), md = msg.querySelector(".cfile.k-markdown");
  assert.ok(pdf && md, "documents stay clickable chips");
  assert.strictEqual(pdf.textContent, "rapport.pdf", "pdf chip shows the file name only");
  assert.strictEqual(md.textContent, "notes.md", "markdown chip shows the file name only");
  assert.ok(pdf.querySelector("svg.i") && md.querySelector("svg.i"), "each document chip carries its type icon");
  assert.notStrictEqual(pdf.querySelector("svg.i").innerHTML, md.querySelector("svg.i").innerHTML, "pdf and markdown icons differ");
  pdf.click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "clicking the chip opens the preview");
  assert.match(p.d.querySelector("#fBody .fpdf").getAttribute("src"), /rapport\.pdf/);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: relative files and previews resolve from a folder cited earlier in the conversation", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 300, items: [
    { id: "1", role: "user", text: "go" },
    { id: "2", role: "tool", tool: "b1", name: "Bash", summary: "cd show", input: { command: "cd /home/dev/repo/instance/show && ls" } },
    { id: "3", role: "result", tool: "b1", text: "ok", error: false },
    { id: "4", role: "assistant", text: "Vidéo : `ep/rendu/final.mp4`. Notes : `commun/outils/guide.md` et `commun/outils/liste.tsv`." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelectorAll(".cmed").length, 0, "no media deck is appended below the answer");
  const chips = [...msg.querySelectorAll(".cfile")];
  assert.deepStrictEqual(chips.map(x => x.textContent), ["final.mp4", "guide.md", "liste.tsv"], "relative media and documents become chips");
  assert.strictEqual(chips[0].getAttribute("title"), "ep/rendu/final.mp4");
  chips[0].click(); await p.settle();
  const vv = p.d.querySelector("#fBody video");
  assert.ok(vv, "clicking the video chip opens the preview");
  const vq = new URL(vv.getAttribute("src"), "http://x").searchParams;
  assert.strictEqual(vq.get("p"), "ep/rendu/final.mp4");
  assert.ok(vq.getAll("d").includes("/home/dev/repo/instance/show"), "the earlier folder is sent to resolve the relative path");
  p.d.querySelector("#fClose").click();
  chips[1].click(); await p.settle(); await p.settle();
  const call = p.calls.filter(x => x.path.startsWith("/api/term/file")).pop();
  const fq = new URL(call.path, "http://x").searchParams;
  assert.strictEqual(fq.get("p"), "commun/outils/guide.md");
  assert.ok(fq.getAll("d").includes("/home/dev/repo/instance/show"), "the chip carries the folder for its preview");
  assert.ok(p.d.querySelector("#fDlg").open, "clicking the relative chip opens the preview");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a bare file name links to the full path cited earlier in the conversation", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 300, items: [
    { id: "1", role: "tool", tool: "t1", name: "Read", summary: "/home/dev/.claude/rules/avis-nuance.md", input: { file_path: "/home/dev/.claude/rules/avis-nuance.md" } },
    { id: "2", role: "result", tool: "t1", text: "===== /home/dev/.claude/rules/avis-nuance.md =====", error: false },
    { id: "3", role: "assistant", text: "Condenser `avis-nuance.md` en 3 lignes." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const chip = p.d.querySelector(".tchat .cm.a .cfile");
  assert.ok(chip, "the bare backticked file name becomes a chip");
  assert.strictEqual(chip.getAttribute("title"), "~/.claude/rules/avis-nuance.md", "chip points to the full path cited in the conversation");
  chip.click(); await p.settle(); await p.settle();
  const call = p.calls.filter(x => x.path.startsWith("/api/term/file")).pop();
  const fq = new URL(call.path, "http://x").searchParams;
  assert.strictEqual(fq.get("p"), "~/.claude/rules/avis-nuance.md", "preview requests the full path, not the bare name");
  assert.ok(p.d.querySelector("#fDlg").open, "the preview opens");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: multi-image response shows grid below, clickable image chips and hover preview", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.matchMedia = () => ({ matches: true, addEventListener() {} });
  p.w.__chat = { session: "s1", next: 300, items: [
    { id: "1", role: "assistant", text: "Détail dans `/home/dev/proj/prompts.md`.\n- `blender/set.py` -> `assets/cam.png`, `master.png`\n- p01 : `p01-debut.png` -> `p01-fin.png`\n- p02 : `p02-debut.png` -> `p02-fin.png`" }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelector(".cmed"), null, "no image grid is appended below the answer");
  const ichips = [...msg.querySelectorAll(".cfile.k-image")];
  assert.deepStrictEqual(ichips.map(x => x.textContent), ["cam.png", "master.png", "p01-debut.png", "p01-fin.png", "p02-debut.png", "p02-fin.png"]);
  assert.ok(msg.querySelector(".cfile.k-text"), "python file becomes a clickable chip too");
  // Hover preview on an image chip
  ichips[2].dispatchEvent(new p.w.MouseEvent("mouseover", { bubbles: true }));
  await new Promise(r => setTimeout(r, 150));
  const hov = p.d.querySelector("#imgHover");
  assert.ok(hov, "hover popover is created");
  const himg = hov.querySelector("img");
  assert.match(himg.getAttribute("src") || "", /\/api\/term\/media\?.*p=p01-debut\.png/);
  himg.dispatchEvent(new p.w.Event("load"));
  assert.strictEqual(hov.hidden, false, "hover popover shows when image loads");
  ichips[2].dispatchEvent(new p.w.MouseEvent("mouseout", { bubbles: true }));
  assert.strictEqual(hov.hidden, true, "hover popover hides on mouseout");
  // Click preview on an image chip
  ichips[2].click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "clicking an image chip opens the preview dialog");
  assert.match(p.d.querySelector("#fBody img").getAttribute("src"), /p01-debut\.png/);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a markdown image shows, a cited one is an inline chip, and dotfiles are not media", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Voir ![planche](/home/dev/proj/qa/planche-p01.jpg) et `qa/p01.png`, pas `.env.png`." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelector(".cmed"), null, "no media deck is appended below the answer");
  const chips = [...msg.querySelectorAll(".cfile.k-image")];
  assert.deepStrictEqual(chips.slice(0, 2).map(x => [x.querySelector("img")?.alt || x.textContent, x.getAttribute("title")]), [["planche", "/home/dev/proj/qa/planche-p01.jpg"], ["p01.png", "qa/p01.png"]]);
  assert.ok(!/\]\(/.test(msg.textContent), "no raw markdown image/link left in the visible text");
  assert.ok(!p.w.eval('mediaScan("file `.env.png`")').length, "dotfiles like .env.png are not matched as media");
  assert.deepStrictEqual([...p.w.eval('mediaScan("file `./other.png` and `../a.mp4`")')], ["./other.png", "../a.mp4"]);
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: an embedded image shows as a picture, file:// included, and falls back to a chip", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "claude" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Phone:\n\n![Card on a phone](file:///home/dev/shots/2-t%C3%A9l.png)\n\n![again](/home/dev/shots/2-tél.png) ![far](https://evil.example/x.png)\n\nSee [2.png](file:///home/dev/shots/2.png)" }] }; // public-ok: fictive test path
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a"), pics = [...msg.querySelectorAll(".cfile.cimg img")];
  assert.strictEqual(pics.length, 1, "one picture, the same one twice shows once, a remote one never");
  assert.strictEqual(pics[0].getAttribute("alt"), "Card on a phone");
  assert.strictEqual(new URL(pics[0].src, "http://x").searchParams.get("p"), "/home/dev/shots/2-tél.png");
  assert.deepStrictEqual([...msg.querySelectorAll(".cfile:not(.cimg)")].map(x => x.textContent), ["2-tél.png", "2.png"], "a repeat and a cited file stay chips");
  pics[0].dispatchEvent(new p.w.Event("error"));
  assert.strictEqual(msg.querySelector(".cimg"), null);
  assert.strictEqual(msg.querySelector(".cfile").textContent, "2-tél.png", "an unreadable picture leaves its name");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a folder opened on demand lists its media and opens the lightbox", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  const dir = "/home/dev/repos/demo/out";
  p.w.__folders = { [dir]: [{ n: "clip.mp4", k: "video", s: 20 }, { n: "shot.png", k: "image", s: 10 }] };
  p.w.__chat = { session: "s1", next: 200, items: [
    { id: "1", role: "assistant", text: "Dans `~/repos/demo/out` : `clip.mp4` et `shot.png`." }] }; // public-ok: fictive test path
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const msg = p.d.querySelector(".tchat .cm.a");
  assert.strictEqual(msg.querySelector(".cfolder"), null, "no folder panel is appended on its own");
  assert.strictEqual(msg.querySelector(".cmed"), null, "no media deck is appended on its own");
  const folderChip = msg.querySelector(".cfile.k-folder");
  assert.ok(folderChip, "the cited folder is an inline chip");
  folderChip.click(); await p.settle(); await p.settle();
  const box = msg.querySelector(".cfolder");
  assert.ok(box, "clicking the folder chip lists the folder");
  assert.strictEqual(box.querySelectorAll(".cmed figure.mf").length, 2, "its media files are shown");
  box.querySelector("figure.mf a[data-fopen]").click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "the lightbox opens from the folder panel");
  assert.strictEqual(p.d.querySelector("#fCnt").textContent, "1 / 2", "counter lists both files");
  assert.strictEqual(p.d.querySelectorAll("#fStrip .fthumb").length, 2, "filmstrip lists both files");
  p.d.querySelector("#fCmp").click();
  assert.strictEqual(p.d.querySelectorAll("#fBody .fcmp-pane").length, 2, "compare mode renders two panes");
  assert.ok(p.d.querySelector("#fBody .fcmp-pane .fcmp-media video, #fBody .fcmp-pane .fcmp-media img"), "the media loads in the pane");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a subagent's message is a closed card named after its task, not a user bubble", async () => {
  const p = page({ term: [{ id: "t00000001", repo: "demo-user/website", kind: "claude", label: "claude", num: 1, state: "idle", host: "", chat: "claude" }], hash: "#terminals/t00000001", view: "chat" });
  await p.settle();
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "user", text: "Check the page" },
    { id: "2", role: "tool", tool: "tu1", name: "Agent", summary: "Independent check", input: { description: "Independent check" } },
    { id: "3", role: "result", tool: "tu1", agent: "a1b2", text: "launched", error: false },
    { id: "4", role: "assistant", text: "Waiting for the check.", note: false },
    { id: "5", role: "agent", from: "a1b2", name: "general-purpose", report: true, text: "**Partial**: see /x/README.md <b>now</b>" },
    { id: "6", role: "assistant", text: "I fix it.", note: false },
    { id: "7", role: "agent", from: "zz", name: "general-purpose", report: false, text: "**Half** way.\nMore." },
    { id: "8", role: "agent", from: "yy", name: "verifier", report: true, text: "Fine." }] };
  p.w.eval('chatPoll(CM.get("t00000001"))'); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat"), subs = [...c.querySelectorAll(".csub")];
  assert.deepStrictEqual([...c.querySelectorAll(".cm.u")].map(x => x.textContent), ["Check the page"], "only the user's own words are user bubbles");
  assert.deepStrictEqual(subs.map(x => x.querySelector("summary").textContent.trim()),
    ["Subagent report Independent check", "Subagent message Half way.", "Subagent report verifier"], "task, else first line, else the agent's type");
  assert.ok(subs.every(x => !x.open), "closed: the agent sums it up itself");
  assert.match(subs[0].querySelector(".cm.a").textContent, /Partial.*README\.md/);
  assert.ok(!c.querySelector(".fstack"), "a path cited in the report is not an attached file");
  const cb = [...c.querySelectorAll(".cmc")];
  cb[0].click(); assert.strictEqual(p.w.__clip, "Waiting for the check.", "the report starts a new turn: the previous answer is copied alone");
  cb[1].click(); assert.strictEqual(p.w.__clip, "I fix it.", "without the report");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a folder in backticks is a link, with or without its final slash", async () => {
  const p = page(); await p.settle();
  const out = t => p.w.eval("(t=>linkDocs(t,[],new Map(),folderPaths(t)))")(t);
  assert.strictEqual(out("Captures: `/tmp/a/verif/` here"), "Captures: [verif](file:///tmp/a/verif/) here");
  assert.strictEqual(out("Captures: `/tmp/a/verif` here"), "Captures: [verif](file:///tmp/a/verif/) here");
});

test("default settings: no bypass kinds, no machine picker, the run button names Claude", async () => {
  const dom = new JSDOM(fs.readFileSync(path.join(ROOT, "index.html"), "utf8"), { runScripts: "dangerously", url: "http://localhost/",
    beforeParse(w) { w.fetch = () => new Promise(() => {}); w.matchMedia = () => ({ matches: false, addEventListener() {} }); w.EventSource = class { close() {} addEventListener() {} }; } });
  const w = dom.window;
  assert.deepStrictEqual([...w.eval("TKINDS.map(k=>k[0])")], ["shell", "claude-ask", "opencode", "agy", "pi"]);
  assert.match(w.document.querySelector("#iClaude").textContent, /Assign to Claude/);
  assert.strictEqual(w.eval("CFG.remote"), null);
  w.close();
});

test("Pickers: menu opens, mouse pick, keyboard pick, row status picker", async () => {
  const p = page();
  await p.settle(); await p.settle();
  const sort = p.d.querySelector("#sortBy");
  const click = el => el.dispatchEvent(new p.w.MouseEvent("click", { bubbles: true, cancelable: true }));
  click(sort);
  let menu = p.d.querySelector("#pickMenu");
  assert.ok(menu, "the picker menu opens on click");
  const opts = [...menu.querySelectorAll(".popt")];
  assert.deepStrictEqual(opts.map(o => o.textContent.trim()), ["Sort: Recently updated", "Sort: Due date", "Sort: Priority", "Sort: Recently created"]);
  click(opts[1]);
  await p.settle();
  assert.strictEqual(p.d.querySelector("#pickMenu"), null, "menu closes after a pick");
  assert.strictEqual(p.d.querySelector("#res .iss").dataset.i, "1", "picking due date re-sorts the list");
  // keyboard: open with Enter, move down, confirm with Enter
  const s2 = p.d.querySelector("#sortBy");
  s2.focus();
  s2.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  assert.ok(p.d.querySelector("#pickMenu"), "Enter opens the menu");
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  await p.settle();
  assert.strictEqual(p.d.querySelector("#pickMenu"), null, "Enter confirms the option");
  // row status picker: pick In progress on the first issue
  const row = p.d.querySelector('#res .iss[data-i="1"]');
  const stPick = row.querySelector("[data-grp=status]");
  click(stPick);
  const m2 = p.d.querySelector("#pickMenu");
  assert.ok(m2, "row picker opens");
  const prog = [...m2.querySelectorAll(".popt")].find(o => /To review/.test(o.textContent));
  click(prog);
  await new Promise(r => setTimeout(r, 400)); await p.settle();
  assert.ok(p.calls.some(c => c.path === "/api/gh/status" && JSON.parse(c.body).status === "status:to-review"), "status saved on GitHub");
  assert.deepStrictEqual(p.errors, []);
});


test("Pickers inside a modal: the options menu opens inside the dialog", async () => {
  const p = page();
  await p.settle(); await p.settle();
  p.w.eval("openRepoDlg()");
  const dlg = p.d.querySelector("#rDlg");
  assert.ok(dlg.open, "new repository dialog opens");
  const pick = dlg.querySelector('[data-pick="rVis"]');
  const click = el => el.dispatchEvent(new p.w.MouseEvent("click", { bubbles: true, cancelable: true }));
  click(pick);
  const menu = p.d.querySelector("#pickMenu");
  assert.ok(menu, "the picker menu opens");
  assert.strictEqual(menu.parentElement, dlg, "the menu lives in the dialog, above the top-layer modal");
  const pub = [...menu.querySelectorAll(".popt")].find(o => /Public/.test(o.textContent));
  click(pub);
  await p.settle();
  assert.strictEqual(pick.value, "", "choosing Public updates the picker");
  assert.strictEqual(p.d.querySelector("#pickMenu"), null, "menu closes after a pick");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat files: attachments in a message, document cards, preview dialog, sending a file", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "claude-ask", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: true }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "user", text: "lis /home/dev/docs/plan.md et regarde la capture", images: ["/home/dev/.local/share/agentdesk/term-images/20261228-145955-ab12-shot.png"] },
    { id: "2", role: "assistant", text: "Rendu pret : `/home/dev/out/rapport.pdf` et `/home/dev/out/notes.md`." },
    { id: "3", role: "tool", tool: "r1", name: "Read", summary: "/home/dev/tool.py", input: { file_path: "/home/dev/tool.py", start_line: 1, end_line: 2 } },
    { id: "4", role: "result", tool: "r1", text: "x", error: false }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const c = p.d.querySelector(".tchat");
  const u = c.querySelector(".cm.u .bub");
  assert.ok(u.querySelector(".bimgs img"), "image attachment stays a thumbnail");
  assert.strictEqual(u.querySelector(".fcard.k-markdown .fnm").textContent, "plan.md", "document attached through the message text");
  assert.ok(!u.textContent.includes("/home/dev/docs/plan.md"), "path removed from the message text");
  const a = c.querySelector(".cm.a");
  const refs = [...a.querySelectorAll(".cfile")];
  assert.deepStrictEqual(refs.map(x => x.textContent), ["rapport.pdf", "notes.md"], "documents cited by the agent become clickable file links");
  assert.ok(!a.textContent.includes("/home/dev/out/rapport.pdf"), "raw path hidden behind the file link");
  // PDF preview: inline iframe through /api/term/file
  refs[0].click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "the preview dialog opens");
  assert.match(p.d.querySelector("#fBody .fpdf").getAttribute("src"), /\/api\/term\/file\?id=t00000001&p=(%2Fhome%2Fdev%2Fout%2Frapport\.pdf|~%2Fout%2Frapport\.pdf)/);
  p.d.querySelector("#fClose").click();
  assert.ok(!p.d.querySelector("#fDlg").open);
  // Markdown preview: rendered, not raw
  refs[1].click(); await p.settle(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open);
  assert.match(p.d.querySelector("#fBody .fmd").textContent, /Plan/);
  assert.ok(!/^# Plan/.test(p.d.querySelector("#fBody").textContent), "markdown is rendered");
  p.d.querySelector("#fDlg").close();
  // Composer: attach a PDF, send it with a message
  p.w.eval('(()=>{const c=CM.get("t00000001");cimgAdd(c,new File(["%PDF-1.4"],"rapport.pdf",{type:"application/pdf"}))})()');
  await p.settle(); await p.settle();
  const chip = c.querySelector(".cimgs .citem");
  assert.ok(chip && /rapport\.pdf/.test(chip.textContent) && /PDF/.test(chip.textContent), "attachment chip with name and type");
  // Read tool card: its file path opens the preview too
  const fpath = c.querySelector(".act .fp[data-fp]");
  assert.ok(fpath, "tool file path is clickable");
  fpath.click(); await p.settle(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open);
  assert.match(p.d.querySelector("#fBody pre")?.textContent || "", /print\(1\)/);
  p.d.querySelector("#fDlg").close();
  assert.ok(p.calls.some(x => x.path === "/api/term/upload" && x.body && true), "uploaded through /api/term/upload");
  c.querySelector("textarea").value = "voici le rapport";
  c.querySelector("textarea").dispatchEvent(new p.w.Event("input"));
  c.querySelector("form").dispatchEvent(new p.w.Event("submit", { cancelable: true })); await p.settle(); await p.settle();
  const sent = JSON.parse(p.calls.filter(x => x.path === "/api/term/say").pop().body);
  assert.match(sent.text, /voici le rapport/);
  assert.strictEqual(sent.images.length, 1);
  assert.match(sent.images[0], /-rapport\.pdf$/);
  assert.ok(c.querySelector(".cm.u.pend .fcard.k-pdf"), "pending bubble shows the file card");
  assert.deepStrictEqual(p.errors, []);
});

test("Chat: a cited HTML page previews as the rendered page, not its source", async () => {
  const p = page({ hash: "#terminals", term: [{ id: "t00000001", repo: "~/repos", kind: "shell", created: 1792280000, state: "", t: 0, msg: "", unseen: false, chat: "opencode" }] });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__chat = { session: "s1", next: 120, items: [
    { id: "1", role: "assistant", text: "Le prototype marche : `index.html`." }] };
  p.d.querySelector('#tbar [data-tview="chat"]').click(); await p.settle(); await p.settle();
  const chip = p.d.querySelector(".tchat .cm.a .cfile");
  assert.ok(chip, "the HTML file is a clickable chip");
  assert.ok(chip.classList.contains("k-html"), "HTML has its own preview kind");
  chip.click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").open, "the preview dialog opens");
  const frame = p.d.querySelector("#fBody iframe.fhtml");
  assert.ok(frame, "the preview is an iframe, not a source code block");
  const src = frame.getAttribute("src");
  assert.match(src, /^\/api\/term\/page\/[A-Za-z0-9_-]+\/$/, "the iframe loads the sandboxed page route");
  const tok = src.split("/")[4];
  const info = JSON.parse(Buffer.from(tok.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8"));
  assert.deepStrictEqual(info, { i: "t00000001", p: "index.html", d: [] }, "the token points to the cited page");
  assert.strictEqual(frame.getAttribute("sandbox"), "allow-scripts", "page scripts run without dashboard access");
  assert.strictEqual(p.d.querySelector("#fBody pre"), null, "no source code block");
  assert.ok(!p.calls.some(c => c.path.startsWith("/api/term/file")), "no fetch of the page source");
  assert.match(p.d.querySelector("#fOpen").getAttribute("href"), /^\/api\/term\/page\//, "Open in a new tab loads the page too");
  // Full screen toggle from the header button and the F shortcut, restored when the dialog closes
  const fsBtn = p.d.querySelector("#fFs");
  assert.ok(fsBtn.querySelector("svg.i"), "the full screen button carries an icon");
  fsBtn.click(); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").classList.contains("fs"), "the preview expands to full screen");
  assert.strictEqual(fsBtn.getAttribute("aria-pressed"), "true");
  assert.match(fsBtn.getAttribute("title"), /Exit full screen/);
  fsBtn.click(); await p.settle();
  assert.ok(!p.d.querySelector("#fDlg").classList.contains("fs"), "a second click leaves full screen");
  p.d.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "f", bubbles: true })); await p.settle();
  assert.ok(p.d.querySelector("#fDlg").classList.contains("fs"), "F enters full screen");
  p.d.querySelector("#fDlg").close();
  assert.ok(!p.d.querySelector("#fDlg").classList.contains("fs"), "closing the preview leaves full screen");
  assert.strictEqual(fsBtn.getAttribute("aria-pressed"), "false");
  assert.deepStrictEqual(p.errors, []);
});

test("Project files: preview dialog for Markdown, PDF, images, office documents and archives", async () => {
  const p = page({ hash: "#demo-user/tool" });
  await p.settle(); await p.settle();
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/marked/marked.umd.js"), "utf8"));
  p.w.eval(fs.readFileSync(path.join(ROOT, "vendor/dompurify/purify.min.js"), "utf8"));
  p.w.__files = [{ name: "plan.md", size: 123, mtime: 1 }, { name: "rapport.pdf", size: 2048, mtime: 1 },
    { name: "shot.png", size: 100, mtime: 1 }, { name: "index.html", size: 900, mtime: 1 }, { name: "notes.docx", size: 300, mtime: 1 },
    { name: "budget.xlsx", size: 400, mtime: 1 }, { name: "bundle.zip", size: 500, mtime: 1 },
    { name: "bin.dat", size: 10, mtime: 1 }];
  p.w.eval("files.key=null;render()");
  await p.settle(); await p.settle();
  const fl = p.d.querySelector("#fl"), dlg = p.d.querySelector("#fDlg");
  const link = n => [...fl.querySelectorAll("[data-pf]")].find(a => a.dataset.pfn === n);
  assert.ok(link("plan.md"), "file card rendered");
  assert.ok(link("notes.docx").querySelector(".ic.k-word svg"), "office files show their kind icon");
  // Markdown preview: rendered, not raw, with a project download link
  link("plan.md").click(); await p.settle(); await p.settle();
  assert.ok(dlg.open, "the preview dialog opens");
  assert.match(dlg.querySelector("#fBody .fmd").textContent, /Hello/);
  assert.ok(!/^# Hello/.test(dlg.querySelector("#fBody").textContent), "markdown is rendered");
  assert.match(dlg.querySelector("#fDl").getAttribute("href"), /\/api\/files\/demo-user__tool\/plan\.md\?dl=1/);
  dlg.close();
  // PDF: iframe through the project file URL, not the terminal endpoint
  link("rapport.pdf").click(); await p.settle();
  assert.match(dlg.querySelector("#fBody .fpdf").getAttribute("src"), /^\/api\/files\/demo-user__tool\/rapport\.pdf#view=FitH$/);
  dlg.close();
  // Image: viewer dialog
  link("shot.png").click(); await p.settle(); await p.settle();
  assert.match(dlg.querySelector("#fBody img").getAttribute("src"), /\/api\/files\/demo-user__tool\/shot\.png$/);
  dlg.close();
  // HTML page: sandboxed iframe of the page, not the source
  link("index.html").click(); await p.settle();
  const hframe = dlg.querySelector("#fBody iframe.fhtml");
  assert.ok(hframe, "project HTML previews as a page");
  assert.strictEqual(hframe.getAttribute("src"), "/api/files/demo-user__tool/index.html?preview=1");
  assert.strictEqual(hframe.getAttribute("sandbox"), "allow-scripts");
  assert.strictEqual(dlg.querySelector("#fBody pre"), null, "no source code block");
  dlg.close();
  // Word document converted server-side to Markdown
  link("notes.docx").click(); await p.settle(); await p.settle();
  assert.match(dlg.querySelector("#fBody .fmd").textContent, /Doc/);
  assert.ok(p.calls.some(c => c.path.startsWith("/api/file-preview?") && c.path.includes("pid=demo-user__tool") && c.path.includes("name=notes.docx")));
  dlg.close();
  // Spreadsheet as tables
  link("budget.xlsx").click(); await p.settle(); await p.settle();
  assert.match(dlg.querySelector("#fBody table").textContent, /1.*2/);
  dlg.close();
  // Archive entries
  link("bundle.zip").click(); await p.settle(); await p.settle();
  assert.match(dlg.querySelector("#fBody .farchive").textContent, /a\.txt/);
  dlg.close();
  // Unknown binary: download fallback
  link("bin.dat").click(); await p.settle(); await p.settle();
  assert.ok(dlg.querySelector("#fBody .fempty"));
  assert.deepStrictEqual(p.errors, []);
});

test("Sidebar usage: a block for each provider with reset countdowns under each week curve", async () => {
  const p = page({});
  await p.settle();
  const cu = p.d.querySelector("#cu");
  const prov = k => cu.querySelector(`.cu[data-prov="${k}"]`);
  assert.equal(cu.querySelectorAll(".cu").length, 5, "five provider blocks");
  assert.equal(cu.querySelectorAll(".cu .cu-logo path[d]").length, 5, "each with its logo");
  // Antigravity: week bar with daily cap marker and reset time, then 5h bar
  const agy = prov("antigravity");
  const h5 = agy.querySelector(".cu-h5");
  assert.ok(h5, "5h row is rendered");
  assert.match(h5.textContent, /5h/);
  assert.match(h5.textContent, /100%/);
  assert.match(h5.textContent, /1h 17m/);
  const bars = agy.querySelectorAll(".cu-bar");
  assert.equal(bars.length, 2, "week bar then 5h bar");
  assert.ok(bars[1].classList.contains("b5") && bars[1].classList.contains("crit"), "5h bar is red at 100%");
  const agyH = agy.querySelector(".cu-h");
  assert.ok(agyH && !agyH.classList.contains("cu-h5"));
  assert.match(agyH.textContent, /49%/, "weekly percent");
  assert.match(agyH.textContent, /14%/, "today's cap");
  assert.match(agy.querySelector(".cu-rst").textContent, /Sat 10:00/, "weekly reset time");
  const label = x => x.getAttribute("aria-label");
  assert.ok(label(agy).includes("5h: 100% used"), "the spoken label keeps the full reading");
  assert.equal(agy.title, "Antigravity: set the renewal date in Settings");
  // Claude: week bar with reset time, then 5h bar
  const cl = prov("claude");
  assert.match(cl.querySelector(".cu-h").textContent, /31%/);
  assert.match(cl.querySelector(".cu-rst").textContent, /Wed 10:00/);
  assert.equal(cl.querySelectorAll(".cu-bar").length, 2);
  assert.match(cl.querySelector(".cu-h5").textContent, /12%/);
  assert.match(cl.querySelector(".cu-h5").textContent, /3h 30m/);
  // OpenCode: week bar with reset time, then 5h bar (monthly stays in the tooltip)
  const oc = prov("opencode");
  assert.match(oc.querySelector(".cu-h").textContent, /66%/);
  assert.match(oc.querySelector(".cu-rst").textContent, /Mon 10:00/);
  assert.equal(oc.querySelectorAll(".cu-bar").length, 2, "week bar then 5h bar");
  assert.equal(oc.querySelectorAll(".cu-h5").length, 1);
  assert.match(oc.querySelector(".cu-h5").textContent, /5h/);
  assert.equal(oc.title, "OpenCode Go renews around 16 Nov 2026 (in 30 days), if billed monthly\nMonth: 42% used", "tooltip: what the block does not show");
  // Codex on a plan with a monthly quota only: a date rather than a weekday
  const cx = prov("codex");
  assert.match(cx.querySelector(".cu-h").textContent, /5%/);
  assert.match(cx.querySelector(".cu-rst").textContent, /7 Nov/);
  assert.equal(cx.querySelectorAll(".cu-bar").length, 1);
  assert.ok(label(cx).includes("5% of the month used"));
  assert.equal(cx.title, "ChatGPT Go ends on 2 Dec 2026 (in 46 days)");
  assert.ok(prov("grok").title.includes("not signed in"));
});

test("Sidebar usage: each provider hidden and shown from Settings", async () => {
  const p = page({ data: { rev: 1, ui: { usageOff: { grok: true } }, notes: {} } });
  await p.settle();
  const shown = () => [...p.d.querySelectorAll("#cu .cu")].map(x => x.dataset.prov).join();
  const reads = () => p.calls.filter(c => c.path.startsWith("/api/claude-usage")).map(c => c.path);
  assert.equal(shown(), "antigravity,claude,opencode,codex");
  assert.deepStrictEqual([...new Set(reads())], ["antigravity", "claude", "opencode", "codex"].map(k => "/api/claude-usage?only=" + k), "one request per plan shown");
  p.d.querySelector("#setBtn").click(); await p.settle();
  const box = k => p.d.querySelector(`#sDlg [data-usg="${k}"]`), state = k => p.d.querySelector(`#sDlg [data-usgst="${k}"]`).textContent;
  const set = async (k, v) => { box(k).checked = v; box(k).dispatchEvent(new p.w.Event("change", { bubbles: true })); await p.settle() };
  assert.equal(p.d.querySelectorAll("#sDlg [data-usg]").length, 5);
  assert.deepStrictEqual([box("codex").checked, state("codex"), box("grok").checked, state("grok")], [true, "5% of the month", false, ""]);
  await set("claude", false);
  assert.equal(shown(), "antigravity,opencode,codex");
  await until(() => p.server().ui.usageOff.claude === true);
  await set("grok", true);
  assert.equal(shown(), "antigravity,opencode,codex,grok");
  assert.match(state("grok"), /not signed in/);
  await until(() => !("grok" in p.server().ui.usageOff));
  for (const k of ["antigravity", "opencode", "codex", "grok"]) await set(k, false);
  assert.strictEqual(p.d.querySelector("#cu").hidden, true, "nothing left to show");
  const n = reads().length;
  await set("codex", true);
  assert.equal(shown(), "codex");
  assert.ok(reads().slice(n).includes("/api/claude-usage?only=codex"));
  assert.deepStrictEqual(p.errors, []);
});

test("Sidebar usage: a click on the plan shown opens the hidden ones below it, another closes them", async () => {
  const p = page({ data: { rev: 1, ui: { usageOff: { antigravity: true, opencode: true, codex: true, grok: true } }, notes: {} } });
  await p.settle();
  const cu = k => p.d.querySelector(`#cu .cu[data-prov="${k}"]`), shown = () => [...p.d.querySelectorAll("#cu .cu")].map(x => x.dataset.prov).join();
  const reads = () => p.calls.filter(c => c.path.startsWith("/api/claude-usage")).map(c => c.path);
  assert.equal(shown(), "claude");
  assert.match(cu("claude").getAttribute("aria-label"), /Click to show the other plans/);
  assert.equal(cu("claude").getAttribute("aria-expanded"), "false");
  await until(() => reads().some(x => x.endsWith("only=grok")));
  await p.settle();
  assert.equal(shown(), "claude", "the others are read ahead without showing");
  const n = reads().length;
  cu("claude").focus(); cu("claude").click();
  assert.equal(shown(), "claude,antigravity,opencode,codex,grok", "opened right away, the plan picked stays first");
  assert.match(cu("codex").textContent, /5%/, "already filled, no wait");
  assert.equal(p.d.activeElement, cu("claude"), "keyboard focus kept");
  await p.settle();
  assert.deepStrictEqual(reads().slice(n), ["claude", "antigravity", "opencode", "codex", "grok"].map(k => "/api/claude-usage?only=" + k));
  assert.equal(cu("claude").getAttribute("aria-expanded"), "true");
  cu("codex").click(); await p.settle();
  assert.equal(shown(), "claude");
  assert.equal(reads().length, n + 5, "closing reads nothing");
  assert.deepStrictEqual(Object.keys(p.server().ui.usageOff), ["antigravity", "opencode", "codex", "grok"], "choice in Settings untouched");
  assert.deepStrictEqual(p.errors, []);
});

test("Sidebar usage: the renewal date set in Settings shows in the tooltip and comes back every month", async () => {
  const p = page({ data: { rev: 1, ui: { usageRenew: { antigravity: "2026-08-31" } }, notes: {} } });
  await p.settle();
  const tip = k => p.d.querySelector(`#cu .cu[data-prov="${k}"]`).title;
  assert.equal(tip("antigravity"), "Antigravity renews on 31 Oct 2026 (in 14 days)", "a past date moves to the next month that is due");
  p.d.querySelector("#setBtn").click(); await p.settle();
  const inp = k => p.d.querySelector(`#sDlg [data-usgr="${k}"]`), set = (k, v) => { inp(k).value = v; inp(k).dispatchEvent(new p.w.Event("change", { bubbles: true })) };
  assert.equal(inp("antigravity").value, "2026-08-31");
  assert.ok(!inp("codex") && !inp("grok"), "not asked when the provider gives it");
  set("claude", "2026-10-17");
  assert.equal(tip("claude"), "Claude renews on 17 Oct 2026 (today)");
  set("opencode", "2026-11-20");
  assert.match(tip("opencode"), /^OpenCode Go renews on 20 Nov 2026 \(in 34 days\)\n/, "the date set wins over the estimate");
  await until(() => p.server().ui.usageRenew?.claude === "2026-10-17");
  set("claude", "");
  assert.equal(tip("claude"), "Claude: set the renewal date in Settings");
  await until(() => !("claude" in p.server().ui.usageRenew));
  assert.deepStrictEqual(p.errors, []);
});

test("Sidebar usage: with every plan shown a click refreshes", async () => {
  const p = page({});
  await p.settle();
  const b = p.d.querySelector('#cu .cu[data-prov="claude"]');
  assert.match(b.getAttribute("aria-label"), /Click to refresh/);
  assert.ok(!b.hasAttribute("aria-expanded"));
  b.click(); await p.settle();
  assert.match(p.calls.filter(c => c.path.startsWith("/api/claude-usage")).pop().path, /fresh=1$/);
  assert.equal(p.d.querySelectorAll("#cu .cu").length, 5);
});

test("Sidebar usage: hidden from Settings, shown again when checked", async () => {
  const p = page({});
  await p.settle();
  const cu = () => p.d.querySelector("#cu");
  assert.strictEqual(cu().hidden, false);
  p.d.querySelector("#setBtn").click(); await p.settle();
  const cb = p.d.querySelector("#sDlg #setUsage");
  assert.ok(cb, "Plan usage checkbox in Display settings");
  assert.strictEqual(cb.checked, true);
  cb.checked = false; cb.dispatchEvent(new p.w.Event("change", { bubbles: true }));
  await p.settle();
  await until(() => p.server().ui.usage === false);
  assert.strictEqual(cu().hidden, true, "usage block hidden right away");
  p.d.querySelector("#sDlg [data-close]").click(); await p.settle();
  p.d.querySelector("#setBtn").click(); await p.settle();
  const cb2 = p.d.querySelector("#sDlg #setUsage");
  assert.strictEqual(cb2.checked, false, "choice kept");
  cb2.checked = true; cb2.dispatchEvent(new p.w.Event("change", { bubbles: true }));
  await p.settle();
  await until(() => p.server().ui.usage === true);
  assert.strictEqual(cu().hidden, false, "usage block shown again");
  assert.equal(cu().querySelectorAll(".cu").length, 5);
});
