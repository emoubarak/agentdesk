"""Sidebar tabs are spaced vertically and their count chips share one baseline."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css):
    """Yield (selector_list, declarations) for top-level rules, skipping @-rules blocks."""
    i, n = 0, len(css)
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    n = len(css)
    while i < n:
        start = i
        while i < n and css[i] not in "{;":
            i += 1
        if i >= n:
            break
        if css[i] == ";":
            i += 1
            continue
        head = css[start:i].strip()
        depth, j = 1, i + 1
        while j < n and depth:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        body = css[i + 1:j - 1]
        i = j
        if head.startswith("@"):
            continue
        decls = {}
        for decl in body.split(";"):
            if ":" in decl:
                prop, val = [x.strip() for x in decl.split(":", 1)]
                decls[prop] = val.replace("!important", "").strip()
        yield [s.strip() for s in head.split(",")], decls


class SidebarTabSpacing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        cls.rules = list(_rules(style))

    def _decls(self, selector):
        out = {}
        for sels, decls in self.rules:
            if selector in sels:
                out.update(decls)
        return out

    def test_sidebar_tabs_have_vertical_spacing(self):
        views = self._decls("#views")
        self.assertEqual(views.get("display"), "flex", "#views is not a flex column")
        self.assertEqual(views.get("flex-direction"), "column", "#views stacks tabs vertically")
        gap = views.get("row-gap") or views.get("gap")
        self.assertIsNotNone(gap, "#views has no vertical gap between sidebar tabs")
        m = re.fullmatch(r"(-?[\d.]+)px", gap)
        self.assertIsNotNone(m, f"unexpected #views gap: {gap!r}")
        self.assertGreater(float(m.group(1)), 2, "sidebar tabs are still packed tight vertically")
        self.assertLessEqual(float(m.group(1)), 8, "sidebar tab gap is no longer slight")

    def test_count_chips_share_the_same_baseline_as_tab_chips(self):
        chip = self._decls(".nav small")
        tot = self._decls(".cnts .tot")
        # The total count and pill chips must have the same font metrics and
        # box height so their baselines line up across All issues, Terminals
        # and To push.
        self.assertEqual(tot.get("font-family"), chip.get("font-family"), ".cnts .tot font differs from count chips")
        self.assertEqual(tot.get("line-height"), chip.get("line-height"), ".cnts .tot line-height differs from count chips")
        self.assertIn("line-height", chip)
        self.assertIn("line-height", tot)

    def test_nav_rows_keep_consistent_height(self):
        nav = self._decls(".nav")
        self.assertEqual(nav.get("min-height"), "32px")
        self.assertEqual(nav.get("align-items"), "center")


if __name__ == "__main__":
    unittest.main()
