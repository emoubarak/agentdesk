// Linear-pace tick on every weekly usage bar (Antigravity, Claude, OpenCode).
// The helpers are read from index.html so the test checks the shipped code.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const from = html.indexOf("const cuLeft=");
const to = html.indexOf("function cuPaint(");
assert.ok(from > 0 && to > from, "usage helpers are in index.html");
const cuProv = new Function("esc", "cuHint", "db", html.slice(from, to) + "\nreturn cuProv;")(s => String(s), s => s, { ui: {} });

const DAY = 864e5;
const fmt = n => Math.round(n) + "%";
const PROVS = ["antigravity", "claude", "opencode"];

// A weekly bar whose period ends `left` ms from now (so `elapsed` = 7 days - left).
const week = (k, used, left) => cuProv(k, k, {
  limits: [{ kind: "weekly_all", group: "weekly", percent: used, resets_at: new Date(Date.now() + left).toISOString() }],
}, fmt);

test("every weekly bar gets the linear-pace tick and today's cap", () => {
  // 3.5 days elapsed: day 4 of 7, cap 400/7 = 57%
  for (const k of PROVS) {
    const h = week(k, 40, 3.5 * DAY);
    assert.match(h, /<s style="left:57\.14[0-9]*%"><\/s>/, k + ": tick at the pace");
    assert.match(h, /<em>\/ 57%<\/em>/, k + ": cap in the header");
    assert.match(h, /Today's limit \(day 4\/7\): 57%/, k + ": cap in the tooltip");
  }
});

test("the tick moves with the elapsed time of the period", () => {
  // 0.5 day elapsed: day 1 of 7, cap 100/7 = 14%
  for (const k of PROVS) {
    const h = week(k, 10, 6.5 * DAY);
    assert.match(h, /<s style="left:14\.28[0-9]*%"><\/s>/, k + ": tick follows time");
    assert.match(h, /Today's limit \(day 1\/7\): 14%/, k + ": day in the tooltip");
  }
});

test("the tick is hidden on the last day of the period", () => {
  for (const k of PROVS) {
    const h = week(k, 10, 0.5 * DAY);
    assert.ok(!h.includes("<s "), k + ": no tick once the period is over");
  }
});

test("bar is amber (over) above the pace and plain below it", () => {
  for (const k of PROVS) {
    assert.match(week(k, 70, 3.5 * DAY), /class="cu over"/, k + ": over above the pace");
    assert.match(week(k, 50, 3.5 * DAY), /class="cu"/, k + ": plain below the pace");
  }
});

test("red (crit) wins over amber at 90% and above", () => {
  for (const k of PROVS) {
    const h = week(k, 95, 3.5 * DAY);
    assert.match(h, /class="cu crit"/, k + ": crit at 90%+");
    assert.ok(!/class="cu[^"]*over/.test(h), k + ": crit is not also over");
  }
});

test("a monthly quota (Codex Go) paces over its own length, not 7 days", () => {
  const month = (left, days) => cuProv("codex", "codex", {
    limits: [{ kind: "monthly", group: "monthly", percent: 5, days, resets_at: new Date(Date.now() + left).toISOString() }],
  }, fmt);
  assert.match(month(21.5 * DAY, 30), /Today's limit \(day 9\/30\): 30%/);
  assert.match(month(21.5 * DAY), /<s style="left:30%"><\/s>/, "30 days when the length is not given");
  assert.match(month(21.5 * DAY, 31), /day 10\/31/);
});
