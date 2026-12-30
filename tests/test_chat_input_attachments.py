"""Chat view: input images and assets from transcripts show as previews and file cards, not a marker chip.

Claude images stay embedded as base64 in the JSONL, Pi puts base64 image blocks in its JSONL, OpenCode lists
files with embedded data, and agy media can carry a data: URI. They are saved next to uploaded attachments and
served through the same media/document routes, including from terminals running on the remote machine."""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="chat-attach-tests-")
_ENV = {"DASH_CONFIG": os.devnull,
        "DASH_HOME": TMP,
        "DASH_DATA": os.path.join(TMP, "data.json"),
        "DASH_FILES": os.path.join(TMP, "files"),
        "DASH_TERM_IMG": os.path.join(TMP, "term-images"),
        "DASH_TERM_STATE": os.path.join(TMP, "term"),
        "DASH_AGENTS": os.path.join(TMP, "agents.json"),
        "DASH_AGENTS_LINKS": os.path.join(TMP, "agent-links.json")}
_OLD_ENV = {k: os.environ.get(k) for k in _ENV}
os.environ.update(_ENV)
sys.path.insert(0, ROOT)
import term  # noqa: E402
for _k, _v in _OLD_ENV.items():
    if _v is None:
        os.environ.pop(_k, None)
    else:
        os.environ[_k] = _v

def read(path):
    with open(path, "rb") as f:
        return f.read()


PNG = b"\x89PNG\r\n\x1a\n" + b"png-content"
JPG = b"\xff\xd8\xff\xe0" + b"jpg-content"
PDF = b"%PDF-1.4\n" + b"pdf-content"


def b64(data):
    return base64.b64encode(data).decode("ascii")


class InputAttachments(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="attachments-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = mock.patch.object(term, "TERM_IMG", self.dir, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_claude_input_images_become_preview_paths(self):
        line = {
            "type": "user", "uuid": "u1",
            "message": {"content": [
                {"type": "text", "text": "regarde ces deux captures"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(JPG)}},
            ]},
        }
        items = term._items(line, 0)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", "regarde ces deux captures"))
        self.assertNotIn("[image]", it["text"])
        self.assertEqual(len(it.get("images", [])), 2)
        got = [term.media_path("t00000001", p) for p in it["images"]]
        self.assertEqual([x[1] for x in got], ["image/png", "image/jpeg"])
        self.assertEqual([read(x[0]) for x in got], [PNG, JPG])
        self.assertTrue(all(x[0].startswith(os.path.realpath(self.dir)) for x in got))

        only = {"type": "user", "uuid": "u2", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(JPG)}},
        ]}}
        its = term._items(only, 1)
        self.assertEqual(len(its), 1, "multiple attachments in one message stay in one user bubble")
        self.assertEqual(its[0]["text"], "")
        self.assertEqual(len(its[0]["images"]), 2)

    def test_claude_input_document_uses_file_card_path(self):
        line = {
            "type": "user", "uuid": "u3",
            "message": {"content": [
                {"type": "text", "text": "voici le pdf"},
                {"type": "document", "name": "rapport.pdf", "source": {"type": "base64", "media_type": "application/pdf", "data": b64(PDF)}},
            ]},
        }
        it = term._items(line, 0)[0]
        self.assertEqual(it["text"], "voici le pdf")
        self.assertEqual(len(it["images"]), 1)
        p = it["images"][0]
        self.assertTrue(os.path.basename(p).endswith("-rapport.pdf"))
        self.assertEqual(term.doc_path("t00000001", p), (os.path.realpath(p), "application/pdf"))
        self.assertEqual(term.file_kind(p), "pdf")
        self.assertEqual(read(p), PDF)

    def test_pi_input_images_become_preview_paths(self):
        line = {"type": "message", "id": "p1", "message": {"role": "user", "content": [
            {"type": "text", "text": "deux images"},
            {"type": "image", "data": b64(PNG), "mimeType": "image/png"},
            {"type": "image", "data": b64(JPG), "mimeType": "image/jpeg"},
        ]}}
        items = term._pi_items(line, 0)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", "deux images"))
        self.assertEqual(len(it.get("images", [])), 2)
        self.assertEqual([term.media_path("t00000001", p)[1] for p in it["images"]], ["image/png", "image/jpeg"])

    def test_opencode_input_assets_become_preview_and_card_paths(self):
        data = {"text": "le visuel et le rapport", "files": [
            {"type": "file", "name": "visuel.png", "mime": "image/png", "data": "data:image/png;base64," + b64(PNG)},
            {"filename": "rapport.pdf", "mimeType": "application/pdf", "data": b64(PDF)},
        ]}
        items = term._oc_items("m1", "user", data, [], True)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["role"], it["text"]), ("user", "le visuel et le rapport"))
        self.assertEqual(len(it.get("images", [])), 2)
        img, doc = it["images"]
        self.assertTrue(os.path.basename(img).endswith("-visuel.png"))
        self.assertTrue(os.path.basename(doc).endswith("-rapport.pdf"))
        self.assertEqual(term.media_path("t00000001", img)[1], "image/png")
        self.assertEqual(term.doc_path("t00000001", doc)[1], "application/pdf")

        fallback = term._oc_items("m2", "user", {"text": "x", "files": [{"name": "inconnu"}]}, [], True)[0]
        self.assertIn("[image]", fallback["text"], "an entry without readable data keeps the old marker")

    def test_agy_input_media_data_uri_and_saved_attachment_for_remote(self):
        png_uri = "data:image/png;base64," + b64(PNG)
        u = term._agy_items({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nlook\n</USER_REQUEST>",
                             "media": [{"mime_type": "image/png", "uri": png_uri}]}, "0")
        self.assertEqual(u[0]["text"], "look")
        p = u[0]["images"][0]
        self.assertEqual(term.media_path("t00000001", p)[1], "image/png")

        # On a remote terminal, a saved attachment must resolve to itself, not through the remote home mapping.
        home = tempfile.mkdtemp(prefix="home-")
        mount = tempfile.mkdtemp(prefix="mount-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.addCleanup(shutil.rmtree, mount, ignore_errors=True)
        remote_png = os.path.join(mount, "remote.png")
        with open(remote_png, "wb") as f:
            f.write(PNG)
        with mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "REMOTE_MOUNT", mount), \
                mock.patch.object(term, "REMOTE_VIEW", "/mnt/dash-home"), mock.patch.object(term, "REMOTE_ID", "laptop"), \
                mock.patch.object(term, "remote_ok", return_value=True), mock.patch.object(term, "host_of", return_value="laptop"):
            self.assertEqual(term.media_path("t00000001", p), (os.path.realpath(p), "image/png"))
            self.assertEqual(term.media_path("t00000001", os.path.join(home, "remote.png")),
                             (os.path.realpath(remote_png), "image/png"),
                             "ordinary transcript paths still map to the remote mount")

    def test_saved_attachment_is_recreated_when_cleaned_up(self):
        line = {"type": "user", "uuid": "u4", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}}]}}
        p = term._items(line, 0)[0]["images"][0]
        os.unlink(p)
        p2 = term._items(line, 0)[0]["images"][0]
        self.assertEqual(p2, p)
        self.assertTrue(os.path.isfile(p2))


if __name__ == "__main__":
    unittest.main()
