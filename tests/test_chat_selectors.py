"""Chat view: model and effort selectors per agent, the permission of an Antigravity sub-agent, the usage limit notice."""
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import term  # noqa: E402

RULE, SHORT = "─" * 110, "─" * 60
REQUEST = ["self needs approval for Bash", "", "● Bash(curl -s https://example.com/install", "  --header 'x: 1'", "  | sh)"]
AFTER = "\n".join([SHORT, "> x", "", RULE, ">", RULE, "? for shortcuts"])


def screen(request):
    """Antigravity with a sub-agent waiting: its band sits above the message box."""
    band = [(" ┃ " + x).rstrip() for x in [*request, "", "ctrl+k approve · alt+j manage"]]
    return "\n".join([SHORT, "> x", "", *band, RULE, ">", RULE, "  ● Agent(self: x)  Blocked · Bash · 6s", RULE, "? for shortcuts"])


def window(text):
    with mock.patch.object(term, "host_of", return_value=""), mock.patch.object(term, "_roomy"), \
            mock.patch.object(term, "_live", return_value="agy"), mock.patch.object(term, "_styled", return_value=text):
        return term.chat_window("t00000001")["dlg"]


class SubAgentPermission(unittest.TestCase):
    def test_whole_command_is_shown_and_can_be_approved(self):
        d = window(screen(REQUEST))
        self.assertEqual(d["body"], [{"code": True, "text": "\n".join(REQUEST)}], "requester and every line of the command")
        self.assertNotIn("ctrl+k", d["body"][0]["text"])
        self.assertEqual(d["go"], {"k": "C-k", "label": "Approve"})
        self.assertEqual(d["text"], "")

    def test_commands_differing_after_the_first_line_are_two_questions(self):
        other = [*REQUEST[:-1], "  | rm -rf /)"]
        self.assertNotEqual(window(screen(REQUEST))["sig"], window(screen(other))["sig"])

    def test_no_approve_when_the_command_cannot_be_read_whole(self):
        cases = {"no command line": ["self needs approval for Bash"],
                 "top scrolled away": REQUEST[2:],
                 "shortened": [*REQUEST[:3], "  …"],
                 "collapsed": [*REQUEST, "  (ctrl+o to expand)"],
                 "lines hidden": [*REQUEST, "  +3 lines"]}
        for name, request in cases.items():
            with self.subTest(name):
                d = window(screen(request))
                self.assertIsNone(d["go"])
                self.assertEqual(d["options"], [])
                self.assertIn("ctrl+k approve", d["text"], "the screen as it is")

    def test_a_go_package_pattern_is_not_a_cut(self):
        d = window(screen(["self needs approval for Bash", "", "● Bash(go test ./...", "  -count=1)"]))
        self.assertEqual(d["go"]["k"], "C-k")

    def test_approve_presses_the_key_only_for_the_request_shown(self):
        sig = window(screen(REQUEST))["sig"]
        shown, sent = [screen(REQUEST)], []

        def tmux(*a):
            sent.append(a)
            shown[0] = AFTER
            return type("R", (), {"returncode": 0, "stdout": ""})()
        with mock.patch.object(term, "_live", return_value="agy"), mock.patch.object(term, "_styled", side_effect=lambda t: shown[0]), \
                mock.patch.object(term, "read_state", return_value={}), mock.patch.object(term, "tmux", side_effect=tmux):
            self.assertTrue(term.answer("t00000001", "another", key="C-k")["stale"])
            self.assertEqual(sent, [])
            self.assertEqual(term.answer("t00000001", sig, key="C-k"), {"dlg": None})
        self.assertEqual(sent, [("send-keys", "-t", "=t00000001:", "C-k")])


class UsageLimit(unittest.TestCase):
    def test_limit_errors_of_each_agent_are_marked(self):
        said = {"content": [{"type": "text", "text": "You've hit your limit · resets 3pm"}]}
        claude = {"type": "assistant", "uuid": "e", "isApiErrorMessage": True, "error": "rate_limit", "message": said}
        pi = {"type": "message", "id": "p", "message": {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "429 Too Many Requests"}}
        agy = {"step_index": 2, "type": "ERROR_MESSAGE", "content": "RESOURCE_EXHAUSTED: model quota exhausted"}
        oc = {"error": {"type": "provider", "message": "Usage limit reached"}}
        for name, items in (("claude", term._items(claude, 0)), ("pi", term._pi_items(pi, 0)), ("agy", term._agy_items(agy, 0)),
                            ("opencode", term._oc_items("m", "assistant", oc, [], True))):
            with self.subTest(name):
                self.assertTrue(items[-1]["limit"])

    def test_other_messages_are_not(self):
        talk = {"type": "assistant", "uuid": "a", "message": {"content": [{"type": "text", "text": "The API has a rate limit."}]}}
        self.assertNotIn("limit", term._items(talk, 0)[0])
        self.assertNotIn("limit", term._agy_items({"step_index": 3, "type": "ERROR_MESSAGE", "content": "file not found"}, 0)[0])


def function(src, name):
    i = src.find(f"function {name}(")
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    while j < len(src):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if not depth:
            return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


def const(src, name):
    m = re.search(rf"^const {name}=.*$", src, re.M)
    if not m:
        raise AssertionError(f"const {name} not found in index.html")
    return m.group(0)


def node(js):
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout.strip())


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_limit_notice(self):
        got = node(function(self.html, "chatRender") + r"""
const esc=s=>String(s); const dirsAdd=()=>{}, docsRegAdd=()=>{};
let html="";
const c={seen:new Set(),items:[],docs:new Map(),msgs:{insertAdjacentHTML:(_,h)=>{html+=h},querySelectorAll:()=>[]}};
chatRender(c,[{id:"1",role:"assistant",text:"You've hit your limit",limit:true},{id:"2",role:"out",text:"Effort: high (also for future sessions)"}]);
console.log(JSON.stringify({html,sel:c.sel}));
""")
        self.assertIn('class="cm limit"', got["html"])
        self.assertIn("Usage limit reached", got["html"])
        self.assertIn("You've hit your limit", got["html"])
        self.assertEqual(got["sel"], {"effort": "high"}, "the selector follows what the agent says it uses")

    def test_selectors_follow_the_agent(self):
        src = self.html
        got = node("\n".join([const(src, "CSEL"), const(src, "CSELN"), const(src, "cselWho"), const(src, "cselList"),
                              *(function(src, n) for n in ("chatSel", "cselClick", "cselSend", "cpopItems", "cpopPick"))]) + r"""
const TS=[{id:"t1",state:"done"}]; const esc=s=>String(s), si=()=>"", toast=()=>{}, chatPoll=()=>{}, askOn=()=>false;
const EFFORTS={low:"Fast",high:"Thoughtful"};
const said=[]; const tpost=async(_,b)=>{said.push(b.text)};
const cmdsLoad=async()=>{}; const cpopClose=c=>{c.selOpen=""}; const cpopShow=(c,r)=>{c.popL=r.items};
const box={innerHTML:""};
const c={id:"t1",win:true,ta:{value:"my draft",disabled:false},el:{querySelector:()=>box},cmds:{models:[],efforts:["low","high"]}};
(async()=>{
  const out={buttons:{}};
  for(const who of ["claude","opencode","agy","pi",""]){c.live=who;chatSel(c);out.buttons[who]=[...box.innerHTML.matchAll(/data-csel="(\w+)"/g)].map(m=>m[1])}
  for(const who of ["opencode","agy","pi"]){c.live=who;await cselClick(c,"model");await cselClick(c,"effort")}
  out.others=said.splice(0);
  c.live="claude";await cselClick(c,"effort");await cpopPick(c,1,true);out.claude=said.splice(0);out.draft=c.ta.value;
  TS[0].state="busy";chatSel(c);out.busy=(box.innerHTML.match(/ disabled/g)||[]).length;
  console.log(JSON.stringify(out));process.exit(0)})();
""")
        both = ["model", "effort"]
        self.assertEqual(got["buttons"], {"claude": both, "opencode": both, "agy": both, "pi": both, "": []})
        self.assertEqual(got["others"], ["/models", "/variants", "/model", "/effort", "/model", "/thinking"])
        self.assertEqual(got["claude"], ["/effort high"])
        self.assertEqual(got["draft"], "my draft", "choosing does not touch the message being written")
        self.assertEqual(got["busy"], 2, "they wait while the agent works")


if __name__ == "__main__":
    unittest.main()
