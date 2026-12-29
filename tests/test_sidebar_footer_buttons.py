"""Sidebar footer buttons use the standard button style and are spaced like other button rows."""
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

    def test_show_hide_and_settings_use_standard_button_style(self):
        # The plain button rule (classless `button`) is the app's standard look:
        # filled --bg2, text color, centered content, 13px label.
        for btn_id in ("#editBtn", "#setBtn"):
            for selectors, decls in self.rules:
                if btn_id not in selectors:
                    continue
                # An active state (`#editBtn.on`) or touch height override is fine.
                if any(".on" in s or "@" in s for s in selectors):
                    continue
                for prop in ("background", "color", "justify-content", "font-size", "padding", "gap", "text-align"):
                    self.assertNotIn(
                        prop,
                        decls,
                        f"{btn_id} overrides the standard button style with {prop}:{decls[prop]}",
                    )

    def test_show_hide_is_spaced_from_new_repository_like_other_buttons(self):
        gap = None
        for selectors, decls in self.rules:
            if ".foot" in selectors:
                gap = decls.get("gap") or decls.get("row-gap")
        self.assertIsNotNone(gap, "`.foot` has no gap between New repository and Show / hide projects")
        self.assertGreaterEqual(
            _px(gap),
            8,
            "New repository and Show / hide projects are stacked closer than other button rows (8px)",
        )


if __name__ == "__main__":
    unittest.main()
