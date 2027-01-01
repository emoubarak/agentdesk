"""Pictures the user sent come back from Claude's transcript as files of their message, not as a "N files" chip."""
import base64, json, os, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DASH_CONFIG", os.devnull)
sys.path.insert(0, ROOT)
import term  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"one"
JPG = b"\xff\xd8\xff" + b"two"


def image(raw, kind):
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(raw).decode()}}


PICS = [image(PNG, "image/png"), image(JPG, "image/jpeg")]
TEXT = {"type": "text", "text": "[Image #1] [Image #2] compare them"}


def _function(src, name):
    i = src.index(f"function {name}(")
    depth, j = 0, src.index("{", i)
    while True:
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if not depth:
            return src[i:j + 1]
        j += 1


class ChatInputImages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(term, "TERM_IMG", os.path.join(tmp.name, "term-images"), create=True)
        patch.start()
        self.addCleanup(patch.stop)

    def check_files(self, item):
        self.assertEqual(len(item.get("images", [])), 2, item)
        for path, raw, ext in zip(item["images"], (PNG, JPG), (".png", ".jpg")):
            self.assertTrue(path.endswith(ext), path)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), raw)

    def test_message_with_text_and_several_pictures(self):
        for line in ({"type": "user", "uuid": "u", "message": {"content": [TEXT, *PICS]}},
                     {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": [TEXT, *PICS]}}):
            items = term._items(line, 0)
            self.assertEqual([(x["role"], x["text"]) for x in items], [("user", TEXT["text"])])
            self.check_files(items[0])

    def test_pictures_without_text(self):
        for line in ({"type": "user", "uuid": "u", "message": {"content": PICS}},
                     {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": PICS}}):
            items = term._items(line, 0)
            self.assertEqual([x["role"] for x in items], ["user"])
            self.check_files(items[0])

    def test_picture_that_cannot_be_read_stays_a_marker(self):
        bad = {"type": "image", "source": {"type": "base64", "data": "bm90IGFuIGltYWdl"}}
        items = term._items({"type": "user", "uuid": "u", "message": {"content": [bad]}}, 0)
        self.assertEqual(items, [{"id": "u.0", "role": "user", "text": "[image]"}])

    def test_page_shows_a_picture_that_follows_a_chip(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        js = _function(html, "chatRender") + r"""
const chatU=(t,id,imgs)=>(imgs||[]).join(),chatCross=()=>"",dirsAdd=()=>{},docsRegAdd=()=>{};
const msgs={html:"",querySelectorAll:()=>[],lastElementChild:{querySelector:()=>({})},insertAdjacentHTML:(_,h)=>{msgs.html+=h}};
chatRender({seen:new Set(),items:[],docs:new Map(),msgs},[{id:"1",role:"user",text:"[image]",images:["/x/shot.png"]}]);
process.stdout.write(msgs.html);
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/x/shot.png", r.stdout)


if __name__ == "__main__":
    unittest.main()
