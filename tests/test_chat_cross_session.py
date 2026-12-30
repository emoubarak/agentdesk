"""A cross-session message has its own chat block: sender name, readable text, no XML or socket address."""
import json
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


class ChatCrossSession(unittest.TestCase):
    def test_cross_session_message_renders_as_its_own_block(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        funcs = "\n".join(_function(html, n) for n in ("chatRender", "chatCross"))
        js = funcs + r"""
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const dirsAdd=()=>{};
const docsRegAdd=()=>{};
const chatU=t=>`<div class="bub">${esc(t)}</div>`;
const msgs={html:"",querySelectorAll:()=>[],insertAdjacentHTML:(_,h)=>{msgs.html+=h},lastElementChild:null};
const c={id:"t1",seen:new Set(),items:[],dirty:false,docs:new Map(),oldR:false,msgs};
const xml='<cross-session-message from="uds:/run/user/1000/cc-socks/abc.sock" from-name="Session Alpha" from-mode="bypass">\nTexte du message\nsur deux lignes\n</cross-session-message>';
chatRender(c,[{id:"1",role:"user",text:xml}]);
const out={crossHtml:msgs.html};
msgs.html="";
chatRender(c,[{id:"2",role:"user",text:"Bonjour"}]);
out.normalHtml=msgs.html;
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout.strip())
        cross, normal = got["crossHtml"], got["normalHtml"]
        self.assertIn('class="cm cross"', cross, "cross-session message has its own block")
        self.assertNotIn('class="cm u"', cross, "it is not shown as a user bubble")
        self.assertIn("Session Alpha", cross, "sender session name is visible")
        self.assertIn("Texte du message\nsur deux lignes", cross, "text keeps its line breaks")
        for hidden in ("cross-session-message", "from=", "from-name", "cc-socks", "/run/user"):
            self.assertNotIn(hidden, cross, f"{hidden} is not shown")
        self.assertIn('class="cm u"', normal, "ordinary user messages keep their bubble")
        self.assertIn("Bonjour", normal)
        style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))
        self.assertRegex(style, r"\.cm\.cross\s*\{", "cross-session block has a dedicated style")
        self.assertRegex(style, r"\.cm\.cross\s+\.crbody\s*\{[^}]*white-space:\s*pre-wrap", "text line breaks are preserved")


if __name__ == "__main__":
    unittest.main()
