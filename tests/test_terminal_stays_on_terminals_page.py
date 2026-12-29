"""An AI-opened terminal stays on the Terminals page and is selected there."""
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


class TerminalStaysOnTerminalsPage(unittest.TestCase):
    def test_ai_opened_project_terminal_stays_selected_on_terminals_page(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        js = "\n".join([
            _function(html, "openTerm"),
            _function(html, "tOpenShown"),
            """
const termSel = {}, repoTab = {};
const TERM_HOME = "~/repos", PAGE = "page1234";
let cur = "@term";
const isPhone = () => false;
const viewKey = () => cur === "@term" ? "" : cur.startsWith("r:") ? cur.slice(2) : null;
const paintTerm = () => {};
const tfocus = () => {};
const requestAnimationFrame = fn => fn();
const go = v => { cur = v; };
const fetch = async () => ({ json: async () => ({ lead: true }) });
tOpenShown({ id: "t000000aa", repo: "demo-user/tool" }).then(() => {
  console.log(JSON.stringify({ cur, termSel }));
});
""",
        ])
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertEqual(got["cur"], "@term", "the Terminals page is kept")
        self.assertEqual(got["termSel"].get(""), "t000000aa", "the new terminal is selected in the Terminals page tabs")
        self.assertNotIn("demo-user/tool", got["termSel"], "the project terminal page is not opened")


if __name__ == "__main__":
    unittest.main()
