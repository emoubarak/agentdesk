"""Chat view: input images and assets from a user message are previewable files, not a "N files" chip."""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PNG = b"\x89PNG\r\n\x1a\n" + b"one" * 10
JPG = b"\xff\xd8\xff" + b"two" * 10


def _slice(text, start, end):
    i = text.index(start)
    j = text.index(end, i)
    return text[i:j]


def render_chat_u(text, tid, imgs):
    """Run the page's own chatU() in node and return the rendered HTML."""
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    js = "const J=JSON.stringify;\n" + "\n".join([
        _slice(html, "const esc=", "\n"),
        _slice(html, "const IC={", "const chev="),
        _slice(html, "const FKIND={", "const MEDIA_CAP"),
        _slice(html, "function mediaFig(", "function mediaHydrate("),
        _slice(html, "function fCard(", "function figInfo("),
        _slice(html, "function userFiles(", "function cimgPaint("),
        _slice(html, "const canonP=", "// ---------- hover media preview"),
    ]) + "\nconst args=" + json.dumps([text, tid, imgs]) + ";\nprocess.stdout.write(chatU(...args));"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout


class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []

    def classes(self):
        return self.attrs.get("class", "").split()


class Dom(HTMLParser):
    VOID = {"img", "br", "hr", "input", "meta", "link", "source"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        n = Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(n)
        if tag not in self.VOID:
            self.stack.append(n)

    def handle_startendtag(self, tag, attrs):
        n = Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(n)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_html(html):
    dom = Dom()
    dom.feed(html)
    return dom.root


def walk(node):
    yield node
    for c in node.children:
        if isinstance(c, Node):
            yield from walk(c)


def find(root, pred):
    return [n for n in walk(root) if pred(n)]


def has_class(n, cls):
    return cls in n.classes()


def text_of(node):
    if isinstance(node, str):
        return node
    return "".join(text_of(c) for c in node.children)


class ChatInputAttachments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="chat-input-")
        os.environ["DASH_HOME"] = cls.tmp.name
        os.environ["DASH_CONFIG"] = os.devnull
        os.environ["DASH_TERM_IMG"] = os.path.join(cls.tmp.name, "term-images")
        os.environ.setdefault("DASH_TMUX", "dashtest-input-attachments-" + str(os.getpid()))
        sys.path.insert(0, str(ROOT))
        import term
        cls.term = term
        term.TERM_IMG = os.environ["DASH_TERM_IMG"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_claude_message_with_multiple_images_keeps_each_preview(self):
        row = {
            "type": "user", "uuid": "u1",
            "message": {"content": [
                {"type": "text", "text": "[Image #1] compare with [Image #2]"},
                {"type": "image", "source": {"type": "base64", "data": base64.b64encode(PNG).decode()}},
                {"type": "image", "source": {"type": "base64", "data": base64.b64encode(JPG).decode()}},
            ]},
        }
        items = self.term._items(row, "0")
        self.assertEqual(len(items), 1, "one user bubble carries the text and both images, no extra [image] item")
        it = items[0]
        self.assertEqual(it["role"], "user")
        self.assertEqual(it["text"], "[Image #1] compare with [Image #2]")
        self.assertEqual(len(it.get("images") or []), 2, "both input images are attached as preview files")
        self.assertEqual(self._bytes(it["images"][0]), PNG)
        self.assertEqual(self._bytes(it["images"][1]), JPG)
        self.assertTrue(it["images"][0].endswith("Image-1.png"), "the extension comes from the decoded PNG bytes")
        self.assertTrue(it["images"][1].endswith("Image-2.jpg"), "the extension comes from the decoded JPEG bytes")

    def test_image_only_message_becomes_a_preview_bubble(self):
        row = {"type": "user", "uuid": "u2", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "data": base64.b64encode(PNG).decode()}}]}}
        items = self.term._items(row, "0")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["role"], "user")
        self.assertEqual(items[0]["text"], "")
        self.assertEqual(len(items[0].get("images") or []), 1)
        self.assertEqual(self._bytes(items[0]["images"][0]), PNG)

    def test_unextractable_image_keeps_the_previous_image_placeholder(self):
        row = {"type": "user", "uuid": "u3", "message": {"content": [
            {"type": "image", "source": {"type": "url", "url": "https://example.invalid/x.png"}},
            {"type": "image", "source": {"type": "base64", "data": "%%%%"}},
        ]}}
        items = self.term._items(row, "0")
        self.assertEqual([(x["role"], x["text"], x.get("images")) for x in items],
                         [("user", "[image]", None), ("user", "[image]", None)],
                         "unknown or unreadable image blocks still show the base [image] placeholder")

    def test_claude_queued_command_with_image_keeps_preview_and_text(self):
        row = {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": [
            {"type": "text", "text": "[Image #1] look"},
            {"type": "image", "source": {"type": "base64", "data": base64.b64encode(PNG).decode()}},
        ]}}
        items = self.term._items(row, "0")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], "[Image #1] look")
        self.assertEqual(len(items[0].get("images") or []), 1)
        self.assertEqual(self._bytes(items[0]["images"][0]), PNG)
        self.assertTrue(items[0]["images"][0].endswith("Image-1.png"))

    def test_chat_u_renders_input_previews_file_card_and_multiple_attachments(self):
        doc = "/home/dev/docs/plan.md"
        row = {"type": "user", "uuid": "u4", "message": {"content": [
            {"type": "text", "text": "[Image #1] [Image #2] compare " + doc},
            {"type": "image", "source": {"type": "base64", "data": base64.b64encode(PNG).decode()}},
            {"type": "image", "source": {"type": "base64", "data": base64.b64encode(JPG).decode()}},
        ]}}
        items = self.term._items(row, "0")
        self.assertEqual(len(items), 1, "text and both images share one user item")
        it = items[0]
        paths = [*(it.get("images") or []), doc]
        html = render_chat_u(it["text"], "t00000001", paths)
        root = parse_html(html)
        self.assertEqual(find(root, lambda n: has_class(n, "ichip")), [], "no 'N files' chip hides the attachments")
        self.assertNotIn("2 files", text_of(root))
        boxes = find(root, lambda n: has_class(n, "bimgs"))
        self.assertEqual(len(boxes), 1, "input images render in the preview strip")
        previews = find(boxes[0], lambda n: n.tag == "img")
        self.assertEqual(len(previews), 2, "both images of the message have a preview")
        for img, path in zip(previews, it["images"]):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(img.attrs.get("src", "")).query)
            self.assertEqual(q.get("id"), ["t00000001"])
            self.assertEqual(q.get("p"), [path])
            self.assertTrue(urllib.parse.urlsplit(img.attrs.get("src", "")).path.endswith("/api/term/media"))
            link = img.parent
            self.assertEqual(link.tag, "a")
            self.assertIn("data-fopen", link.attrs, "clicking a preview opens the file preview")
            self.assertEqual(link.attrs.get("data-p"), path)
        cards = find(root, lambda n: has_class(n, "fcard"))
        self.assertEqual(len(cards), 1, "non-media input asset uses the output file card")
        card = cards[0]
        self.assertIn("k-markdown", card.classes())
        self.assertIn("data-fopen", card.attrs, "the card is clickable to preview")
        self.assertEqual(card.attrs.get("data-p"), doc)
        self.assertEqual(card.attrs.get("title"), doc)
        self.assertEqual(text_of(find(card, lambda n: has_class(n, "fnm"))[0]), "plan.md")

    def test_generated_attachment_name_is_displayed_without_its_cache_prefix(self):
        path = "/tmp/term-images/00010101-000000-abcdef123456-shot.png"
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        line = re.search(r"const fBase=p=>\{.*?\};", html)
        self.assertIsNotNone(line, "fBase still exists in index.html")
        r = subprocess.run(["node", "-e", "const p=" + json.dumps(path) + ";" + line.group(0) + ";console.log(fBase(p))"],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "shot.png", "the cache prefix is hidden from the Chat view")


if __name__ == "__main__":
    unittest.main()
