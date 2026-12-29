"""Opening a terminal from a repository found through the sidebar search clears the search."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function_body(source, signature):
    start = source.index(signature)
    i = source.index("{", start)
    depth = 0
    for j in range(i, len(source)):
        if source[j] == "{":
            depth += 1
        elif source[j] == "}":
            depth -= 1
            if depth == 0:
                return source[i + 1:j]
    raise AssertionError("unclosed function " + signature)


class SidebarSearchClear(unittest.TestCase):
    def test_terminal_from_searched_repo_clears_search(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()

        clear = _function_body(html, "function clearRepoSearch()")
        self.assertIn('rQ=""', clear, "the search filter state is not cleared")
        self.assertIn('$("#rq").value=""', clear, "the search field keeps its text")
        self.assertIn("renderSide()", clear, "the unfiltered repository list is not rendered again")

        act = _function_body(html, "async function localAct(b,extra)")
        self.assertRegex(
            act,
            r'newTerm\("shell",b,repo\)\.then\(ok=>\{if\(ok\)clearRepoSearch\(\)',
            "the phone terminal path opens a terminal without clearing the sidebar search",
        )
        self.assertRegex(
            act,
            r'if\(a==="terminal"\)\{[^}]*clearRepoSearch\(\)[^}]*go\("@term"\)',
            "the desktop terminal path opens a terminal without clearing the sidebar search",
        )


if __name__ == "__main__":
    unittest.main()
