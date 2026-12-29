"""Document preview Markdown keeps bottom space instead of sticking to the modal edge."""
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


def _decls(selector, css):
    """Declarations of every top-level rule whose exact selector list includes `selector`."""
    out = {}
    for head, body in _rules(css):
        if selector in [s.strip() for s in head.split(",")]:
            for decl in body.split(";"):
                if ":" in decl:
                    prop, val = [x.strip() for x in decl.split(":", 1)]
                    out[prop] = val.replace("!important", "").strip()
    return out


def _box_bottom(decls, prop):
    """Bottom edge of a `padding`/`margin` shorthand, in px when numeric."""
    if prop + "-bottom" in decls:
        return decls[prop + "-bottom"]
    if prop in decls:
        parts = decls[prop].split()
        if len(parts) == 1:
            bottom = parts[0]
        elif len(parts) == 2:
            bottom = parts[0]
        elif len(parts) == 3:
            bottom = parts[2]
        else:
            bottom = parts[2]
        return bottom
    return None


def _px(value):
    if value in (None, "0", "auto"):
        return 0.0
    m = re.fullmatch(r"(-?[\d.]+)px", value)
    return float(m.group(1)) if m else 0.0


class DocumentPreviewBottom(unittest.TestCase):
    def test_markdown_preview_keeps_bottom_padding(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        d = _decls(".fmd", style)
        flex_shrink = d.get("flex-shrink")
        flex = d.get("flex")
        fixed = False
        if flex_shrink is not None:
            fixed = flex_shrink == "0"
        elif flex is not None:
            parts = flex.split()
            fixed = parts == ["none"] or (len(parts) == 3 and parts[1] == "0")
        # .fmd is a flex child of the scrolling .fbody; without flex:none/0 0 auto
        # it shrinks to the modal height and its bottom padding is hidden behind
        # overflowing content, so the last line touches the modal border.
        self.assertTrue(
            fixed,
            "the .fmd document preview shrinks inside .fbody and its bottom padding is clipped; it needs flex:none or flex-shrink:0",
        )
        pad = _px(_box_bottom(d, "padding"))
        margin = _px(_box_bottom(d, "margin"))
        self.assertGreater(pad + margin, 0, "the .fmd preview has no bottom padding or margin")


if __name__ == "__main__":
    unittest.main()
