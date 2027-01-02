"use strict";
// The "Assign to agent" split button in the issue dialog: its layout, the picker and what is shown while an agent runs.
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const ROOT = path.join(__dirname, "..");
const HTML = fs.readFileSync(path.join(ROOT, "index.html"), "utf8").replace("/*CFG*/{}", JSON.stringify({ agent: "claude-ask" }));
const GH = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "gh.json"), "utf8"));
const CHAIN = { chain: "", writable: true, claudeModels: ["sonnet", "opus"], agyModels: ["gemini-x-low", "gemini-x-medium"],
  opencodeModels: { "opencode-go": ["muse"] } };
const RUNNING = { id: "t00000001", repo: "demo-user/tool", kind: "claude-ask", label: "claude", name: "#1 Claude opus max", num: 1,
  state: "busy", host: "", created: Date.now() / 1000, t: 0, msg: "", unseen: false };

function page() {
  const errors = [], posts = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message));
  vc.on("error", e => errors.push(String(e)));
  let server = { rev: 1, ui: { hide: { owners: [], repos: [] } }, notes: {} };
  const dom = new JSDOM(HTML, {
    url: "http://127.0.0.1:8421/#demo-user/tool", runScripts: "dangerously", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.matchMedia = q => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
      w.HTMLDialogElement.prototype.showModal = function () { this.open = true };
      w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event("close")) };
      w.EventSource = class { close() {} addEventListener() {} };
      w.marked = { parse: t => "<p>" + t + "</p>" };
      w.DOMPurify = { sanitize: x => x, addHook() {} };
      w.ResizeObserver = class { observe() {} };
      w.scrollTo = () => {};
      w.fetch = async (u, o = {}) => {
        const url = new URL(u, "http://127.0.0.1:8421/"), m = (o.method || "GET").toUpperCase();
        const res = (status, body) => ({ ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(body)) });
        if (url.pathname === "/api/data") {
          if (m === "GET") return res(200, server);
          server = { ...JSON.parse(o.body), rev: server.rev + 1 };
          return res(200, { rev: server.rev });
        }
        if (url.pathname === "/api/gh") return res(200, GH);
        if (url.pathname === "/api/term") return res(200, { sessions: [RUNNING], https: "" });
        if (url.pathname === "/api/agent-chain") return res(200, CHAIN);
        if (url.pathname === "/api/agents") return res(200, { instances: [], links: {} });
        if (url.pathname === "/api/term/new") {
          posts.push(JSON.parse(o.body));
          return res(409, { message: "test: no terminal is opened" });
        }
        return res(404, {});
      };
    },
  });
  const w = dom.window, d = w.document;
  const settle = () => new Promise(r => setTimeout(r, 450));
  const click = el => el.dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
  const items = () => [...d.querySelectorAll("#pickMenu .popt")];
  const options = id => {
    click(d.querySelector("#" + id));
    const l = items().map(o => o.textContent.trim());
    click(d.querySelector("#" + id));
    return l;
  };
  const choose = (id, label) => {
    click(d.querySelector("#" + id));
    click(items().find(o => o.textContent.trim() === label));
  };
  const shown = id => d.querySelector(`#${id} .pv`)?.textContent;
  const open = async (repo, n) => { w.eval(`openIssue("${repo}",findIssue("${repo}",${n}))`); await settle(); };
  return { w, d, errors, posts, settle, click, options, choose, shown, open, server: () => server };
}

test("Assign to agent: split button, a picker that follows the harness, last choice per repository", async t => {
  const p = page();
  t.after(() => p.w.close());
  await p.settle(); await p.settle();
  await p.open("demo-user/tool", 1);
  const main = p.d.querySelector("#iClaude"), chevron = p.d.querySelector("#iPick"), row = p.d.querySelector("#iPickRow");
  assert.ok(chevron && !main.hidden && !chevron.hidden, "main button and chevron");

  // no style rule gives the wrapper of the two buttons a width of its own (a class shared with the 1px divider would)
  const wrap = main.parentElement;
  const css = p.d.querySelector("style").textContent.replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter(([, sel]) => { try { return wrap.matches(sel.trim()) } catch { return false } });
  assert.ok(rules.some(([, sel]) => sel.trim() === ".dbtns"), "the style sheet was read");
  assert.deepStrictEqual(rules.filter(([, , body]) => /(^|;)\s*width\s*:/.test(body)).map(r => r[0].trim()), []);

  assert.strictEqual(p.d.querySelector("#iRun").textContent, "Assigned: Claude opus max. Claude is working…");

  assert.ok(row.hidden, "picker closed at first");
  p.click(chevron); await p.settle();
  assert.ok(!row.hidden);
  assert.deepStrictEqual(p.options("iPkH"), ["Auto", "Claude", "Antigravity", "OpenCode"]);
  assert.strictEqual(p.shown("iPkH"), "Auto");
  assert.strictEqual(p.d.querySelector("#iPkM"), null, "nothing else to choose with Auto");

  p.choose("iPkH", "Claude");
  assert.deepStrictEqual(p.options("iPkM"), ["Default model", "sonnet", "opus"]);
  p.choose("iPkM", "opus");
  p.choose("iPkT", "Max");
  await p.settle();
  assert.deepStrictEqual(p.server().ui.assignPick, { "demo-user/tool": { h: "claude", m: "opus", t: "max" } });

  p.click(p.d.querySelector("#iCancel"));
  await p.open("Acme-Agency/site", 7);
  assert.ok(p.d.querySelector("#iRun").hidden, "nothing runs on that issue");
  p.click(chevron); await p.settle();
  assert.strictEqual(p.shown("iPkH"), "Auto", "another repository has its own choice");
  p.choose("iPkH", "OpenCode");
  assert.deepStrictEqual(p.options("iPkM"), ["Default model", "opencode-go/muse"]);
  assert.strictEqual(p.d.querySelector("#iPkT"), null, "no OpenCode effort without a model");
  p.choose("iPkM", "opencode-go/muse");
  assert.ok(p.d.querySelector("#iPkT"));
  p.choose("iPkH", "Antigravity");
  assert.deepStrictEqual(p.options("iPkM"), ["Default model", "gemini-x"]);

  p.click(p.d.querySelector("#iCancel"));
  await p.open("demo-user/tool", 1);
  p.click(chevron); await p.settle();
  assert.deepStrictEqual([p.shown("iPkH"), p.shown("iPkM"), p.shown("iPkT")], ["Claude", "opus", "Max"]);
  p.click(p.d.querySelector("#iPickGo")); await p.settle();
  p.click(main); await p.settle();
  assert.deepStrictEqual(p.posts.map(x => [x.repo, x.n, x.assign]),
    [["demo-user/tool", 1, "claude:opus:max"], ["demo-user/tool", 1, "auto"]]);
  assert.deepStrictEqual(p.errors, []);
});
