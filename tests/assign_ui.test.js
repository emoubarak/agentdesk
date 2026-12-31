// Issue #19 UI: split "Assign to agent" button (main = Auto, chevron = harness/model/effort picker
// whose options follow the harness), last choice remembered per repo, label shown on issue/terminal.
// The code is read from index.html and run on stub elements: no dependency to install.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const slice = (start, end) => {
  const from = html.indexOf(start), to = html.indexOf(end, from);
  assert.ok(from > 0 && to > from, "index.html has: " + start);
  return html.slice(from, to);
};
const tick = () => new Promise(r => setImmediate(r));
const REPO = "demo-user/tool";
const MODELS = {
  agyModels: ["gemini-4-hydrogen-medium", "gemini-4-carbon-low"],
  opencodeModels: { "opencode-go": ["muse-ember-1.1"] },
  claudeModels: ["sonnet", "opus", "haiku"],
};

// just enough of an element; a <select> keeps only a value that is one of its options
function el() {
  let inner = "", value = "", options = [];
  return {
    hidden: false, disabled: false, open: false, dataset: {}, style: {}, attrs: {},
    setAttribute(k, v) { this.attrs[k] = v },
    close() { this.open = false },
    get options() { return options.map(v => ({ value: v })) },
    get innerHTML() { return inner },
    set innerHTML(h) { inner = h; options = [...h.matchAll(/<option value="([^"]*)"/g)].map(m => m[1]); value = options[0] ?? "" },
    get value() { return value },
    set value(v) { value = options.includes(v) ? v : "" },
  };
}

function page({ db = { ui: {} }, models = async () => MODELS } = {}) {
  const src = slice("async function localAct(b,extra){", "function renderPush(){") + "\n" +
    slice("const ASSIGN_H=", '$("#iCancel").onclick');
  const els = {}, sent = [];
  const $ = q => els[q] ||= el();
  $("#iAssignBox").hidden = true;
  const tpost = async (a, body) => {
    sent.push(body);
    const x = typeof body.assign === "object" ? body.assign : { harness: "agy", model: "", effort: "medium" };
    return { id: "t000000ff", kind: "claude-ask", ...x, label: [x.harness, x.model, x.effort].filter(Boolean).join(" ") };
  };
  const api = new Function("$", "db", "editI", "esc", "save", "fetch", "CFG", "tpost", "askNotif", "tClaimNew", "openTerm", "toast",
    "let TS=[];\n" + src + "\nreturn {fillAssignPick,sessions:()=>TS}")(
    $, db, { repo: REPO, n: 1 }, s => String(s), () => {}, async () => ({ json: models }),
    { agent: "claude-ask" }, tpost, () => {}, new Set(), () => {}, m => assert.fail(m));
  api.fillAssignPick(); // what opening the issue does
  const values = id => $(id).options.map(o => o.value);
  const choose = h => { $("#iAsH").value = h; $("#iAsH").onchange() };
  return { ...api, $, db, sent, values, choose };
}

test("the issue has a split button and a picker that starts closed", () => {
  assert.match(html, /id="iClaude"[^>]*>.*?<\/button><button[^>]*id="iClaudePick"/);
  assert.match(html, /id="iAssignBox"[^>]*hidden/);
});

test("picker options follow the harness, Auto first", async () => {
  const p = page();
  p.$("#iClaudePick").onclick(); await tick();
  assert.equal(p.$("#iAssignBox").hidden, false, "the chevron opens the picker");
  assert.equal(p.values("#iAsH")[0], "auto");
  p.choose("agy");
  assert.ok(p.values("#iAsM").includes("gemini-4-carbon-low"));
  p.choose("claude");
  assert.ok(p.values("#iAsM").includes("opus"));
  assert.ok(!p.values("#iAsM").includes("gemini-4-carbon-low"));
  assert.ok(p.values("#iAsT").includes("max"));
  p.choose("opencode");
  assert.deepEqual(p.values("#iAsM"), ["opencode-go/muse-ember-1.1"]);
  assert.ok(!p.values("#iAsT").includes("xhigh"));
});

test("picked agent is sent, remembered per repo and shown on the terminal; main click is Auto", async () => {
  const p = page();
  p.$("#iClaudePick").onclick(); await tick();
  p.choose("claude"); p.$("#iAsM").value = "opus"; p.$("#iAsT").value = "max";
  p.$("#iAsGo").onclick(); await tick();
  assert.deepEqual(p.sent[0], { repo: REPO, kind: "claude-ask", n: 1, assign: { harness: "claude", model: "opus", effort: "max" } });
  assert.equal(p.db.ui.assign[REPO].label, "claude opus max");
  assert.equal(p.sessions()[0].assign, "claude opus max");

  const q = page({ db: p.db });
  assert.deepEqual(["#iAsH", "#iAsM", "#iAsT"].map(id => q.$(id).value), ["claude", "opus", "max"]);
  q.$("#iClaude").onclick(); await tick();
  assert.equal(q.sent[0].assign, "auto");
  assert.equal(q.db.ui.assign[REPO].harness, "auto");
});

test("a choice made while the model lists load is kept", async () => {
  let answer;
  const db = { ui: { assign: { [REPO]: { harness: "claude", model: "opus", effort: "max" } } } };
  const p = page({ db, models: () => new Promise(r => { answer = r }) });
  p.$("#iClaudePick").onclick(); await tick();
  p.choose("agy");
  answer(MODELS); await tick();
  assert.equal(p.$("#iAsH").value, "agy");
});

test("the issue and the terminal show the assigned agent", () => {
  const info = el();
  new Function("$", "db", "i", "repo", "ago", slice("const asLbl=", '$("#iCloseBox")'))(
    () => info, { ui: { assignLevels: { [REPO + "#1"]: { label: "claude opus max" } } } },
    { n: 1, author: "me" }, REPO, () => "today");
  assert.match(info.textContent, /claude opus max/);
  const termText = new Function("tstate", "tWho", "RL", "RID", "kindName", "ago",
    slice("function termText(s){", "const updateTitle=") + "\nreturn termText")(
    s => s.state, () => "Claude", "Laptop", "laptop", () => "Claude", () => "now");
  assert.match(termText({ state: "busy", kind: "claude", assign: "claude opus max" }), /claude opus max/);
});
