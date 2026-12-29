"""Opening a terminal from a repo found through the sidebar search clears the search."""
import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function(src, name):
    """Return the source of `function name(...) { ... }` (optionally async) from index.html."""
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    start = j
    while j < len(src):
        ch = src[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


class SidebarSearchClearsAfterTerminal(unittest.TestCase):
    def test_opening_terminal_from_searched_repo_clears_search_and_restores_tree(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        js = "\n".join([
            _function(html, "localAct"),
            """
let rQ = "cac";
const input = { value: "cac" };
const dlg = { open: true, close() { this.open = false; } };
const $ = sel => sel === "#rq" ? input : sel === "#iDlg" ? dlg : null;
const isPhone = () => false;
const closeNav = () => {};
const newTerm = async () => {};
const askNotif = () => {};
const CFG = { agent: "claude" };
const tpost = async () => ({ id: "t000000aa" });
const tClaimNew = new Set();
let TS = [];
const termSel = {};
const requestAnimationFrame = fn => fn();
const tfocus = () => {};
const renderSide = () => { if (rQ === "" && input.value === "") renderCalls++; };
let renderCalls = 0;
const go = v => { if (v === "@term") renderSide(); };
const openTerm = () => {};
const toast = () => {};
const fetch = async () => ({ ok: false, json: async () => ({ message: "x" }) });
const b = { dataset: { loc: "terminal", repo: "demo-user/cache" }, disabled: false, style: {}, innerHTML: "" };
localAct(b).then(() => {
  console.log(JSON.stringify({ rQ, value: input.value, renderCalls }));
});
""",
        ])
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertEqual(got["rQ"], "", "the search query is cleared")
        self.assertEqual(got["value"], "", "the search field is empty")
        self.assertGreater(got["renderCalls"], 0, "the sidebar is redrawn with the normal repo list")


if __name__ == "__main__":
    unittest.main()
