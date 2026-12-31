"""Sidebar footer buttons are quiet rows, like the sidebar navigation."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css):
    """Yield (selector, declarations) for top-level style rules, skipping @-rules blocks."""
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
            if not head.startswith("@media") and "{" in body:
                yield from _rules(body)
            continue
        yield head, body


def _decls(css):
    out = []
    for head, body in _rules(css):
        selectors = [s.strip() for s in head.split(",")]
        decls = {}
        for decl in body.split(";"):
            if ":" in decl:
                prop, val = [x.strip() for x in decl.split(":", 1)]
                decls[prop] = val.replace("!important", "").strip()
        out.append((selectors, decls))
    return out


def _px(value):
    m = re.fullmatch(r"(-?[\d.]+)px", value or "")
    return float(m.group(1)) if m else 0.0


class SidebarFooterButtons(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        self.rules = _decls(self.style)

    def test_footer_actions_are_quiet_left_aligned_rows(self):
        rows = [d for sel, d in self.rules if ".foot button:where(:not(.sidetog))" in sel]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("background"), "transparent")
        self.assertEqual(rows[0].get("justify-content"), "flex-start")

    def test_footer_buttons_have_no_per_id_restyle(self):
        for selectors, decls in self.rules:
            for btn_id in ("#repoBtn", "#editBtn", "#setBtn"):
                if btn_id in selectors:
                    for prop in ("background", "padding", "font-size", "justify-content"):
                        self.assertNotIn(prop, decls)


if __name__ == "__main__":
    unittest.main()
