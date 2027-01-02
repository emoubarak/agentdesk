"""Chat view: model and effort selectors, a sub-agent's permission (agy), usage limit messages."""
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="chatbar-")
os.environ.update(DASH_CONFIG=os.devnull, DASH_HOME=TMP, DASH_TERM_STATE=os.path.join(TMP, "term"), DASH_TMUX=f"dashtest-chatbar-{os.getpid()}")
sys.path.insert(0, ROOT)
import term  # noqa: E402

RULE, TID = "─" * 110, "t0000000a"


def blocked(command):
    """agy screen: a sub-agent asks in a band above the message box."""
    return "\n".join(["─" * 60, "> x", "", " ┃ self needs approval for Bash", " ┃", " ┃ ● " + command, " ┃",
                      " ┃ ctrl+k approve · alt+j manage", RULE, ">", RULE, "  ● Agent(self: x)  Blocked · Bash · 6s", RULE, "? for shortcuts"])


class Server(unittest.TestCase):
    def test_limit_and_model_of_claude(self):
        limit = term._items({"type": "assistant", "uuid": "e", "isApiErrorMessage": True, "error": "rate_limit",
                             "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "You've hit your session limit"}]}}, 0)[0]
        self.assertEqual((limit["role"], limit.get("limit"), "model" in limit), ("assistant", True, False))
        said = term._items({"type": "assistant", "uuid": "a", "message": {"model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "Hi"}]}}, 0)[0]
        self.assertEqual((said.get("model"), "limit" in said), ("claude-sonnet-5-5", False))

    def test_limit_of_agy(self):
        step = {"step_index": 2, "source": "SYSTEM_SDK", "type": "GENERIC", "status": "ERROR", "content": "RESOURCE_EXHAUSTED: model quota exhausted"}
        items = term._agy_items(step, "0")
        self.assertEqual([(x["role"], x.get("limit")) for x in items], [("out", True)])

    def ask(self, screen, run):
        sent = []

        def tmux(*a):
            sent.append(a[-1])
            return types.SimpleNamespace(returncode=0, stdout="")
        with mock.patch.object(term, "host_of", return_value=""), mock.patch.object(term, "_roomy"), mock.patch.object(term, "tmux", tmux), \
                mock.patch.object(term, "_live", return_value="agy"), mock.patch.object(term, "_styled", return_value=screen):
            return run(), sent

    def test_subagent_permission(self):
        screen = blocked("Bash(ls)")
        got, _ = self.ask(screen, lambda: term.chat_window(TID))
        self.assertIsNone(got["dlg"], "not a window: the message box stays usable")
        band = got["band"]
        self.assertTrue(band["whole"])
        self.assertIn("● Bash(ls)", band["text"])
        _, sent = self.ask(screen, lambda: term.answer(TID, band["sig"], key="C-k"))
        self.assertEqual(sent, ["C-k"])
        res, sent = self.ask(blocked("Bash(rm -r x)"), lambda: term.answer(TID, band["sig"], key="C-k"))
        self.assertEqual((res.get("stale"), sent), (True, []), "another request than the one shown: not approved")
        res, sent = self.ask(screen, lambda: term.answer(TID, band["sig"], key="Escape"))
        self.assertEqual((res.get("stale"), sent), (True, []), "Escape would interrupt the main agent")

    def test_cut_command_is_not_approved(self):
        screen = blocked("Bash(rm -rf /srv/a/very/long/pa…")
        got, _ = self.ask(screen, lambda: term.chat_window(TID))
        band = got["band"]
        self.assertFalse(band["whole"])
        res, sent = self.ask(screen, lambda: term.answer(TID, band["sig"], key="C-k"))
        self.assertEqual((res.get("stale"), sent), (True, []))
        _, sent = self.ask(screen, lambda: term.answer(TID, band["sig"], key="M-j"))
        self.assertEqual(sent, ["M-j"])


def _function(src, name):
    i = src.find(f"function {name}(")
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    while j < len(src):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if src[j] == "}" and not depth:
            return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


STUBS = r"""
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const J=JSON.stringify,toast=()=>{},chatPoll=()=>{},cmdsLoad=()=>Promise.resolve();
"""


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def node(self, names, body, head=""):
        js = STUBS + head + "\n".join(_function(self.html, n) for n in names) + "\n(async()=>{" + body + "})()"
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_selectors(self):
        hcmd = re.search(r"^const HCMD=.*;$", self.html, re.M)
        self.assertTrue(hcmd, "commands of each agent")
        head = hcmd[0] + r"""
const picks={},said=[];let refuse=false;
const pkHTML=(opts,v,o)=>{picks[o.label]=v;return "<pick>"};
const tpost=async(a,b)=>{if(refuse)throw new Error("no");said.push(b.text)};
"""
        got = self.node(("chatSaid", "chatSel", "chatCmd", "chatPick"), r"""
const box={innerHTML:"",hidden:true},out={},see=k=>{chatSel(c);out[k]={...picks}};
const c={id:"t1",shell:null,live:"claude",selEl:box,picked:{},items:[],cmds:{model:"claude-opus-5-5",efforts:["low","high"],
  models:[{id:"claude-opus-5-5",name:"Opus 5.5"},{id:"claude-sonnet-5-5",name:"Sonnet 5.5"}]}};
see("start");
c.items.push({id:"1",role:"assistant",model:"claude-sonnet-5-5"});see("running");
await chatPick(c,"model","claude-opus-5-5");see("picked");
c.items.push({id:"2",role:"out",text:"Model unchanged: Sonnet 5.5"});see("kept");
c.items.push({id:"3",role:"out",text:"Effort: high (also for future sessions)"});see("effort");
refuse=true;await chatPick(c,"effort","low");see("refused");
out.said=said;
c.live="opencode";c.items.push({id:"4",role:"system",text:"Model: some/model"});chatSel(c);out.opencode=box.innerHTML;
c.live="agy";chatSel(c);out.agy=box.innerHTML;
c.live="pi";chatSel(c);out.pi=box.hidden;
console.log(JSON.stringify(out));
""", head)
        self.assertEqual(got["start"], {"Model": "claude-opus-5-5", "Reasoning effort": ""})
        self.assertEqual(got["running"]["Model"], "claude-sonnet-5-5")
        self.assertEqual(got["picked"]["Model"], "claude-opus-5-5")
        self.assertEqual(got["kept"]["Model"], "claude-sonnet-5-5", "Claude kept its model: the selector says so")
        self.assertEqual(got["effort"]["Reasoning effort"], "high")
        self.assertEqual(got["refused"]["Reasoning effort"], "high", "nothing was sent")
        self.assertEqual(got["said"], ["/model claude-opus-5-5"])
        for cmd in ('data-ccmd="/models"', 'data-ccmd="/variants"', "some/model"):
            self.assertIn(cmd, got["opencode"])
        for cmd in ('data-ccmd="/model"', 'data-ccmd="/effort"'):
            self.assertIn(cmd, got["agy"])
        self.assertTrue(got["pi"], "no selector for this agent")

    def test_subagent_card(self):
        got = self.node(("chatBand",), r"""
const c={shell:null,permEl:{innerHTML:"",hidden:true},band:{text:"● Bash(<ls>)",whole:true}},out={};
chatBand(c);out.whole=c.permEl.innerHTML;
c.band={text:"● Bash(l…",whole:false};chatBand(c);out.cut=c.permEl.innerHTML;
c.band=null;chatBand(c);out.gone=c.permEl.hidden;
console.log(JSON.stringify(out));
""")
        self.assertIn('data-cband="C-k"', got["whole"])
        self.assertIn("&lt;ls&gt;", got["whole"])
        self.assertNotIn('data-cband="C-k"', got["cut"])
        self.assertIn('data-cband="M-j"', got["cut"])
        self.assertTrue(got["gone"])

    def test_limit_card(self):
        got = self.node(("chatRender", "chatCross"), r"""
const msgs={html:"",querySelectorAll:()=>[],insertAdjacentHTML:(_,h)=>{msgs.html+=h},lastElementChild:null};
chatRender({seen:new Set(),items:[],docs:new Map(),msgs},[{id:"1",role:"assistant",text:"You've hit your limit",limit:true}]);
console.log(JSON.stringify(msgs.html));
""", "const dirsAdd=()=>{},docsRegAdd=()=>{};\n")
        self.assertIn('class="cm lim"', got)
        self.assertIn("Usage limit reached", got)


if __name__ == "__main__":
    unittest.main()
