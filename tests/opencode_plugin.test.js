// Run: node --test tests/opencode_plugin.test.js
"use strict";
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const TID = "t1234abcd";
let tmp, stateFile, plugin;

const sleep = () => new Promise((r) => setTimeout(r, 15));
const read = () => JSON.parse(fs.readFileSync(stateFile, "utf8"));

function harness() {
  const queue = [];
  let wake;
  const events = [];
  const ctx = {
    event: {
      subscribe({ signal }) {
        return (async function* () {
          while (!signal.aborted) {
            if (!queue.length) await new Promise((r) => (wake = r));
            while (queue.length) yield queue.shift();
          }
        })();
      },
    },
  };
  const setup = plugin.setup(ctx);
  return {
    async send(type, data) {
      queue.push({ type, data });
      if (wake) {
        const w = wake;
        wake = undefined;
        w();
      }
      await sleep();
      if (fs.existsSync(stateFile)) events.push(read());
    },
    stop() {
      setup?.();
    },
  };
}

before(async () => {
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dashboard-opencode-"));
  const copy = path.join(tmp, "dashboard-status.mjs");
  const src = fs.readFileSync(path.join(__dirname, "..", "opencode-plugin", "dashboard-status.js"), "utf8");
  fs.writeFileSync(copy, src.replace(" && !nested();", ";"));
  if (src.includes(" && !nested();") === false) throw new Error("nested() guard not found in dashboard-status.js");
  process.env.DASH_REMOTE = "1";
  process.env.DASH_TERM = TID;
  process.env.DASH_TERM_STATE = tmp;
  plugin = (await import(pathToFileURL(copy).href)).default;
  stateFile = path.join(tmp, `${TID}.json`);
});
after(() => fs.rmSync(tmp, { recursive: true, force: true }));

test("a background shell keeps the dot busy after the turn, then done", async () => {
  const h = harness();
  await h.send("session.execution.started", { sessionID: "ses_root" });
  assert.equal(read().state, "busy");
  await h.send("experimental.job.updated", { info: { id: "sh_1", kind: "shell", status: "running", sessionID: "ses_root", shellID: "sh_1", command: "sleep 30" } });
  await h.send("session.execution.succeeded", { sessionID: "ses_root" });
  assert.equal(read().state, "busy", "shell running: no green dot");
  await h.send("experimental.job.updated", { info: { id: "sh_1", kind: "shell", status: "completed", sessionID: "ses_root", shellID: "sh_1", command: "sleep 30" } });
  assert.equal(read().state, "done");
  assert.equal(read().msg, "opencode has finished");
  h.stop();
});

test("a persistent shell does not keep the dot busy", async () => {
  const h = harness();
  await h.send("session.execution.started", { sessionID: "ses_root" });
  await h.send("experimental.job.updated", { info: { id: "sh_p", kind: "shell", status: "running", sessionID: "ses_root", shellID: "sh_p", command: "npm run dev", persistent: true } });
  await h.send("session.execution.succeeded", { sessionID: "ses_root" });
  assert.equal(read().state, "done");
  h.stop();
});

test("a shell command of the interface keeps the dot busy until it ends", async () => {
  const h = harness();
  await h.send("session.execution.started", { sessionID: "ses_root" });
  await h.send("session.shell.started", { sessionID: "ses_root", shell: { id: "sh_ui", command: "sleep 30", status: "running", metadata: { background: true } } });
  await h.send("session.execution.succeeded", { sessionID: "ses_root" });
  assert.equal(read().state, "busy");
  await h.send("session.shell.ended", { sessionID: "ses_root", shell: { id: "sh_ui", status: "completed" } });
  assert.equal(read().state, "done");
  h.stop();
});

test("an interruption goes idle once the shell ends, with no green dot", async () => {
  const h = harness();
  await h.send("session.execution.started", { sessionID: "ses_root" });
  await h.send("experimental.job.updated", { info: { id: "sh_2", kind: "shell", status: "running", sessionID: "ses_root", shellID: "sh_2", command: "sleep 30" } });
  await h.send("session.execution.interrupted", { sessionID: "ses_root", reason: "user" });
  assert.equal(read().state, "busy");
  await h.send("experimental.job.updated", { info: { id: "sh_2", kind: "shell", status: "cancelled", sessionID: "ses_root", shellID: "sh_2", command: "sleep 30" } });
  assert.equal(fs.existsSync(stateFile), false, "interrupted and nothing running any more: idle");
  h.stop();
});

test("open permission: wait, then busy or done depending on what still runs", async () => {
  const h = harness();
  await h.send("session.execution.started", { sessionID: "ses_root" });
  await h.send("permission.asked", { id: "per_1", sessionID: "ses_root", action: "shell" });
  assert.deepEqual([read().state, read().ask, read().msg], ["wait", true, "opencode asks for permission (shell)"]);
  await h.send("permission.replied", { sessionID: "ses_root", requestID: "per_1", reply: "once" });
  assert.equal(read().state, "busy");
  await h.send("session.execution.succeeded", { sessionID: "ses_root" });
  assert.equal(read().state, "done");
  h.stop();
});
