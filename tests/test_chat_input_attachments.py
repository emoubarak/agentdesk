"""Input images and assets attached in a user message keep their previewable files instead of a "N files" chip.
The JSON fixtures reproduce anonymized records from real opencode and pi transcripts (fields as written there)."""
import base64
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
TMP = tempfile.mkdtemp(prefix="dashboard-input-")
TERM_IMG = os.path.join(TMP, "term-images")
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in dict(
    DASH_HOME=TMP,
    DASH_DATA=os.path.join(TMP, "data.json"),
    DASH_FILES=os.path.join(TMP, "files"),
    DASH_BACKUPS=os.path.join(TMP, "backups"),
    DASH_GH_CACHE=os.path.join(TMP, "gh.json"),
    DASH_NO_SYNC="1",
    DASH_SECRETS=os.path.join(TMP, "secrets"),
    DASH_AGENTS=os.path.join(TMP, "agents.json"),
    DASH_AGENTS_LINKS=os.path.join(TMP, "agent-links.json"),
    DASH_LOCAL_TERMINALS="1",
    DASH_REMOTE_ID="laptop",
    DASH_REMOTE_LABEL="Laptop",
    DASH_REMOTE_VIEW="/mnt/dash-home",
    DASH_REMOTE_MOUNT="/mnt/dash-remote",
    DASH_TERM_IMG=TERM_IMG,
).items():
    os.environ.setdefault(_k, _v)
os.environ["DASH_TERM_IMG"] = TERM_IMG
sys.path.insert(0, ROOT)
import server  # noqa: E402
import term  # noqa: E402


class ChatInputAttachments(unittest.TestCase):
    def test_opencode_user_files_fixture_become_previewable_attachments(self):
        with open(os.path.join(FIXTURES, "opencode_user_files.json"), encoding="utf-8") as f:
            msg = json.load(f)
        items = term._oc_items("m1", "user", msg, [], True)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", msg["text"]))
        self.assertNotIn("[image]", it["text"], "attachments are not collapsed into marker chips")
        self.assertEqual(len(it.get("images") or []), 2, "both attachments are passed to the Chat view")
        names = [os.path.basename(p) for p in it["images"]]
        self.assertTrue(names[0].endswith("capture.png"), names)
        self.assertTrue(names[1].endswith("rapport.pdf"), names)
        self.assertEqual(Path(it["images"][0]).read_bytes(), base64.b64decode(msg["files"][0]["data"]))
        self.assertEqual(Path(it["images"][1]).read_bytes(), base64.b64decode(msg["files"][1]["data"]))
        self.assertEqual(term.file_kind(it["images"][0]), "image")
        self.assertEqual(term.file_kind(it["images"][1]), "pdf")
        for p in it["images"]:
            self.assertEqual(os.path.commonpath([TERM_IMG, os.path.realpath(p)]), os.path.realpath(TERM_IMG))

    def test_opencode_uri_attachment_uses_existing_file(self):
        d = tempfile.mkdtemp(prefix="attachment-")
        p = os.path.join(d, "photo.png")
        with open(p, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nexisting")
        msg = {"text": "vois", "files": [
            {"data": base64.b64encode(b"\x89PNG\r\n\x1a\nexisting").decode(), "mime": "image/png",
             "source": {"type": "uri", "uri": "file://" + p}, "name": "photo.png"}]}
        it = term._oc_items("m2", "user", msg, [], True)[0]
        self.assertEqual(it.get("images"), [p])

    def test_claude_image_block_reads_nested_source_fields(self):
        png = b"\x89PNG\r\n\x1a\nclaude-image"
        o = {"type": "user", "uuid": "u1", "message": {"content": [
            {"type": "text", "text": "[Image #1] look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/webp",
                                          "name": "capture", "data": base64.b64encode(png).decode()}},
        ]}}
        items = term._items(o, 0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["role"], "user")
        self.assertEqual(len(items[0].get("images") or []), 1)
        p = items[0]["images"][0]
        self.assertTrue(os.path.basename(p).endswith("capture.webp"), p)
        self.assertFalse(os.path.basename(p).endswith(".jpg"), p)
        self.assertEqual(Path(p).read_bytes(), png)
        self.assertEqual(term.file_kind(p), "image")

    def test_queued_command_images_keep_source_mime_and_name(self):
        png = b"\x89PNG\r\n\x1a\nqueued-image"
        gif = b"GIF89a-queued"
        o = {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": [
            {"type": "text", "text": "look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "name": "capture.png",
                                          "data": base64.b64encode(png).decode()}},
            {"type": "image", "source": {"type": "base64", "mime_type": "image/gif", "name": "animation",
                                          "data": base64.b64encode(gif).decode()}},
        ]}}
        items = term._items(o, 0)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", "look"))
        self.assertEqual(len(it.get("images") or []), 2)
        names = [os.path.basename(p) for p in it["images"]]
        self.assertTrue(names[0].endswith("capture.png"), names)
        self.assertTrue(names[1].endswith("animation.gif"), names)
        self.assertFalse(any(n.endswith(".jpg") for n in names), names)
        self.assertEqual(Path(it["images"][0]).read_bytes(), png)
        self.assertEqual(Path(it["images"][1]).read_bytes(), gif)

    def test_pi_image_fixture_uses_attested_mime_type(self):
        with open(os.path.join(FIXTURES, "pi_user_image.json"), encoding="utf-8") as f:
            o = json.load(f)
        items = term._pi_items(o, 0)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", "look"))
        self.assertEqual(len(it.get("images") or []), 1)
        p = it["images"][0]
        self.assertTrue(os.path.basename(p).endswith(".jpg"), p)
        block = next(b for b in o["message"]["content"] if b.get("type") == "image")
        self.assertEqual(Path(p).read_bytes(), base64.b64decode(block["data"]))
        self.assertEqual(term.file_kind(p), "image")

    def test_pi_image_source_block_keeps_mime_and_name(self):
        webp = b"RIFFxxxxWEBP-pi"
        o = {"type": "message", "id": "p1", "message": {"role": "user", "content": [
            {"type": "text", "text": "look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/webp", "name": "pi-shot",
                                          "data": base64.b64encode(webp).decode()}},
        ]}}
        it = term._pi_items(o, 0)[0]
        self.assertEqual(len(it.get("images") or []), 1)
        p = it["images"][0]
        self.assertTrue(os.path.basename(p).endswith("pi-shot.webp"), p)
        self.assertFalse(os.path.basename(p).endswith(".png"), p)
        self.assertEqual(Path(p).read_bytes(), webp)

    def test_source_url_uri_resolves_existing_file(self):
        d = tempfile.mkdtemp(prefix="attachment-url-")
        p = os.path.join(d, "photo.png")
        with open(p, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nurl")
        o = {"type": "user", "uuid": "u2", "message": {"content": [
            {"type": "image", "source": {"type": "url", "url": "file://" + p, "media_type": "image/png"}},
        ]}}
        it = term._items(o, 0)[0]
        self.assertEqual(it.get("images"), [p])

    def test_agy_file_uri_media_is_kept_as_image(self):
        o = {"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nlook\n</USER_REQUEST>",
             "media": [{"mime_type": "image/png", "uri": "file:///srv/u/shot.png"}]}
        it = term._agy_items(o, "0")[0]
        self.assertEqual(it, {"id": "0", "role": "user", "text": "look", "images": ["/srv/u/shot.png"]})

    def test_unresolvable_input_attachment_falls_back_to_marker(self):
        it = term._oc_items("m3", "user", {"text": "look", "files": [{"name": "x.png"}]}, [], True)[0]
        self.assertEqual(it["text"], "look\n[image]")
        self.assertNotIn("images", it)

    def test_materialized_chat_attachments_are_purged_by_upload_cleanup(self):
        msg = {"text": "old", "files": [{"data": base64.b64encode(b"\x89PNG\r\n\x1a\nold").decode(),
                                         "mime": "image/png", "source": {"type": "inline"}, "name": "old.png"}]}
        p = term._oc_items("m4", "user", msg, [], True)[0]["images"][0]
        old = time.time() - 8 * 86400
        os.utime(p, (old, old))

        class Upload:
            headers = {"Content-Length": "5", "X-File-Name": urllib.parse.quote("new.txt")}
            rfile = io.BytesIO(b"hello")
            result = None

            def _term_ok(self):
                return True

            def _send(self, code, body):
                self.result = code, json.loads(body)

        u = Upload()
        server.Handler._term_upload(u)
        self.assertEqual(u.result[0], 200)
        self.assertFalse(os.path.exists(p), "attachments materialized under chat/ are cleaned up like uploaded files")


if __name__ == "__main__":
    unittest.main()
