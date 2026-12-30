"""Chat view follows the open-canvas style: floating header/composer, inline statuses, 44px touch targets."""
import json
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _style(html):
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))


def _rules(css, media=()):
    """Yield (media_conditions, selector_head, declarations_body) for style rules inside @media blocks."""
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
            if head.startswith("@media"):
                yield from _rules(body, media + (head[len("@media"):].strip(),))
            elif head.startswith("@supports") or head.startswith("@layer"):
                yield from _rules(body, media)
            continue
        yield media, head, body


def _decls(body):
    out = {}
    for part in body.split(";"):
        if ":" not in part:
            continue
        prop, val = [x.strip() for x in part.split(":", 1)]
        out[prop] = val.replace("!important", "").strip()
    return out


def _selectors(head):
    return [s.strip() for s in head.split(",") if s.strip()]


def _media_branch_matches(branch, ctx):
    b = re.sub(r"\s+", "", branch.lower())
    if "pointer:coarse" in b and not ctx["coarse"]:
        return False
    if "pointer:fine" in b:
        return False
    if "prefers-reduced-motion:reduce" in b and not ctx.get("reduced"):
        return False
    if "hover:hover" in b and not ctx.get("hover"):
        return False
    m = re.search(r"max-width:(\d+)px", b)
    if m and ctx["width"] > int(m.group(1)):
        return False
    m = re.search(r"max-device-height:(\d+)px", b)
    if m and ctx.get("height", 900) > int(m.group(1)):
        return False
    return True


def _media_matches(media, ctx):
    for prelude in media:
        branches = [x for x in prelude.split(",") if x.strip()]
        if not any(_media_branch_matches(x, ctx) for x in branches):
            return False
    return True


def _compound_matches(part, tag, classes):
    if any(ch in part for ch in ":#[]+~"):
        return None
    found = False
    for token in re.findall(r"[*]|[A-Za-z][\w-]*|\.[\w-]+", part):
        if token == "*":
            continue
        if token.startswith("."):
            if token[1:] not in classes:
                return False
            found = True
        elif token != tag:
            return False
        else:
            found = True
    return found and "".join(re.findall(r"[*]|[A-Za-z][\w-]*|\.[\w-]+", part)) == part


def _selector_matches(selector, chain):
    selector = selector.strip()
    if any(ch in selector for ch in ",:[]+~"):
        return False
    tokens = re.findall(r">|[^\s>]+", selector)
    parts, comb = [], " "
    for tok in tokens:
        if tok == ">":
            comb = ">"
            continue
        parts.append((comb, tok))
        comb = " "
    if not parts or parts[0][0] == ">":
        return False
    parts[0] = (" ", parts[0][1])

    def rec(idx, depth):
        if idx < 0:
            return True
        comb, compound = parts[idx]
        tag, classes = chain[depth]
        if not _compound_matches(compound, tag, classes):
            return False
        if idx == 0:
            return True
        if comb == ">":
            return depth > 0 and rec(idx - 1, depth - 1)
        return any(rec(idx - 1, up) for up in range(depth - 1, -1, -1))

    return bool(chain) and rec(len(parts) - 1, len(chain) - 1)


def _specificity(selector):
    ids = len(re.findall(r"#[\w-]+", selector))
    classes = len(re.findall(r"\.[\w-]+", selector))
    tags = len(re.findall(r"(?:^|[\s>])[A-Za-z][\w-]*", selector))
    return ids, classes, tags


def _computed(parsed, chain, prop, ctx):
    best = None
    value = None
    for order, (media, head, body) in enumerate(parsed):
        if not _media_matches(media, ctx):
            continue
        decls = _decls(body)
        if prop not in decls:
            continue
        for sel in _selectors(head):
            if not _selector_matches(sel, chain):
                continue
            key = (_specificity(sel), order)
            if best is None or key > best:
                best = key
                value = decls[prop]
    return value


def _rule_for(parsed, selector):
    out = {}
    for media, head, body in parsed:
        if media:
            continue
        if selector in _selectors(head):
            out.update(_decls(body))
    return out


def _function(src, name):
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    while j < len(src):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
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
        cls.css = _style(cls.html)
        cls.parsed = list(_rules(cls.css))

    def test_header_is_open_canvas_single_line_with_ghost_actions(self):
        bar = _rule_for(self.parsed, ".termhost.chatmode .tbar")
        self.assertEqual(bar.get("border-bottom"), "0", "chat header has no divider bar")
        self.assertIn("gradient", bar.get("background", ""), "chat header fades softly into the canvas")
        self.assertEqual(bar.get("pointer-events"), "none")

        tabs = _rule_for(self.parsed, ".termhost.chatmode .tbar .ttabs")
        self.assertEqual(tabs.get("display"), "none", "chat header keeps concise single-line context")
        ctx = _rule_for(self.parsed, ".termhost.chatmode .tbar .tcur")
        self.assertEqual(ctx.get("display"), "flex", "single-line context row is shown")
        self.assertEqual(bar.get("flex-wrap"), "nowrap", "chat header context stays on one line")
        title = _rule_for(self.parsed, ".termhost.chatmode .tbar .tcur b")
        self.assertEqual(title.get("white-space"), "nowrap")
        self.assertEqual(title.get("text-overflow"), "ellipsis")
        self.assertIn("tadd tcside ghost", self.html, "chat-info action is a ghost button")
        ghost = _rule_for(self.parsed, ".termhost.chatmode .tbar .tctl .ghost")
        self.assertIn("border", ghost)
        self.assertEqual(ghost.get("border"), "0")
        self.assertEqual(ghost.get("background"), "transparent")

    def test_composer_floats_over_fade_with_pointer_events_and_token_shadow(self):
        self.assertIn('<div class="cbot"><div class="cst"', self.html, "chat bottom area is wrapped in .cbot")
        self.assertRegex(self.html, r'(?s)<div class="cbot">.*?<form class="cin">.*?</form></div>', "composer lives in the floating bottom wrapper")

        bot = _rule_for(self.parsed, ".tchat .cbot")
        self.assertEqual(bot.get("position"), "absolute")
        self.assertEqual(bot.get("bottom"), "0")
        self.assertEqual(bot.get("pointer-events"), "none")
        self.assertIn("gradient", bot.get("background", ""))
        self.assertNotIn("border-top", bot)
        card = _rule_for(self.parsed, ".tchat .cbot .cin")
        self.assertEqual(card.get("pointer-events"), "auto", "only the composer card catches clicks")

        cin = _rule_for(self.parsed, ".tchat .cin")
        self.assertEqual(cin.get("box-shadow"), "var(--th-in-sh)", "composer shadow uses the CSS token")
        self.assertEqual(cin.get("border"), "0")
        self.assertNotIn("border-top", cin)
        self.assertEqual(cin.get("pointer-events"), "auto")

    def test_command_popup_is_positioned_against_cmain_not_cbot(self):
        fn = _function(self.html, "chatOf")
        start = fn.find('<div class="cbot">')
        self.assertGreaterEqual(start, 0, "chat bottom wrapper exists in chatOf")
        depth, i, n = 0, start, len(fn)
        end = None
        while i < n:
            if fn.startswith("<div", i):
                depth += 1
                i += 4
            elif fn.startswith("</div>", i):
                depth -= 1
                i += 6
                if depth == 0:
                    end = i
                    break
            else:
                i += 1
        self.assertIsNotNone(end, "balanced .cbot wrapper in chatOf")
        cbot = fn[start:end]
        self.assertNotIn('<div class="cpop"', cbot, ".cpop is not nested inside .cbot")
        pop = fn.find('<div class="cpop"')
        self.assertGreater(pop, end, ".cpop comes after .cbot as a direct child of .cmain")
        cmain = _rule_for(self.parsed, ".tchat .cmain")
        self.assertEqual(cmain.get("position"), "relative", ".cmain is the positioned ancestor of .cpop")
        self.assertIsNone(_rule_for(self.parsed, ".tchat .cbot .cpop") or None)
        pop_rule = _rule_for(self.parsed, ".tchat .cpop")
        self.assertEqual(pop_rule.get("position"), "absolute")
        self.assertIn("var(--cinh", pop_rule.get("bottom", ""))

    def test_desktop_composer_is_compact_single_row_with_ghost_picker_and_round_send(self):
        self.assertIn('class="cadd ghost"', self.html, "attachment picker is a borderless ghost button")
        cadd = _rule_for(self.parsed, ".tchat .cin .cadd")
        self.assertEqual(cadd.get("background"), "transparent")
        self.assertEqual(cadd.get("border"), "0")
        send = _rule_for(self.parsed, ".tchat .csend")
        self.assertEqual(send.get("border-radius"), "50%")
        self.assertEqual(send.get("width"), "34px")
        self.assertEqual(send.get("height"), "34px")
        # Narrow mobile touch keeps 16px input text.
        mobile_input = any(
            any("max-width:800px" in m for m in media)
            and ".tchat .cin textarea" in _selectors(head)
            and _decls(body).get("font-size") == "16px"
            for media, head, body in self.parsed
        )
        self.assertTrue(mobile_input, "narrow touch composer input stays 16px")

    def test_statuses_are_inline_dot_and_short_text_without_card_or_model_name(self):
        st = _rule_for(self.parsed, ".tchat .cst")
        self.assertIn(st.get("background"), ("none", "transparent"))
        self.assertIn(st.get("box-shadow", "none"), ("none", "transparent"))
        self.assertIn(st.get("border-radius", "0"), ("0", "0px"))
        self.assertEqual(st.get("width"), "auto", "status line is not a full-width boxed card")

        fn = _function(self.html, "chatState")
        js = r"""
const TS=[{id:"t1",chat:"claude",state:"done",t:1792280200,msg:""}];
const TSTATE={busy:"is working",wait:"is waiting for you",done:"has finished"};
const tWho=s=>"Claude", cWho=s=>"Claude", ago=d=>"5 min ago";
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const tdot=(k,who="Claude")=>`<i class="ts ${k}" role="img" aria-label="${who} ${TSTATE[k]}"></i>`;
const KB={on:false}, isPhone=()=>false;
const snowBtn=s=>'<button class="snow">Send now</button>';
const chatBtn=()=>{}, chatTyping=()=>{}, chatSidePaint=()=>{};
const make=()=>{
  const st={innerHTML:""}, q={innerHTML:"",_h:undefined};
  const btn={disabled:false,classList:{contains:()=>false}};
  const ta={disabled:false,placeholder:""};
  const list={scrollTop:0,scrollHeight:0};
  return {id:"t1",el:{querySelector:s=>s===".cst"?st:s===".cqu"?q:null},ta,btn,stick:false,list,__st:st};
};
const out={};
let c=make(); chatState(c); out.done=c.__st.innerHTML;
TS[0].state="wait"; TS[0].ask=false; TS[0].msg=""; c=make(); chatState(c); out.wait=c.__st.innerHTML;
TS[0].ask=true; TS[0].msg=""; c=make(); chatState(c); out.ask=c.__st.innerHTML;
TS[0].ask=true; TS[0].msg="Claude veut lancer Bash"; c=make(); chatState(c); out.askMsg=c.__st.innerHTML;
TS[0].state="busy"; TS[0].ask=false; TS[0].msg=""; c=make(); chatState(c); out.busy=c.__st.innerHTML;
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", fn + "\n" + js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        text = lambda h: re.sub(r"<[^>]+>", "", h)
        self.assertIn('class="ts done"', got["done"], "ended status uses a colored dot")
        self.assertIn("Done 5 min ago", text(got["done"]), "ended status is short and time based")
        self.assertNotIn("Claude", text(got["done"]), "ended status does not repeat the model name")
        self.assertIn('class="ts wait"', got["wait"])
        self.assertIn("Waiting for you", text(got["wait"]))
        self.assertNotIn("Claude", text(got["wait"]), "quiet waiting status does not repeat the model name")
        self.assertIn("Waiting for your answer", text(got["ask"]))
        self.assertNotIn("Claude is waiting", text(got["ask"]), "question fallback avoids a model-name reminder")
        self.assertIn("Claude veut lancer Bash", text(got["askMsg"]))
        self.assertEqual(got["busy"], "", "working state uses the inline indicator, not the status line")

    def test_working_indicator_is_subtle_inline_animation_with_reduced_motion(self):
        ty = _rule_for(self.parsed, ".typing")
        self.assertIn(ty.get("background", "none"), ("none", "transparent"))
        self.assertIn(ty.get("box-shadow", "none"), ("none", "transparent"))
        dots = _rule_for(self.parsed, ".typing i b")
        self.assertIn("animation", dots)
        reduced = False
        for media, head, body in self.parsed:
            if any("prefers-reduced-motion:reduce" in m for m in media):
                for sel in _selectors(head):
                    if ".typing i b" in sel and _decls(body).get("animation") == "none":
                        reduced = True
        self.assertTrue(reduced, "reduced-motion turns off the working indicator animation")

    def test_coarse_pointer_effective_targets_are_44px_and_inputs_16px(self):
        contexts = (
            ("coarse tablet", {"coarse": True, "width": 1440, "height": 900}),
            ("390px touch", {"coarse": True, "width": 390, "height": 844}),
        )
        targets = (
            ([("div", {"tchat"}), ("button", {"csend"})], ".tchat .csend"),
            ([("div", {"tchat"}), ("button", {"cdown"})], ".tchat .cdown"),
            ([("div", {"tchat"}), ("div", {"cst"}), ("button", set())], ".tchat .cst button"),
            ([("div", {"tchat"}), ("form", {"cin"}), ("button", {"cadd"})], ".tchat .cin .cadd"),
            ([("div", {"tchat"}), ("form", {"cin"}), ("button", {"tmic"})], ".tchat .cin .tmic"),
            ([("div", {"tchat"}), ("div", {"cmc"})], ".tchat .cmc"),
        )
        for name, ctx in contexts:
            for chain, where in targets:
                self.assertEqual(_computed(self.parsed, chain, "min-height", ctx), "44px", f"{name}: {where} min-height")
            for chain, where in (
                ([("div", {"tchat"}), ("form", {"cin"}), ("textarea", set())], ".tchat .cin textarea"),
                ([("div", {"tcomp"}), ("textarea", set())], ".tcomp textarea"),
            ):
                self.assertEqual(_computed(self.parsed, chain, "font-size", ctx), "16px", f"{name}: {where} font-size")


if __name__ == "__main__":
    unittest.main()
