"""A message from another session is shown whether Claude was working or waiting, and is not the user's request."""
import json, os, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DASH_CONFIG", os.devnull)
sys.path.insert(0, ROOT)
import term  # noqa: E402

TID = "t0000a0e2"
XML = '<cross-session-message from="uds:/x" from-name="Alpha">\nHello\n</cross-session-message>'
WRAPPED = "Another Claude session sent a message:\n" + XML + "\n\nNot typed by your user."
ORIGIN = {"kind": "peer"}
IDLE = {"type": "user", "uuid": "u", "isMeta": True, "origin": ORIGIN, "message": {"content": WRAPPED}}
MID = {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": XML, "origin": ORIGIN}}


def _function(src, name):
    i = src.index(f"function {name}(")
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if not depth:
            return src[i:j + 1]
        j += 1


class CrossSessionMessage(unittest.TestCase):
    def test_same_item_while_waiting_and_while_working(self):
        want = {"role": "agent", "cross": True, "text": XML}
        self.assertEqual(term._items(IDLE, 0), [{"id": "u", **want}], "received while Claude waits")
        self.assertEqual(term._items(MID, 0), [{"id": "q", **want}], "received while Claude works")

    def test_other_meta_lines_stay_hidden(self):
        for text in ("meta", "Base directory for this skill: /x\n\n" + XML):
            self.assertEqual(term._items({"type": "user", "uuid": "m", "isMeta": True, "message": {"content": text}}, 0), [])

    def test_it_is_not_the_request_of_the_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "projects", "p", "c.jsonl")
            os.makedirs(os.path.dirname(path))
            with open(os.path.join(tmp, TID + ".claude.json"), "w") as f:
                json.dump({"transcript": path, "session": "c"}, f)
            rows = [{"type": "user", "uuid": "a", "message": {"content": "Check the SEO"}},
                    {"type": "assistant", "uuid": "b", "message": {"content": [{"type": "text", "text": "Done."}]}}]
            for line in (IDLE, MID):
                with open(path, "w") as f:
                    f.write("".join(json.dumps(r) + "\n" for r in rows + [line]))
                with mock.patch.object(term, "STATE", tmp), mock.patch.object(term, "SOCK", "dashtest-cross"), \
                        mock.patch.object(term, "PROJECTS", os.path.realpath(os.path.join(tmp, "projects"))):
                    self.assertEqual(term.note(TID, 0), {"subject": "Check the SEO", "result": "", "ask": ""})

    def test_the_page_shows_its_block(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        items = term._items(IDLE, 0)
        js = _function(html, "chatRender") + "\n" + _function(html, "chatCross") + r"""
const esc=s=>String(s??"");
const dirsAdd=()=>{},docsRegAdd=()=>{};
const msgs={html:"",insertAdjacentHTML:(_,h)=>{msgs.html+=h}};
const c={seen:new Set(),items:[],docs:new Map(),msgs};
chatRender(c,""" + json.dumps(items) + r""");
process.stdout.write(msgs.html);
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        for shown in ('class="cm cross"', "Message from another session", "<b>Alpha</b>", "Hello"):
            self.assertIn(shown, r.stdout)
        for hidden in ("Another Claude session", "Not typed", "uds:", "cross-session-message"):
            self.assertNotIn(hidden, r.stdout)


if __name__ == "__main__":
    unittest.main()
