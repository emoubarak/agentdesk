"""Chat view: pictures sent to Claude Code are previews in their message, not an "N files" label."""
import base64
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="agentdesk-input-images-"))
# setdefault: under "unittest discover" every test file shares one process and one already imported term
os.environ.setdefault("DASH_CONFIG", os.devnull)
os.environ.setdefault("DASH_HOME", TMP)
sys.path.insert(0, ROOT)
import term  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"one"
JPG = b"\xff\xd8\xff" + b"two"


def image(data):
    return {"type": "image", "source": {"type": "base64", "data": base64.b64encode(data).decode()}}


def text(t):
    return {"type": "text", "text": t}


def read(path):
    with open(path, "rb") as f:
        return f.read()


class ChatInputImages(unittest.TestCase):
    def setUp(self):  # term may have been imported with another test's folders
        p = mock.patch.object(term, "TERM_IMG", os.path.join(TMP, "term-images"))
        p.start()
        self.addCleanup(p.stop)

    def check(self, items, shown):
        self.assertEqual([(i["role"], i["text"]) for i in items], [("user", shown)], "one bubble for the message")
        self.assertEqual([read(p) for p in items[0].get("images", [])], [PNG, JPG], "every picture can be previewed")
        self.assertEqual([p.rsplit(".", 1)[1] for p in items[0]["images"]], ["png", "jpg"])

    def test_message_with_several_pictures(self):
        o = {"type": "user", "uuid": "u", "message": {"content": [text("[Image #1][Image #2]look"), image(PNG), image(JPG)]}}
        self.check(term._items(o, 0), "[Image #1][Image #2]look")
        self.assertEqual(term._items(o, 0), term._items(o, 0), "reading again gives the same files")

    def test_pictures_without_text(self):
        o = {"type": "user", "uuid": "u", "message": {"content": [image(PNG), image(JPG)]}}
        self.check(term._items(o, 0), "[image]")

    def test_message_typed_while_claude_worked(self):
        o = {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": [
            text("[Image #1][Image #2]look"), image(PNG), image(JPG)]}}
        self.check(term._items(o, 0), "[Image #1][Image #2]look")

    def test_unreadable_picture_keeps_its_marker(self):
        o = {"type": "user", "uuid": "u", "message": {"content": [{"type": "image", "source": {"type": "url"}}]}}
        self.assertEqual(term._items(o, 0), [{"id": "u.0", "role": "user", "text": "[image]"}])

    def test_remote_terminal_gets_paths_of_the_remote_machine(self):
        o = {"type": "user", "uuid": "u", "message": {"content": [image(PNG)]}}
        with mock.patch.object(term, "LOCAL_HOME", TMP):
            got = term._remote_items(o, 0)[0]["images"]
        self.assertTrue(got[0].startswith(term.REMOTE_VIEW + "/term-images/"), got)

    def test_saved_picture_is_not_hidden_after_an_unreadable_one(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        start = html.index("function chatRender(")
        render = html[start:html.index("function chatCopies(", start)]
        js = render + r"""
const dirsAdd=()=>{},docsRegAdd=()=>{},chatCross=()=>"",chatU=(t,id,imgs)=>(imgs||[]).join();
const msgs={html:"",querySelectorAll:()=>[],insertAdjacentHTML:(_,h)=>{msgs.html+=h},lastElementChild:{querySelector:()=>({})}};
chatRender({id:"t1",seen:new Set(),items:[],docs:new Map(),msgs},[{id:"1",role:"user",text:"[image]",images:["/x/saved.png"]}]);
console.log(msgs.html);
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/x/saved.png", r.stdout)


if __name__ == "__main__":
    unittest.main()
