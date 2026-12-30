"""Chat view follows the open-canvas style: no divider bars, floating composer, discreet inline statuses."""
import json
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _parse_css(css, ctx=()):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    i, n = 0, len(css)
    while i < n:
        start = i
        while i < n and css[i] not in "{;}":
            i += 1
        if i >= n:
            break
        if css[i] in ";}":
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
            if head.startswith("@media"):
                norm = re.sub(r"\s+", " ", head)
                yield from _parse_css(body, ctx + (norm,))
            continue
        for sel in head.split(","):
            yield ctx, sel.strip(), body


def _decls(body):
    out = {}
    for decl in body.split(";"):
        if ":" not in decl:
            continue
        prop, val = decl.split(":", 1)
        out[prop.strip()] = val.replace("!important", "").strip()
    return out


def _rules(html):
    style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
    return list(_parse_css(style))


def _matching(rules, selector_part, media=None):
    found = []
    for ctx, sel, body in rules:
        if selector_part not in sel:
            continue
        if media is not None:
            if not any(re.fullmatch(media, c) for c in ctx):
                continue
        found.append((ctx, sel, _decls(body)))
    return found


def _function(src, name):
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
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


class ChatOpenCanvas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()
        cls.rules = _rules(cls.html)

    def test_header_is_single_line_open_canvas_with_ghost_actions(self):
        bar = _matching(self.rules, ".termhost.chatmode .tbar")
        self.assertTrue(any("border-bottom" in d and d["border-bottom"] == "0" for _, _, d in bar))
        self.assertTrue(any(d.get("flex-wrap") == "nowrap" for _, _, d in bar), "chat header stays on one line")
        tabs = _matching(self.rules, ".termhost.chatmode .tbar .ttabs")
        self.assertTrue(any(d.get("display") == "none" for _, _, d in tabs), "the multi-tab strip is hidden in chat")
        cur = _matching(self.rules, ".termhost.chatmode .tbar .tcur")
        self.assertTrue(any(d.get("display") == "flex" for _, _, d in cur), "the current terminal is the single-line context")
        actions = _matching(self.rules, ".termhost.chatmode .tbar .tctl button")
        self.assertTrue(actions and any(d.get("background") == "transparent" and d.get("box-shadow") == "none" for _, _, d in actions))
        self.assertRegex(self.html, r'class="tadd tnew"')

    def test_composer_floats_on_soft_fade_with_pointer_events_and_token_shadow(self):
        self.assertRegex(self.html, r'<div class="cfoot">\s*<div class="cst"')
        foot = _matching(self.rules, ".tchat .cfoot")
        self.assertTrue(foot and any(d.get("pointer-events") == "none" and d.get("border-top") == "0"
                                     and "linear-gradient" in d.get("background", "") for _, _, d in foot))
        card = _matching(self.rules, ".tchat .cin")
        self.assertTrue(card and any(d.get("pointer-events") == "auto" and d.get("box-shadow") == "var(--th-in-sh)"
                                     for _, _, d in card))
        self.assertFalse(any("border-top" in d and d["border-top"] not in ("0", "none")
                             for _, _, d in card), "the composer has no divider")

    def test_desktop_composer_single_row_and_stacks_on_mobile(self):
        card = _matching(self.rules, ".tchat .cin")
        self.assertTrue(any(d.get("flex-wrap") == "nowrap" for _, _, d in card), "desktop composer is single-row")
        add = _matching(self.rules, ".tchat .cin .cadd")
        self.assertTrue(add and any(d.get("background") == "transparent" and d.get("border") == "0"
                                    for _, _, d in add), "composer attach/picker is a borderless ghost button")
        mobile = _matching(self.rules, ".tchat .cin textarea")
        self.assertTrue(any(any(re.fullmatch(r"@media\s*\(max-width:\s*(?:[1-6]\d\d)px\)", c) for c in ctx)
                            and (d.get("flex", "").endswith("100%") or d.get("flex-basis") == "100%")
                            for ctx, _, d in mobile), "mobile composer stacks the textarea above actions")

    def test_statuses_are_inline_and_not_boxed_cards(self):
        cst = _matching(self.rules, ".tchat .cst")
        self.assertTrue(cst and any(d.get("background") in ("none", "transparent") and d.get("box-shadow") == "none"
                                    for _, _, d in cst), "status line has no boxed card")
        funcs = _function(self.html, "chatState")
        js = funcs + r"""
const TS=[{id:"t1",state:"done",t:Math.floor(Date.now()/1000)-3600,chat:"claude"},
          {id:"t2",state:"wait",msg:"Ready for review",chat:"claude"},
          {id:"t3",state:"busy",chat:"claude"},
          {id:"t4",state:"wait",ask:true,msg:"",chat:"claude"}];
const tWho=()=>"Claude";
const cWho=()=>"Claude";
const ago=()=>"2h ago";
const esc=s=>String(s??"");
const fmtUSD=n=>String(n);
const chatTyping=()=>{}; const chatSidePaint=()=>{}; const chatBtn=()=>{}; const snowBtn=()=>"";
const isPhone=()=>false; const KB={on:false};
const tdot=(k,who="Claude")=>`<i class="ts ${k}" role="img" aria-label="${who}"></i>`;
function mk(id){
  const els={".cst":{innerHTML:""},".cqu":{innerHTML:"",_h:null},".typing":{}};
  const c={id,el:{querySelector:s=>els[s]},ta:{disabled:false,placeholder:""},btn:{disabled:false},list:{scrollTop:0,scrollHeight:0},stick:true,top:0};
  chatState(c); return els[".cst"].innerHTML;
}
console.log(JSON.stringify({done:mk("t1"),wait:mk("t2"),busy:mk("t3"),ask:mk("t4")}));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertIn('class="ts done"', got["done"])
        self.assertIn("Done", got["done"])
        self.assertNotIn(">Claude<", got["done"], "done status does not repeat the model name")
        self.assertIn('class="ts wait"', got["wait"])
        self.assertIn("Ready for review", got["wait"])
        self.assertNotIn(">Claude<", got["wait"])
        self.assertEqual(got["busy"], "", "working state uses the inline typing indicator, not the status line")
        self.assertIn("Waiting for your answer", got["ask"])
        self.assertNotIn("Claude is waiting", got["ask"])

    def test_working_indicator_is_inline_animated_and_reduced_motion_safe(self):
        typing = _matching(self.rules, ".typing")
        self.assertTrue(any(d.get("background") in ("none", "transparent") and d.get("box-shadow") == "none"
                            for _, _, d in typing), "working indicator has no boxed banner")
        reduced = [d for ctx, sel, body in self.rules
                   if ".typing i b" in sel and any(re.search(r"prefers-reduced-motion:\s*reduce", c) for c in ctx)
                   for d in [_decls(body)]]
        self.assertTrue(any(d.get("animation") == "none" for d in reduced))
        self.assertIn('ty.querySelector(".wt").textContent=who+" is working…"', self.html)

    def test_coarse_pointer_keeps_44px_targets_and_16px_inputs(self):
        coarse = "^@media\\s*\\(\\s*pointer\\s*:\\s*coarse\\s*\\)$"
        for selector in (".tchat .cin .cadd", ".tchat .cin .tmic", ".tchat .csend", ".tchat .cst button",
                         ".tcomp .tsend", ".termhost.chatmode .tbar .tcur"):
            rules = _matching(self.rules, selector, coarse)
            self.assertTrue(any(d.get("min-height") == "44px" for _, _, d in rules),
                            f"{selector} needs a 44px touch target on coarse pointers")
        for selector in (".tchat .cin textarea", ".tcomp textarea"):
            rules = _matching(self.rules, selector, coarse)
            self.assertTrue(any(d.get("font-size") == "16px" and d.get("min-height") == "44px"
                                for _, _, d in rules), f"{selector} needs 16px text and 44px height on coarse pointers")

    def test_design_doc_has_matching_chat_view_note(self):
        with open(os.path.join(ROOT, "DESIGN.md"), encoding="utf-8") as f:
            doc = f.read()
        self.assertIn("## Chat view", doc)
        note = doc.split("## Chat view", 1)[1].lower()
        self.assertIn("border-bottom: 0", note)
        self.assertIn("pointer-events: none", note)
        self.assertIn("inline", note)


if __name__ == "__main__":
    unittest.main()
