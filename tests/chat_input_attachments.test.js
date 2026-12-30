"use strict";
// End-to-end check: a parser-produced chat item (from term.py) renders input images and document cards in the
// Chat UI's own chatU/userFiles code, without falling back to the ".ichip" N files chip.
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const vm = require("vm");
const { spawnSync } = require("child_process");

const ROOT = path.join(__dirname, "..");

function chatU() {
  const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
  const kindStart = html.indexOf("const FKIND={");
  const kindEnd = html.indexOf("const MEDIA_CAP=", kindStart);
  const cardStart = html.indexOf("function fCard(");
  const cardEnd = html.indexOf("function figInfo(", cardStart);
  const userStart = html.indexOf("function userFiles(");
  const userEnd = html.indexOf("function cimgPaint(", userStart);
  assert.ok(kindStart >= 0 && kindEnd > kindStart && cardStart >= 0 && cardEnd > cardStart && userStart >= 0 && userEnd > userStart, "UI helpers found");
  const src = [html.slice(kindStart, kindEnd), html.slice(cardStart, cardEnd), html.slice(userStart, userEnd),
    "globalThis.__chatU = chatU;"].join("\n");
  const sandbox = {
    esc: s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])),
    si: () => "<svg></svg>",
    J: v => JSON.stringify(v),
    canonP: p => String(p || ""),
    mediaFig: (id, p) => `<figure class="mf">${p}</figure>`,
    encodeURIComponent,
  };
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox);
  return sandbox.__chatU;
}

function parseClaudeFixture() {
  const script = `
import base64, json, os, sys, tempfile
os.environ["DASH_CONFIG"] = os.devnull
os.environ["DASH_HOME"] = tempfile.mkdtemp(prefix="ui-attach-")
os.environ["DASH_TERM_IMG"] = tempfile.mkdtemp(prefix="ui-attach-img-")
sys.path.insert(0, ${JSON.stringify(ROOT)})
import term
b64 = lambda b: base64.b64encode(b).decode()
entry = {"type": "user", "uuid": "u1", "message": {"role": "user", "content": [
  {"type": "text", "text": "[Image #1] [Image #2] regarde le rapport"},
  {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(b"\\x89PNG\\r\\n\\x1a\\npng-body")}},
  {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(b"\\xff\\xd8\\xff\\xe0jpg-body")}},
  {"type": "document", "title": "rapport.pdf", "source": {"type": "base64", "media_type": "application/pdf", "data": b64(b"%PDF-1.4\\nbody\\n")}}
]}}
print(json.dumps(term._items(entry, 0)))
`;
  const r = spawnSync("python3", ["-I", "-c", script], { encoding: "utf8", cwd: ROOT });
  assert.strictEqual(r.status, 0, r.stderr || r.stdout);
  return JSON.parse(r.stdout);
}

test("Chat UI: parser-produced input images and PDF render previews/cards, no N files chip", () => {
  const items = parseClaudeFixture();
  const user = items.find(x => x.role === "user");
  assert.ok(user, "user item produced");
  const render = chatU();
  const out = render(user.text, "t00000001", user.images);
  const imgs = (out.match(/<div class="bimgs">/g) || []).length;
  assert.strictEqual(imgs, 1, "image preview deck is rendered");
  assert.strictEqual((out.match(/<img /g) || []).length, 2, "both input images have previews");
  assert.match(out, /class="fcard k-pdf"/, "input PDF uses the output file card renderer");
  assert.match(out, /rapport\.pdf/, "document card shows its name");
  assert.ok(!/class="ichip"/.test(out), "no N files chip when the parser attached images");
  assert.ok(!/\b\d+ files\b|\bFile<\/span>/.test(out), "no file-count chip text");
  assert.ok(!/\[Image #\d+\]/.test(out), "image markers are stripped from visible text");
});
