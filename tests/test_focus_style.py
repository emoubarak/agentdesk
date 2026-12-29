"""Inputs and textareas use a sober, single-border focus style without rings or double borders."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(css):
    """Yield (selector, body) for style rules, descending into @media/@supports blocks."""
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
            elif head.startswith("@media"):
                yield from _rules(body)
            continue
        yield head, body


def _decls(body):
    out = {}
    for decl in body.split(";"):
        if ":" in decl:
            prop, val = [x.strip() for x in decl.split(":", 1)]
            out[prop] = val.replace("!important", "").strip()
    return out


def _selectors(head):
    return [s.strip() for s in head.split(",")]


def _field_focus_selector(selector):
    # A selector that styles an input or textarea itself when focused.
    return re.search(r"(?:^|[\s>+~])(?:input|textarea):focus(?:-visible)?(?:$|[\s:\[])", selector) is not None


def _is_blue_or_accent(value):
    v = value.lower()
    return (
        "--accent" in v
        or "color-mix" in v
        or re.search(r"#(?:0{0,2}[0-9a-f]?f{2,4}|[0-9a-f]{0,2}00ff|0000ff|1d4ed8|2563eb|3b82f6|0a84ff)", v) is not None
        or re.search(r"rgba?\(\s*\d+\s*,\s*\d+\s*,\s*(?:2[0-5]\d|1[5-9]\d)\s*,", v) is not None
        or re.search(r"\b(?:blue|dodgerblue|royalblue|deepskyblue)\b", v) is not None
    )


class FocusStyle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        cls.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        cls.rules = [(head, _decls(body)) for head, body in _rules(cls.style)]

    def _field_focus_rules(self):
        for head, decls in self.rules:
            sels = [s for s in _selectors(head) if _field_focus_selector(s)]
            if sels:
                yield sels, decls

    def test_field_focus_has_sober_visible_border_and_no_ring(self):
        field_rules = list(self._field_focus_rules())
        self.assertTrue(field_rules, "no focus style for inputs and textareas")
        explicit_outline_none = False
        for sels, decls in field_rules:
            where = ", ".join(sels)
            if "outline" in decls:
                self.assertEqual(decls["outline"], "none", f"{where}: focus outline is still drawn ({decls['outline']})")
                explicit_outline_none = True
            shadow = decls.get("box-shadow", "none")
            self.assertEqual(shadow, "none", f"{where}: focus ring/box-shadow still drawn ({shadow})")
            for prop in ("color", "border-color", "background", "background-color", "outline-color"):
                val = decls.get(prop, "")
                self.assertFalse(_is_blue_or_accent(val), f"{where}: {prop}:{val} is blue/accent")
            if "border-color" in decls:
                val = decls["border-color"]
                self.assertIn(
                    val,
                    ("var(--muted)", "var(--text)", "var(--faint)", "var(--th-link)"),
                    f"{where}: focus border must be a neutral token, got {val}",
                )
        self.assertTrue(
            explicit_outline_none,
            "field focus rules must explicitly clear the global :focus-visible outline",
        )

    def test_focus_within_does_not_draw_a_second_border_on_the_box(self):
        for head, decls in self.rules:
            for sel in _selectors(head):
                if ".box" in sel and ":focus-within" in sel:
                    for prop in ("border", "border-color", "outline", "box-shadow"):
                        self.assertNotIn(
                            prop,
                            decls,
                            f"{sel} changes {prop} on the container, drawing a second border around the field",
                        )

    def test_picker_focus_matches_sober_field_treatment(self):
        seen = False
        for head, decls in self.rules:
            sels = [s for s in _selectors(head) if ".pick" in s and ":focus-visible" in s]
            if not sels:
                continue
            seen = True
            where = ", ".join(sels)
            self.assertEqual(decls.get("outline", "none"), "none", f"{where}: focus outline still drawn")
            self.assertEqual(decls.get("box-shadow", "none"), "none", f"{where}: focus ring still drawn")
            if "border-color" in decls:
                self.assertFalse(
                    _is_blue_or_accent(decls["border-color"]),
                    f"{where}: border-color:{decls['border-color']} is blue/accent",
                )
        self.assertTrue(seen, "picker focus style missing")

    def test_dialog_fields_follow_the_same_focus_style(self):
        for head, decls in self.rules:
            sels = [
                s for s in _selectors(head)
                if "dialog" in s and re.search(r"\b(?:input|textarea):focus(?:-visible)?", s)
            ]
            if not sels:
                continue
            where = ", ".join(sels)
            self.assertEqual(decls.get("outline", "none"), "none", f"{where}: focus outline still drawn")
            self.assertEqual(decls.get("box-shadow", "none"), "none", f"{where}: focus ring still drawn")
            for prop in ("color", "border-color", "background", "background-color"):
                val = decls.get(prop, "")
                self.assertFalse(_is_blue_or_accent(val), f"{where}: {prop}:{val} is blue/accent")




NEUTRAL_COLORS = ("var(--muted)", "var(--text)", "var(--faint)", "var(--th-link)")


class _El:
    def __init__(self, tag, classes=(), attrs=None, states=()):
        self.tag = tag
        self.classes = set(classes)
        self.attrs = attrs or {}
        self.states = set(states)


def _split_complex(sel):
    tokens = []
    i, n = 0, len(sel)
    while i < n:
        ch = sel[i]
        if ch.isspace():
            i += 1
            if tokens and tokens[-1] not in " >+~" and tokens[-1] != " ":
                tokens.append(" ")
            continue
        if ch in ">+~":
            while tokens and tokens[-1] == " ":
                tokens.pop()
            tokens.append(ch)
            i += 1
            continue
        start = i
        bracket = paren = 0
        while i < n:
            c = sel[i]
            if c == "[":
                bracket += 1
            elif c == "]":
                bracket = max(0, bracket - 1)
            elif c == "(":
                paren += 1
            elif c == ")":
                paren = max(0, paren - 1)
            elif bracket == 0 and paren == 0 and (c.isspace() or c in ">+~"):
                break
            i += 1
        tokens.append(sel[start:i])
    return tokens


def _consume_ident(s, i):
    while i < len(s) and (s[i].isalnum() or s[i] in "-_"):
        i += 1
    return i


def _match_compound(sel, el):
    sel = sel.strip()
    if not sel:
        return False
    i = 0
    if sel[0] == "*":
        i = 1
    elif sel[0].isalpha():
        j = _consume_ident(sel, 0)
        if sel[:j] != el.tag:
            return False
        i = j
    while i < len(sel):
        ch = sel[i]
        if ch == ".":
            j = _consume_ident(sel, i + 1)
            if sel[i + 1:j] not in el.classes:
                return False
            i = j
        elif ch == "#":
            j = _consume_ident(sel, i + 1)
            if el.attrs.get("id") != sel[i + 1:j]:
                return False
            i = j
        elif ch == "[":
            j = sel.find("]", i)
            if j == -1:
                return False
            inner = sel[i + 1:j].strip()
            if "=" in inner:
                key, val = [x.strip().strip('"\'') for x in inner.split("=", 1)]
                if el.attrs.get(key) != val:
                    return False
            elif inner not in el.attrs:
                return False
            i = j + 1
        elif ch == ":":
            i += 1
            if i < len(sel) and sel[i] == ":":
                return False  # pseudo-element, does not match the element itself
            j = _consume_ident(sel, i)
            name = sel[i:j]
            i = j
            arg = None
            if i < len(sel) and sel[i] == "(":
                depth, k = 1, i + 1
                while k < len(sel) and depth:
                    if sel[k] == "(":
                        depth += 1
                    elif sel[k] == ")":
                        depth -= 1
                    k += 1
                arg = sel[i + 1:k - 1]
                i = k
            if name == "not":
                if arg is None:
                    return False
                if any(_match_compound(part.strip(), el) for part in arg.split(",")):
                    return False
            elif name in ("focus", "focus-visible", "hover", "active", "disabled"):
                if name not in el.states:
                    return False
            else:
                return False
        else:
            return False
    return True


def _match_complex(sel, chain):
    tokens = _split_complex(sel)
    if not tokens or len(tokens) % 2 == 0:
        return False

    def rec(ti, ei):
        if ti < 0 or ei < 0 or not _match_compound(tokens[ti], chain[ei]):
            return False
        if ti == 0:
            return True
        comb = tokens[ti - 1]
        prev = ti - 2
        if comb == ">":
            return rec(prev, ei - 1)
        if comb == " ":
            return any(rec(prev, j) for j in range(ei - 1, -1, -1))
        return False

    return rec(len(tokens) - 1, len(chain) - 1)


def _compound_specificity(sel):
    sel = sel.strip()
    ids = classes = tags = 0
    i = 0
    if sel and sel[0].isalpha():
        i = _consume_ident(sel, 0)
        tags += 1
    while i < len(sel):
        ch = sel[i]
        if ch == "*":
            i += 1
        elif ch in ".#":
            j = _consume_ident(sel, i + 1)
            if ch == "#":
                ids += 1
            else:
                classes += 1
            i = j
        elif ch == "[":
            j = sel.find("]", i)
            if j == -1:
                break
            classes += 1
            i = j + 1
        elif ch == ":":
            i += 1
            if i < len(sel) and sel[i] == ":":
                tags += 1
                i += 1
            j = _consume_ident(sel, i)
            name = sel[i:j]
            i = j
            if i < len(sel) and sel[i] == "(":
                depth, k = 1, i + 1
                while k < len(sel) and depth:
                    if sel[k] == "(":
                        depth += 1
                    elif sel[k] == ")":
                        depth -= 1
                    k += 1
                arg = sel[i + 1:k - 1]
                i = k
                if name == "not":
                    a, b, c = _compound_specificity(arg)
                    ids += a
                    classes += b
                    tags += c
            else:
                classes += 1
        else:
            i += 1
    return ids, classes, tags


def _specificity(sel):
    a = b = c = 0
    for part in _split_complex(sel):
        if part in (" ", ">", "+", "~"):
            continue
        x, y, z = _compound_specificity(part)
        a += x
        b += y
        c += z
    return a, b, c


def _computed(rules, chain, prop):
    best = None
    value = None
    for order, (head, decls) in enumerate(rules):
        if prop not in decls:
            continue
        for idx, sel in enumerate(_selectors(head)):
            if _match_complex(sel, chain):
                key = (_specificity(sel), order, idx)
                if best is None or key > best:
                    best = key
                    value = decls[prop]
    return value


class FocusCascade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        cls.rules = [(head, _decls(body)) for head, body in _rules(style)]

    def _focused(self, tag, classes=(), attrs=None):
        return _El(tag, classes, attrs, states=("focus", "focus-visible"))

    def test_text_fields_resolve_to_sober_border_and_no_ring(self):
        for chain, where in (
            ([_El("main"), _El("div", {"box"}), self._focused("input", attrs={"type": "text"})], "main input"),
            ([_El("dialog"), self._focused("input", attrs={"type": "text"})], "dialog input"),
            ([_El("main"), _El("div", {"box"}), self._focused("textarea")], "main textarea"),
            ([_El("dialog"), self._focused("textarea")], "dialog textarea"),
        ):
            border = _computed(self.rules, chain, "border-color")
            self.assertIn(border, NEUTRAL_COLORS, f"{where}: focus border resolves to {border!r}")
            self.assertEqual(_computed(self.rules, chain, "outline"), "none", f"{where}: focus outline drawn")
            self.assertEqual(_computed(self.rules, chain, "box-shadow") or "none", "none", f"{where}: focus ring drawn")
            for prop in ("background", "background-color"):
                self.assertFalse(
                    _is_blue_or_accent(_computed(self.rules, chain, prop) or ""),
                    f"{where}: {prop} is blue/accent",
                )

    def test_picker_focus_cascade_overrides_transparent_variants(self):
        targets = (
            ([_El("div"), self._focused("button", {"pick", "sm"})], ".pick.sm"),
            (
                [_El("div", {"iss"}), _El("div", {"mt"}), self._focused("button", {"pick", "sel"})],
                ".iss .mt .pick.sel",
            ),
            (
                [_El("div", {"kc"}), _El("div", {"mt"}), self._focused("button", {"pick", "sel"})],
                ".kc .mt .pick.sel",
            ),
        )
        for chain, where in targets:
            border = _computed(self.rules, chain, "border-color")
            self.assertIn(border, NEUTRAL_COLORS, f"{where}: focused border-color resolves to {border!r}")
            self.assertEqual(_computed(self.rules, chain, "outline"), "none", f"{where}: focus outline drawn")
            self.assertEqual(_computed(self.rules, chain, "box-shadow") or "none", "none", f"{where}: focus ring drawn")

    def test_checkbox_and_radio_keep_visible_sober_keyboard_focus(self):
        for chain, where in (
            ([_El("main"), self._focused("input", attrs={"type": "checkbox"})], "main checkbox"),
            (
                [_El("dialog"), _El("label", {"ck"}), self._focused("input", attrs={"type": "checkbox"})],
                "dialog checkbox",
            ),
            ([_El("main"), self._focused("input", attrs={"type": "radio"})], "main radio"),
        ):
            outline = _computed(self.rules, chain, "outline") or "none"
            shadow = _computed(self.rules, chain, "box-shadow") or "none"
            self.assertTrue(
                outline != "none" or shadow != "none",
                f"{where}: keyboard focus indicator invisible (outline={outline!r}, box-shadow={shadow!r})",
            )
            self.assertFalse(_is_blue_or_accent(outline), f"{where}: outline is blue/accent: {outline!r}")
            self.assertFalse(_is_blue_or_accent(shadow), f"{where}: box-shadow is blue/accent: {shadow!r}")
            indicator = outline if outline != "none" else shadow
            self.assertTrue(
                any(color in indicator for color in NEUTRAL_COLORS),
                f"{where}: focus indicator is not a neutral token: {indicator!r}",
            )


if __name__ == "__main__":
    unittest.main()
