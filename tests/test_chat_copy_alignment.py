"""The Chat view's Copy button is left-aligned without losing its negative top margin."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
    STYLE = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", f.read(), re.S))


def _blocks(text):
    """Yield (prelude, body) pairs for top-level CSS blocks."""
    i, n = 0, len(text)
    while i < n:
        j = text.find("{", i)
        if j < 0:
            return
        prelude = text[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if text[k] == "{":
                depth += 1
            elif text[k] == "}":
                depth -= 1
            k += 1
        yield prelude, text[j + 1:k - 1]
        i = k


def css_rules(text=STYLE):
    """Return (media, selector, declarations) for every style rule, including @media blocks."""
    rules = []
    for prelude, body in _blocks(text):
        if prelude.startswith("@media"):
            for sel, decl in _blocks(body):
                if not sel.startswith("@"):
                    rules.append((prelude, sel, decl))
        elif not prelude.startswith("@"):
            rules.append(("", prelude, body))
    return rules


def _split_selector(sel):
    """Split a selector into [(combinator, compound)] left-to-right."""
    out = []
    pos = 0
    for m in re.finditer(r"[^\s>]+", sel):
        gap = sel[pos:m.start()]
        out.append((">" if ">" in gap else " ", m.group(0)))
        pos = m.end()
    return out


def _compound_matches(comp, classes):
    if comp == "*":
        return True
    tag = re.sub(r"\.[A-Za-z0-9_-]+", "", comp)
    if tag:
        return False
    wanted = set(c.lstrip(".") for c in re.findall(r"\.[A-Za-z0-9_-]+", comp))
    return wanted <= classes


def _specificity(sel):
    classes = len(re.findall(r"\.[A-Za-z0-9_-]+", sel))
    tags = len(re.findall(r"(?:^|[\s>])([A-Za-z][A-Za-z0-9]*)", sel))
    return classes * 100 + tags


def _matches_copy_button(sel):
    """Does this selector match <button class="cmc"> directly inside .msgs inside .tchat?"""
    sel = sel.strip()
    if not sel or any(c in sel for c in ":[]+~@") or not sel.isascii():
        return None
    parts = _split_selector(sel)
    if not parts or not _compound_matches(parts[-1][1], {"cmc"}):
        return None
    chain = [{"cmc"}, {"msgs"}, {"tchat"}]

    def match(i, depth):
        comb, comp = parts[i]
        if depth >= len(chain) or not _compound_matches(comp, chain[depth]):
            return False
        if i == 0:
            return True
        if comb == ">":
            return match(i - 1, depth + 1)
        return any(match(i - 1, d) for d in range(depth + 1, len(chain)))

    return _specificity(sel) if match(len(parts) - 1, 0) else None


def _expand_margin(value):
    p = value.split()
    if len(p) == 1:
        t = r = b = l = p[0]
    elif len(p) == 2:
        t = b = p[0]
        r = l = p[1]
    elif len(p) == 3:
        t, r, b = p
        l = r
    else:
        t, r, b, l = p[:4]
    return {"margin-top": t, "margin-right": r, "margin-bottom": b, "margin-left": l}


def computed(coarse):
    """Cascaded margin properties for the Copy button, on desktop or coarse-touch mobile."""
    props = {}
    for order, (media, sel, body) in enumerate(css_rules()):
        if media:
            if not coarse:
                continue
            if "pointer:coarse" not in media and "max-width:700px" not in media:
                continue
        for one in sel.split(","):
            spec = _matches_copy_button(one.strip())
            if spec is None:
                continue
            for decl in body.split(";"):
                if ":" not in decl:
                    continue
                name, raw = decl.split(":", 1)
                name, val = name.strip().lower(), raw.strip()
                entries = _expand_margin(val).items() if name == "margin" else (
                    [(name, val)] if name.startswith("margin-") else [])
                for k, v in entries:
                    if k not in props or (spec, order) >= props[k][:2]:
                        props[k] = (spec, order, v)
    return {k: v[2] for k, v in props.items()}


class ChatCopyAlignment(unittest.TestCase):
    def test_left_aligned_on_desktop(self):
        m = computed(False)
        self.assertEqual(m.get("margin-left"), "0")
        self.assertEqual(m.get("margin-top"), "-6px")

    def test_left_aligned_on_touch(self):
        m = computed(True)
        self.assertEqual(m.get("margin-left"), "0")
        self.assertEqual(m.get("margin-top"), "-9px")


if __name__ == "__main__":
    unittest.main()
