import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def extract_function(src, header):
    """Return the source of the JS function starting at header, braces balanced."""
    start = src.index(header)
    open_at = src.index("{", start)
    depth = 0
    quote = None
    i = open_at
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
        i += 1
    raise AssertionError("unclosed function: " + header)


class SidebarSearchTest(unittest.TestCase):
    def test_terminal_from_searched_repo_clears_search(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            src = f.read()
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the sidebar behavior test")
        parts = [extract_function(src, "async function localAct(")]
        m = re.search(r"function clearRepoSearch\(\)\{[^\n]*\}", src)
        if m:
            parts.append(m.group(0))
        harness = """
const assert = require("node:assert");
let rQ = "site";
const input = { value: "site", open: false };
let renderCalls = 0;
const $ = s => s === "#rq" ? input : s === "#iDlg" ? { open: false } : {};
const H = {};
const J = x => JSON.stringify(x);
const CFG = { agent: "agy" };
const isPhone = () => false;
const closeNav = () => {};
const askNotif = () => {};
const newTerm = async () => true;
const tpost = async () => ({ id: "t000000ff" });
const tClaimNew = new Set();
let TS = [];
const termSel = {};
const go = () => {};
const requestAnimationFrame = () => {};
const tfocus = () => {};
const openTerm = () => {};
const toast = e => { throw e; };
const renderSide = () => { renderCalls++; };
""" + "\n".join(parts) + """
(async () => {
  const b = { dataset: { loc: "terminal", repo: "Acme-Agency/site" }, innerHTML: "", style: {} };
  await localAct(b);
  assert.strictEqual(rQ, "", "rQ is cleared");
  assert.strictEqual(input.value, "", "search field is cleared");
  assert.ok(renderCalls > 0, "sidebar is re-rendered");
})().catch(e => { console.error(e.message); process.exit(1); });
"""
        r = subprocess.run([node, "-e", harness], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)


if __name__ == "__main__":
    unittest.main()
