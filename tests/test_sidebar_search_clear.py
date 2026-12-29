"""Opening a terminal from a searched repo clears the sidebar search field."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function_bodies(src):
    """Return {name: body} for top-level `function name(...) { ... }` declarations."""
    out = {}
    for m in re.finditer(r"\bfunction\s+(\w+)\s*\([^)]*\)\s*\{", src):
        i, depth = m.end(), 1
        while i < len(src) and depth:
            if src[i] == "{":
                depth += 1
            elif src[i] == "}":
                depth -= 1
            i += 1
        out[m.group(1)] = src[m.end():i - 1]
    return out


class SidebarSearchClear(unittest.TestCase):
    def test_opening_terminal_clears_repo_search(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        funcs = _function_bodies(html)
        self.assertIn("localAct", funcs)
        local = funcs["localAct"]
        self.assertRegex(local, r'a\s*===\s*["\']terminal["\']')

        resets_search = re.compile(r'\brQ\s*=\s*["\']{2}')
        resets_input = re.compile(r'\$\("#rq"\)\.value\s*=\s*["\']{2}')
        helper = None
        for name, body in funcs.items():
            if resets_search.search(body) and resets_input.search(body):
                helper = name
                break
        direct = bool(resets_search.search(local) and resets_input.search(local))
        uses_helper = bool(helper and re.search(r"\b" + re.escape(helper) + r"\s*\(", local))
        self.assertTrue(
            direct or uses_helper,
            "opening a terminal from a searched repo must clear rQ and the #rq field",
        )
        rendered = "renderSide()" in local or bool(helper and "renderSide()" in funcs[helper])
        self.assertTrue(
            rendered,
            "the sidebar must be redrawn with the unfiltered repo list after clearing the search",
        )


if __name__ == "__main__":
    unittest.main()
