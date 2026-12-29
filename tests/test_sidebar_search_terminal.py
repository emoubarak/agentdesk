import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
    HTML = f.read()


def function_body(name):
    m = re.search(rf"(?:async\s+)?function {name}\([^)]*\)\{{", HTML)
    if not m:
        return None
    i = m.end()
    depth = 1
    while i < len(HTML) and depth:
        if HTML[i] == "{":
            depth += 1
        elif HTML[i] == "}":
            depth -= 1
        i += 1
    return HTML[m.end():i - 1]


class SidebarSearchTerminal(unittest.TestCase):
    def test_clear_repo_search_resets_query_field_and_rerenders(self):
        body = function_body("clearRepoSearch")
        self.assertIsNotNone(body, "clearRepoSearch helper is missing")
        self.assertRegex(body, r'rQ\s*=\s*""')
        self.assertIn("#rq", body)
        self.assertRegex(body, r'\.value\s*=\s*""')
        self.assertIn("renderSide()", body)

    def test_opening_terminal_clears_search(self):
        body = function_body("localAct")
        self.assertIsNotNone(body)
        phone = re.search(r'if\(a==="terminal"&&isPhone\(\)\)\{(.*?)\}', body)
        self.assertIsNotNone(phone)
        self.assertIn("clearRepoSearch()", phone.group(1))
        desktop = re.search(r'if\(a==="terminal"\)\{(.*?)\}', body)
        self.assertIsNotNone(desktop)
        branch = desktop.group(1)
        self.assertIn("clearRepoSearch()", branch)
        self.assertLess(branch.index("clearRepoSearch()"), branch.index('go("@term")'))


if __name__ == "__main__":
    unittest.main()
