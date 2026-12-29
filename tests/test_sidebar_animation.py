"""Hiding and showing the sidebar animates it instead of toggling instantly."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css):
    """Yield (selector, declarations) for top-level style rules, skipping @-rules blocks."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    i, n = 0, len(css)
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


def _decls(css, selector):
    out = {}
    for head, body in _rules(css):
        if selector in [s.strip() for s in head.split(",")]:
            for decl in body.split(";"):
                if ":" in decl:
                    prop, val = [x.strip() for x in decl.split(":", 1)]
                    out[prop] = val.replace("!important", "").strip()
    return out


def _transitions(value):
    """Parse a `transition` shorthand into [(property, duration_seconds), ...]."""
    out = []
    for part in (value or "").split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        prop = tokens[0]
        duration = 0.0
        for tok in tokens[1:]:
            m = re.fullmatch(r"([\d.]+)(m?s)", tok)
            if m:
                secs = float(m.group(1))
                if m.group(2) == "ms":
                    secs /= 1000.0
                duration = secs
                break
        out.append((prop, duration))
    return out


def _animates(css, selector, properties):
    decls = _decls(css, selector)
    entries = _transitions(decls.get("transition"))
    for prop, duration in entries:
        if prop == "all" or prop in properties:
            if 0 < duration <= 0.4:
                return True
    return False


class SidebarAnimation(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        # The hidden state is driven by these two layout properties.
        hidden = _decls(self.style, "body.side-off aside")
        self.assertEqual(hidden.get("margin-left"), "-248px")
        shown = _decls(self.style, "aside")
        self.assertEqual(shown.get("width"), "248px")
        body = _decls(self.style, "body.side-off main")
        self.assertEqual(body.get("padding-left"), "56px")

    def test_sidebar_slides_and_fades_when_hidden_or_shown(self):
        self.assertTrue(
            _animates(self.style, "aside", {"margin-left"}),
            "aside snaps off-screen because margin-left has no short transition",
        )

    def test_main_content_keeps_pace_with_the_sidebar(self):
        self.assertTrue(
            _animates(self.style, "main", {"padding-left"}),
            "main jumps when the sidebar opens or closes because padding-left has no short transition",
        )


if __name__ == "__main__":
    unittest.main()
