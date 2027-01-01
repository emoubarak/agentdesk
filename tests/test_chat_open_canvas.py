"""Chat view open-canvas layout: ghost header actions, floating composer, inline statuses, touch rules."""
import json
import os
import re
import subprocess
import unittest
from html.parser import HTMLParser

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


def _split_selectors(head):
    out, buf, depth = [], [], 0
    for ch in head:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [x for x in out if x]


def _rules(css, media=None):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    i, n = 0, len(css)
    while i < n:
        while i < n and css[i] in " \t\r\n;":
            i += 1
        if i >= n:
            break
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
            if head.startswith("@media"):
                yield from _rules(body, head)
            continue
        for sel in _split_selectors(head):
            yield media, sel, body


def _parse_compound(part):
    if any(ch in part for ch in "[]+~|"):
        return None
    tokens = re.findall(r":not\([^)]*\)|::?[A-Za-z-]+|\.[\w-]+|\*|[A-Za-z][\w-]*", part)
    if "".join(tokens) != part:
        return None
    tag = None
    classes = set()
    nots = []
    pseudos = []
    ids = 0
    cls_spec = 0
    for tok in tokens:
        if tok.startswith(":not("):
            inner = tok[5:-1].strip()
            if inner.startswith(".") and re.fullmatch(r"\.[\w-]+", inner):
                nots.append(("class", inner[1:]))
                cls_spec += 1
            elif inner.startswith("#") and re.fullmatch(r"#[\w-]+", inner):
                nots.append(("id", inner[1:]))
                ids += 1
            else:
                return None
        elif tok.startswith("::"):
            return None
        elif tok.startswith(":"):
            name = tok[1:]
            if name not in ("hover", "focus-visible"):
                return None
            pseudos.append(name)
            cls_spec += 1
        elif tok.startswith("."):
            classes.add(tok[1:])
            cls_spec += 1
        elif tok == "*":
            continue
        else:
            if tag is not None:
                return None
            tag = tok
    return {"tag": tag, "classes": classes, "nots": nots, "pseudos": pseudos,
            "spec": (ids, cls_spec, 1 if tag else 0)}


def _chain_matches_selector(selector, chain, hovered=False):
    selector = selector.strip()
    tokens = re.findall(r">|[^\s>]+", selector)
    parts, comb = [], " "
    for tok in tokens:
        if tok == ">":
            comb = ">"
            continue
        c = _parse_compound(tok)
        if c is None:
            return None
        parts.append((comb, c))
        comb = " "
    if not parts:
        return None
    parts[0] = (" ", parts[0][1])
    spec = [0, 0, 0]
    for _, c in parts:
        for k in range(3):
            spec[k] += c["spec"][k]

    def compound_ok(c, tag, classes, hover):
        if c["tag"] and c["tag"] != tag:
            return False
        if not c["classes"].issubset(classes):
            return False
        for kind, val in c["nots"]:
            if kind == "class" and val in classes:
                return False
        for p in c["pseudos"]:
            if p == "hover" and not hover:
                return False
        return True

    def match_from(idx, depth):
        if idx < 0:
            return True
        comb, c = parts[idx]
        tag, classes = chain[depth]
        if not compound_ok(c, tag, classes, hovered):
            return False
        if idx == 0:
            return True
        if comb == ">":
            return depth + 1 < len(chain) and match_from(idx - 1, depth + 1)
        for up in range(depth + 1, len(chain)):
            if match_from(idx - 1, up):
                return True
        return False

    return tuple(spec) if match_from(len(parts) - 1, 0) else None


def _media_included(media, ctx):
    if media is None:
        return True
    low = media.lower()
    if "prefers-reduced-motion" in low:
        return bool(ctx.get("reduced"))
    exact_coarse = "pointer:coarse" in low and "max-width" not in low and "max-device-height" not in low
    if exact_coarse:
        return bool(ctx.get("coarse"))
    if "pointer:coarse" in low:
        return bool(ctx.get("coarse") and ctx.get("mobile"))
    if "max-width" in low or "max-device-height" in low:
        return bool(ctx.get("mobile"))
    if "hover:hover" in low or "pointer:fine" in low:
        return bool(ctx.get("fine_hover", True))
    return True


def _cascade(style, chain, props, ctx=None, hovered=False):
    ctx = ctx or {}
    matched = []
    order = 0
    for media, sel, body in _rules(style):
        if not _media_included(media, ctx):
            continue
        order += 1
        spec = _chain_matches_selector(sel, chain, hovered=hovered)
        if spec is None:
            continue
        for decl in body.split(";"):
            if ":" not in decl:
                continue
            prop, raw = [x.strip() for x in decl.split(":", 1)]
            if prop not in props:
                continue
            important = raw.endswith("!important")
            val = raw[:-len("!important")].strip() if important else raw
            matched.append(((1 if important else 0, spec, order), prop, val))
    out = {}
    for _, prop, val in sorted(matched):
        out[prop] = val
    return out


class _Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    @property
    def classes(self):
        return set((self.attrs.get("class") or "").split())

    def descendants(self):
        for ch in self.children:
            yield ch
            yield from ch.descendants()

    def find(self, cls):
        return [n for n in self.descendants() if cls in n.classes]

    def ancestor(self, cls):
        p = self.parent
        while p is not None:
            if cls in p.classes:
                return p
            p = p.parent
        return None


class _TreeParser(HTMLParser):
    VOID = {"input", "br", "hr", "img", "meta", "link"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.root = _Node("root", [])
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = _Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in self.VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        n = _Node(tag, attrs, self.cur)
        self.cur.children.append(n)

    def handle_endtag(self, tag):
        p = self.cur
        while p is not None and p.tag != tag:
            p = p.parent
        if p is not None and p.parent is not None:
            self.cur = p.parent


class ChatOpenCanvas(unittest.TestCase):
    def _html(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            return f.read()

    def _style(self, html):
        return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))

    def _template_tree(self, html):
        i = html.find('function chatOf(')
        self.assertGreaterEqual(i, 0)
        j = html.find("el.innerHTML=`", i)
        self.assertGreaterEqual(j, 0)
        start = j + len("el.innerHTML=`")
        end = html.find("`;", start)
        self.assertGreater(end, start)
        tpl = html[start:end]
        tpl = re.sub(r"\$\{[^{}]*\}", "X", tpl)
        parser = _TreeParser()
        parser.feed(tpl)
        return parser.root, tpl

    def test_chat_header_is_open_canvas_with_ghost_actions(self):
        html = self._html()
        style = self._style(html)
        self.assertIn('talkbar ghost', html)
        self.assertRegex(html, r'class="tadd tcside ghost"')
        self.assertRegex(html, r'class="tadd ghost" data-tnotif')

        chain_bar = [("div", {"tbar"}), ("div", {"termhost", "chatmode"})]
        head = _cascade(style, chain_bar, {"border-bottom", "flex-wrap"}, {"fine_hover": False})
        self.assertEqual(head.get("border-bottom"), "0", "chat header keeps no bottom divider")
        self.assertEqual(head.get("flex-wrap"), "nowrap", "chat header stays on one line")

        chain_tabs = [("div", {"ttabs"}), ("div", {"tbar"}), ("div", {"termhost", "chatmode"})]
        tabs = _cascade(style, chain_tabs, {"flex-wrap"}, {"fine_hover": False})
        self.assertEqual(tabs.get("flex-wrap"), "nowrap", "header tabs stay single-line in chat view")

        for classes in ({"tadd", "talkbar", "ghost"}, {"tadd", "tnew"}, {"tadd", "tcside", "ghost"}):
            chatbar = [("div", {"termhost", "chatmode"}), ("div", {"tbar"}), ("div", {"tctl"}),
                       ("div", {"tctlr"}), ("button", classes)]
            ghost = _cascade(style, list(reversed(chatbar)), {"background", "border", "box-shadow"}, {"fine_hover": False})
            self.assertEqual(ghost.get("background"), "transparent", "chat header ghost action is borderless/transparent")
            self.assertEqual(ghost.get("border"), "0", "chat header ghost action has no glass border")
            self.assertEqual(ghost.get("box-shadow"), "none", "chat header ghost action has no glass shadow")
            ghost_hover = _cascade(style, list(reversed(chatbar)), {"background", "color"},
                                   {"fine_hover": True}, hovered=True)
            self.assertEqual(ghost_hover.get("background"), "var(--th-tint)", "ghost actions highlight on hover")
            self.assertEqual(ghost_hover.get("color"), "var(--th-fg)")

        active = [("div", {"termhost", "chatmode"}), ("div", {"tbar"}), ("div", {"tctl"}),
                  ("div", {"tctlr"}), ("button", {"tadd", "talkbar", "ghost", "on"})]
        for hovered in (False, True):
            on = _cascade(style, list(reversed(active)), {"background", "color"},
                          {"fine_hover": hovered}, hovered=hovered)
            self.assertEqual(on.get("background"), "var(--th-bad)", "active voice button keeps its red state")
            self.assertEqual(on.get("color"), "var(--th-bg)", "active voice button text stays legible")

    def test_composer_floats_over_canvas_fade(self):
        html = self._html()
        style = self._style(html)
        root, _ = self._template_tree(html)
        cbots = root.find("cbot")
        self.assertEqual(len(cbots), 1, "chat composer has a floating bottom wrapper")
        cbot = cbots[0]
        for cls in ("cin", "cst", "cqu", "claunch"):
            self.assertTrue(cbot.find(cls), f".{cls} sits inside .cbot")
        pops = root.find("cpop")
        self.assertEqual(len(pops), 1)
        self.assertIsNone(pops[0].ancestor("cbot"), ".cpop stays outside .cbot so its positioning tracks .cmain")
        self.assertIsNotNone(pops[0].ancestor("cmain"))
        cadds = root.find("cadd")
        self.assertTrue(cadds and "ghost" in cadds[0].classes, "file picker is a ghost button")
        self.assertTrue(cadds[0].ancestor("cbot"), "composer stays in the floating wrapper")

        chain_cbot = [("div", {"tchat"}), ("div", {"cmain"}), ("div", {"cbot"})]
        cbot_css = _cascade(style, list(reversed(chain_cbot)),
                            {"position", "bottom", "pointer-events", "border-top", "background"}, {"fine_hover": False})
        self.assertEqual(cbot_css.get("position"), "absolute")
        self.assertEqual(cbot_css.get("bottom"), "0")
        self.assertEqual(cbot_css.get("pointer-events"), "none", "wrapper lets clicks through")
        self.assertEqual(cbot_css.get("border-top"), "0", "no divider above the floating composer")
        self.assertIn("linear-gradient", cbot_css.get("background", ""), "soft fade behind the composer")

        chain_cin = [("div", {"tchat"}), ("div", {"cmain"}), ("div", {"cbot"}), ("form", {"cin"})]
        cin_css = _cascade(style, list(reversed(chain_cin)),
                           {"pointer-events", "box-shadow", "border-top", "flex-wrap"}, {"fine_hover": False})
        self.assertEqual(cin_css.get("pointer-events"), "auto", "the composer card stays interactive")
        self.assertEqual(cin_css.get("box-shadow"), "var(--th-in-sh)", "composer shadow uses the theme token")
        self.assertEqual(cin_css.get("border-top"), "0")
        self.assertEqual(cin_css.get("flex-wrap"), "nowrap", "desktop composer is one compact row when single-line")

        mobile = _cascade(style, list(reversed(chain_cin)), {"flex-wrap"},
                          {"mobile": True, "coarse": True, "fine_hover": False})
        self.assertEqual(mobile.get("flex-wrap"), "wrap", "narrow mobile lets the composer wrap cleanly")

        chain_cadd = chain_cin + [("button", {"cadd", "ghost"})]
        cadd_css = _cascade(style, list(reversed(chain_cadd)),
                            {"background", "border", "box-shadow"}, {"fine_hover": False})
        self.assertEqual(cadd_css.get("background"), "transparent")
        self.assertEqual(cadd_css.get("border"), "0")
        self.assertEqual(cadd_css.get("box-shadow"), "none")

        chain_send = chain_cin + [("button", {"csend"})]
        send_css = _cascade(style, list(reversed(chain_send)), {"border-radius"}, {"fine_hover": False})
        self.assertEqual(send_css.get("border-radius"), "50%", "send/stop button is round")

    def test_coarse_pointer_keeps_44px_targets_and_16px_inputs(self):
        style = self._style(self._html())
        chain_cadd = [("div", {"tchat"}), ("div", {"cmain"}), ("div", {"cbot"}), ("form", {"cin"}),
                      ("button", {"cadd", "ghost"})]
        cadd = _cascade(style, list(reversed(chain_cadd)), {"min-height"}, {"coarse": True, "fine_hover": False})
        self.assertEqual(cadd.get("min-height"), "44px")
        chain_send = chain_cadd[:-1] + [("button", {"csend"})]
        send = _cascade(style, list(reversed(chain_send)), {"min-height"}, {"coarse": True, "fine_hover": False})
        self.assertEqual(send.get("min-height"), "44px")
        chain_ta = chain_cadd[:-1] + [("textarea", set())]
        ta = _cascade(style, list(reversed(chain_ta)), {"font-size"}, {"coarse": True, "fine_hover": False})
        self.assertEqual(ta.get("font-size"), "16px", "inputs stay 16px on touch to avoid zoom")

        exact = [sel + "{" + body + "}" for media, sel, body in _rules(style)
                 if media and "pointer:coarse" in media.lower()
                 and "max-width" not in media.lower() and "max-device-height" not in media.lower()]
        blob = "\n".join(exact)
        self.assertRegex(blob, r"\.tchat\s+\.cin\s+textarea\s*\{[^}]*font-size\s*:\s*16px")
        self.assertRegex(blob, r"\.tchat\s+\.cin\s+\.cadd[^{]*\{[^}]*min-height\s*:\s*44px")

    def test_statuses_and_working_indicator_are_inline(self):
        html = self._html()
        style = self._style(html)
        chain_cst = [("div", {"tchat"}), ("div", {"cmain"}), ("div", {"cbot"}), ("div", {"cst"})]
        cst = _cascade(style, list(reversed(chain_cst)), {"background", "box-shadow", "border"}, {"fine_hover": False})
        self.assertEqual(cst.get("background"), "none", "quiet status has no boxed card")
        self.assertEqual(cst.get("box-shadow"), "none")
        self.assertEqual(cst.get("border"), "0")

        chain_typing = [("div", {"tchat"}), ("div", {"cmain"}), ("div", {"cl"}), ("div", {"typing"})]
        typing = _cascade(style, list(reversed(chain_typing)), {"background", "box-shadow"}, {"fine_hover": False})
        self.assertIsNone(typing.get("background"), "working indicator is inline, not a banner")
        self.assertIsNone(typing.get("box-shadow"))
        self.assertRegex(style, r"@media\(prefers-reduced-motion:reduce\)\{[^}]*\.typing\s+i\s+b\{[^}]*animation\s*:\s*none")

        func = _function(html, "chatState")
        js = r"""
const TS=[]; const KB={on:false}; const isPhone=()=>false;
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const ago=d=>"2 h ago"; const snowBtn=()=>""; const launchHtml=()=>"";
const cWho=s=>s.agent||"Claude"; const tWho=s=>s.agent||"Claude";
const tdot=(k,who)=>k?`<i class="ts ${k}"></i>`:""; const tstate=s=>s.state; const bgText=()=>"";
const askOn=c=>!!(c.dlg||c.lost); const chatTyping=()=>{}; const chatBtn=()=>{}; const chatSidePaint=()=>{};
const document={activeElement:null};
function mk(){const st={innerHTML:"",_h:null};const q={innerHTML:"",_h:null};
  return {id:"t1",el:{querySelector:s=>s===".cst"?st:q,classList:{toggle(){}}},ta:{disabled:false,placeholder:""},btn:{disabled:false},list:{scrollTop:0,scrollHeight:0},stick:true,st,q}}
""" + func + r"""
const out={};
TS.length=0; TS.push({id:"t1",state:"done",t:Date.now()-7200000,agent:"Claude",kind:"claude-ask"});
let c=mk(); chatState(c); out.done=c.st.innerHTML;
TS.length=0; TS.push({id:"t1",state:"wait",ask:false,agent:"opencode",kind:"opencode"});
c=mk(); chatState(c); out.quiet=c.st.innerHTML;
TS.length=0; TS.push({id:"t1",state:"wait",ask:true,msg:"Claude veut lancer Bash",agent:"Claude",kind:"claude-ask"});
c=mk(); chatState(c); out.ask=c.st.innerHTML;
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        self.assertIn('class="ts done"', got["done"])
        self.assertIn("Done 2 h ago", got["done"])
        self.assertNotIn("Claude", got["done"], "ended status does not repeat the model name")
        self.assertIn('class="ts wait"', got["quiet"])
        self.assertIn("Waiting for you", got["quiet"])
        self.assertNotIn("opencode", got["quiet"], "quiet status does not repeat the model name")
        self.assertIn("Claude veut lancer Bash", got["ask"])
        self.assertNotIn("<button", got["ask"], "answered in the chat, not in the terminal view")

    def test_design_doc_has_open_canvas_note(self):
        with open(os.path.join(ROOT, "DESIGN.md"), encoding="utf-8") as f:
            doc = f.read()
        self.assertRegex(doc, r"(?i)open[- ]canvas")
        self.assertRegex(doc, r"(?i)chat view")
        self.assertRegex(doc, r"(?i)ghost")
        self.assertRegex(doc, r"prefers-reduced-motion")


if __name__ == "__main__":
    unittest.main()
