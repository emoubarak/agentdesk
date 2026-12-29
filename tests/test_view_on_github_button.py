"""The "View on GitHub" button in the issue dialog keeps the normal enabled button look."""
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
        decls = {}
        for decl in body.split(";"):
            if ":" in decl:
                prop, val = [x.strip() for x in decl.split(":", 1)]
                decls[prop] = val.replace("!important", "").strip()
        out.append(([s.strip() for s in head.split(",")], decls))
    return out


def _compound_match(sel, tag, elem_id, classes):
    # Only simple compound selectors (tag / #id / .class); combinators and pseudo-classes never match here.
    if any(c in sel for c in " >+~[:"):
        return None
    parts = re.findall(r"(#[A-Za-z0-9_-]+|\.[A-Za-z0-9_-]+|[A-Za-z][A-Za-z0-9-]*)", sel)
    if not parts or "".join(parts) != sel:
        return None
    spec = [0, 0, 0]
    for p in parts:
        if p.startswith("#"):
            if p[1:] != elem_id:
                return None
            spec[0] += 1
        elif p.startswith("."):
            if p[1:] not in classes:
                return None
            spec[1] += 1
        else:
            if p.lower() != tag:
                return None
            spec[2] += 1
    return tuple(spec)


def _computed(prop, tag, elem_id, classes, rules):
    winner = None
    for order, (selectors, decls) in enumerate(rules):
        if prop not in decls:
            continue
        best = None
        for sel in selectors:
            spec = _compound_match(sel, tag, elem_id, classes)
            if spec is not None and (best is None or spec > best):
                best = spec
        if best is not None and (winner is None or (best, order) >= (winner[0], winner[1])):
            winner = (best, order, decls[prop])
    return winner[2] if winner else None


class ViewOnGitHubButton(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.html = f.read()
        self.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", self.html, flags=re.S))
        self.rules = _decls(self.style)
        m = re.search(r"<a\b[^>]*\bid=\"iLink\"[^>]*>", self.html)
        self.assertIsNotNone(m, "#iLink anchor is missing")
        self.tag = m.group(0)
        self.classes = set((re.search(r'\bclass="([^"]*)"', self.tag) or [None, ""])[1].split())

    def test_button_is_not_greyed_out(self):
        color = _computed("color", "a", "iLink", self.classes, self.rules)
        self.assertNotIn(color, ("var(--muted)", "var(--faint)"),
                          f"#iLink uses the disabled-looking color {color} (classes: {sorted(self.classes)})")
        self.assertNotIn("ghost", self.classes, "#iLink should not carry the muted ghost style")

    def test_anchor_opens_the_issue_on_github(self):
        self.assertIn('target="_blank"', self.tag)
        self.assertIn("rel=\"noopener\"", self.tag)
        self.assertIn('$("#iLink").href=i.url', self.html)


if __name__ == "__main__":
    unittest.main()
