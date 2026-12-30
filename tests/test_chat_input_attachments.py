"""Chat view: input images from the conversation are shown as previews and served even for a remote terminal."""
import base64, json, os, shutil, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="dashboard-input-attachments-")
os.environ["DASH_CONFIG"] = os.devnull
os.environ["DASH_HOME"] = TMP
os.environ["DASH_REMOTE_ID"] = "laptop"
sys.path.insert(0, ROOT)
import term  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"png-pixels"
JPG = b"\xff\xd8\xff\xe0" + b"jpg-pixels"
WEBP = b"RIFF\x10\x00\x00\x00WEBP" + b"webp-pixels"


def b64(raw):
    return base64.b64encode(raw).decode()


class ChatInputAttachments(unittest.TestCase):
    def setUp(self):
        self.img_dir = tempfile.mkdtemp(prefix="term-images-")
        self.patch = mock.patch.object(term, "TERM_IMG", self.img_dir, create=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(shutil.rmtree, self.img_dir, True)

    def test_claude_message_images_are_extracted(self):
        line = {"type": "user", "uuid": "u1", "message": {"content": [
            {"type": "text", "text": "[Image #1][Image #2] look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(JPG)}},
        ]}}
        items = term._items(line, 0)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item["role"], item["text"]), ("user", "[Image #1][Image #2] look"))
        self.assertEqual(len(item.get("images") or []), 2, "both images of one message are attached to its item")
        self.assertTrue(all(p.startswith(self.img_dir + os.sep) for p in item["images"]))
        with open(item["images"][0], "rb") as f:
            self.assertEqual(f.read(), PNG)
        with open(item["images"][1], "rb") as f:
            self.assertEqual(f.read(), JPG)
        self.assertTrue(item["images"][0].endswith(".png"))
        self.assertTrue(item["images"][1].endswith(".jpg"))

        image_only = term._items({"type": "user", "uuid": "u2", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "data": b64(WEBP)}},
        ]}}, 0)
        self.assertEqual(len(image_only), 1)
        self.assertEqual(len(image_only[0].get("images") or []), 1)
        self.assertTrue(image_only[0]["images"][0].endswith(".webp"), "extension comes from the image bytes")

    def test_unreadable_image_keeps_the_text_fallback(self):
        for bad in (
            {"type": "image", "source": {"type": "base64", "data": "not-base64!"}},
            {"type": "image", "source": {"type": "base64", "data": b64(b"<svg></svg>")}},
            {"type": "image", "source": {"type": "url", "url": "https://example.com/x.png"}},
        ):
            items = term._items({"type": "user", "uuid": "bad", "message": {"content": [bad]}}, 0)
            self.assertEqual(items, [{"id": "bad.0", "role": "user", "text": "[image]"}])

    def test_queued_command_image_is_extracted(self):
        line = {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": [
            {"type": "text", "text": "[Image #1]look"},
            {"type": "image", "source": {"type": "base64", "data": b64(PNG)}},
        ]}}
        items = term._items(line, 0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], "[Image #1]look")
        self.assertEqual(len(items[0].get("images") or []), 1)
        with open(items[0]["images"][0], "rb") as f:
            self.assertEqual(f.read(), PNG)

    def test_opencode_input_images_and_assets_keep_names_and_kinds(self):
        pdf = b"%PDF-1.4\nplan"
        files = [
            {"data": b64(PNG), "mime": "image/png", "name": "shot.png", "source": {"type": "inline"}},
            {"data": b64(JPG), "mime": "image/jpeg", "name": "photo.jpg", "source": {"type": "inline"}},
            {"data": b64(pdf), "mime": "application/pdf", "name": "rapport.pdf", "source": {"type": "inline"}},
        ]
        items = term._oc_items("m1", "user", {"text": "[Image 1] [Image 2] regarde", "files": files}, [], True)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["text"], "[Image 1] [Image 2] regarde")
        self.assertEqual(len(item.get("images") or []), 3, "all input images and assets are attached to the message")
        self.assertEqual([os.path.basename(x) for x in item["images"]], ["shot.png", "photo.jpg", "rapport.pdf"],
                         "names are kept so file cards show the sent attachment")
        with open(item["images"][2], "rb") as f:
            self.assertEqual(f.read(), pdf)
        self.assertTrue(b64(JPG).startswith("/9j/"), "plain base64 is decoded as data, not taken for a local path")

        docs = term._oc_items("m2", "user", {"text": "regarde", "files": [{"data": b64(pdf), "mime": "application/pdf", "name": "plan.pdf"}]}, [], True)
        self.assertEqual(len(docs[0].get("images") or []), 1)
        self.assertTrue(docs[0]["images"][0].endswith("plan.pdf"))
        self.assertEqual(docs[0]["text"], "regarde")

    def test_claude_document_block_is_an_asset(self):
        pdf = b"%PDF-1.4\nplan"
        items = term._items({"type": "user", "uuid": "d1", "message": {"content": [
            {"type": "text", "text": "lis ca"},
            {"type": "document", "name": "plan.pdf", "source": {"type": "base64", "media_type": "application/pdf", "data": b64(pdf)}},
        ]}}, 0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"], "lis ca")
        self.assertEqual([os.path.basename(x) for x in items[0].get("images") or []], ["plan.pdf"])
        with open(items[0]["images"][0], "rb") as f:
            self.assertEqual(f.read(), pdf)

    def test_remote_terminal_serves_local_input_attachments(self):
        home, mount = tempfile.mkdtemp(prefix="home-"), tempfile.mkdtemp(prefix="mount-")
        self.addCleanup(shutil.rmtree, home, True)
        self.addCleanup(shutil.rmtree, mount, True)
        img_dir = os.path.join(home, ".local/share/agentdesk/term-images")
        os.makedirs(img_dir)
        png = os.path.join(img_dir, "shot.png")
        doc = os.path.join(img_dir, "plan.md")
        with open(png, "wb") as f:
            f.write(PNG)
        with open(doc, "wb") as f:
            f.write(b"# Plan\n")
        outside = os.path.join(home, "secret.png")
        with open(outside, "wb") as f:
            f.write(PNG)
        with mock.patch.object(term, "TERM_IMG", img_dir), \
                mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "REMOTE_MOUNT", mount), \
                mock.patch.object(term, "REMOTE_VIEW", "/mnt/dash-home"), \
                mock.patch.object(term, "host_of", return_value="laptop"), \
                mock.patch.object(term, "remote_ok", return_value=True):
            self.assertEqual(term.media_path("t00000001", png), (os.path.realpath(png), "image/png"),
                             "an image extracted here stays readable for a remote terminal")
            self.assertEqual(term.doc_path("t00000001", doc), (os.path.realpath(doc), "text/plain"))
            self.assertIsNone(term.media_path("t00000001", outside), "only dashboard attachments bypass the remote mount")


if __name__ == "__main__":
    unittest.main()
