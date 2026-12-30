"""Terminal Chat view follows the open-canvas t3-code style."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function(src, name):
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    depth, j = 0, src.find("{", i)
    while j < len(src):
        ch = src[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


def _top_rules(css):
    """Yield (selector list, declarations) for top-level rules, skipping @-rule blocks."""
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
            continue
        yield [x.strip() for x in head.split(",")], body


def _rule(css, selector):
    """Return the declarations of every top-level rule containing this exact selector."""
    found = []
    for selectors, body in _top_rules(css):
        if selector in selectors:
            found.append(body)
    if not found:
        raise AssertionError(f"rule not found: {selector}")
    return ";".join(found)


def _media_rules(css, condition):
    """Yield (selector list, declarations) directly inside a matching @media block."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    marker = "@media" + condition.replace(" ", "")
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
        if head.replace(" ", "") == marker:
            for m in re.finditer(r"([^{}]+?)\{([^{}]*)\}", body):
                yield [x.strip() for x in m.group(1).split(",")], m.group(2)


class ChatOpenCanvas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()
        cls.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", cls.html, flags=re.S))

    def test_header_is_open_canvas_single_line_with_ghost_actions(self):
        bar = _rule(self.style, ".termhost.chatmode .tbar")
        self.assertIn("border-bottom:0", bar)
        self.assertIn("flex-wrap:nowrap", bar)
        self.assertIn("display:none", _rule(self.style, ".termhost.chatmode .tbar .ttabs"))
        context = _rule(self.style, ".termhost.chatmode .tbar .tcur")
        self.assertIn("display:flex", context)
        self.assertIn("white-space:nowrap", _rule(self.style, ".termhost.chatmode .tbar .tcur b"))
        actions = _rule(self.style, ".termhost.chatmode .tbar .tctl button")
        self.assertIn("background:transparent", actions)
        self.assertIn("border:0", actions)
        self.assertIn("box-shadow:none", actions)

    def test_composer_floats_on_soft_fade_with_pointer_events(self):
        wrap = _rule(self.style, ".tchat .cbot")
        self.assertIn("position:absolute", wrap)
        self.assertIn("pointer-events:none", wrap)
        self.assertIn("border-top:0", wrap)
        self.assertIn("linear-gradient", wrap)
        self.assertIn("pointer-events:auto", _rule(self.style, ".tchat .cbot>*"))
        self.assertIn("var(--th-in-sh)", _rule(self.style, ".tchat .cin"))
        self.assertTrue(re.search(r'<div class="cbot">.*?<form class="cin">', self.html, re.S), "composer card lives inside the floating wrapper")

    def test_desktop_composer_is_compact_with_ghost_picker_and_round_send(self):
        self.assertIn("flex-wrap:wrap", _rule(self.style, ".tchat .cin"))
        for selector in (".tchat .cin .cadd", ".tchat .cin .tmic"):
            rule = _rule(self.style, selector)
            self.assertIn("background:transparent", rule, selector)
            self.assertIn("border:0", rule, selector)
        self.assertIn("border-radius:50%", _rule(self.style, ".tchat .csend"))
        send = _rule(self.style, ".tchat .csend")
        self.assertIn("width:34px", send)

    def test_coarse_pointer_keeps_44px_targets_and_16px_input(self):
        rules = list(_media_rules(self.style, "(pointer:coarse)"))
        controls = [body for sels, body in rules
                    if {".tchat .cin .cadd", ".tchat .cin .tmic", ".tchat .csend", ".tchat .cdown"} <= set(sels)]
        self.assertTrue(controls, "a general pointer:coarse rule sizes the compact chat controls")
        block = controls[-1]
        for decl in ("width:44px", "height:44px", "min-height:44px"):
            self.assertIn(decl, block)
        inputs = [body for sels, body in rules if ".tchat .cin textarea" in sels]
        self.assertTrue(any("font-size:16px" in b for b in inputs), "chat inputs stay at 16px on touch screens")
        header = [body for sels, body in rules
                  if ".termhost.chatmode .tbar .tctl button" in sels and ".termhost.chatmode .tbar .tcur" in sels]
        self.assertTrue(header and "min-height:44px" in header[-1], "chat header actions keep 44px targets")

    def test_statuses_are_inline_dot_and_short_text(self):
        st = _rule(self.style, ".tchat .cst")
        self.assertIn("background:none", st)
        self.assertIn("box-shadow:none", st)
        self.assertIn("width:auto", st)
        self.assertNotIn("color-mix", st)
        state = _function(self.html, "chatState")
        self.assertIn('state==="done"', state)
        self.assertIn('Done "+esc(when)', state)
        self.assertIn('tdot("done"', state)
        self.assertNotIn('tWho(s)+" is waiting for your answer"', state)
        self.assertIn('s.msg||"Waiting for your answer"', state)

    def test_working_indicator_is_inline_animated_and_reduced_motion_safe(self):
        ty = _rule(self.style, ".typing")
        self.assertIn("background:none", ty)
        self.assertIn("border:0", ty)
        orb = _rule(self.style, ".typing .orb")
        self.assertIn("animation:cpulse", orb)
        rm = re.search(r"@media\(prefers-reduced-motion:reduce\)\{([^}]*\.typing \.orb[^}]*)\}", self.style)
        self.assertIsNotNone(rm, "reduced motion disables the working orb animation")
        self.assertIn("animation:none", rm.group(1))
        self.assertIn('<span class="orb" aria-hidden="true"></span>', self.html)
        self.assertIn('who+" is working…"', _function(self.html, "chatTyping"))

    def test_design_note_matches_the_real_ago_label(self):
        with open(os.path.join(ROOT, "DESIGN.md"), encoding="utf-8") as f:
            doc = f.read()
        self.assertIn("Done 2 h ago", doc)
        self.assertNotIn("Done 2h ago", doc)
        self.assertIn("border-bottom: 0", doc)
        self.assertIn("pointer-events: none", doc)


if __name__ == "__main__":
    unittest.main()
