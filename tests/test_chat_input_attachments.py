"""Chat view input attachments: inline images and documents from Claude, Pi and opencode become previewable files."""
import base64, json, os, re, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["DASH_CONFIG"] = os.devnull
os.environ.setdefault("DASH_HOME", tempfile.mkdtemp(prefix="dashboard-attach-"))
sys.path.insert(0, ROOT)
import term  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"png-body"
JPG = b"\xff\xd8\xff\xe0" + b"jpg-body"
PDF = b"%PDF-1.4\nplan-body\n"
MD = b"# Notes\n\nhello\n"


def b64(data):
    return base64.b64encode(data).decode()


class ChatInputAttachments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="term-assets-")
        self.had = hasattr(term, "TERM_IMG")
        self.old = getattr(term, "TERM_IMG", None)
        term.TERM_IMG = self.tmp

    def tearDown(self):
        if self.had:
            term.TERM_IMG = self.old
        else:
            del term.TERM_IMG
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertFile(self, path, ext, content):
        self.assertTrue(os.path.isfile(path), path)
        self.assertTrue(os.path.basename(path).endswith("." + ext), (path, ext))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), content)
        self.assertEqual(term.file_kind(path), term.file_kind("x." + ext))

    def test_claude_image_and_mime_only_pdf_in_one_message(self):
        # Shape captured from ~/.claude/projects/*.jsonl user messages: image blocks have
        # source {type: "base64", media_type, data}; document blocks use the same source shape
        # (Base64PDFSource in @anthropic-ai/sdk DocumentBlockParam).
        blocks = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(JPG)}},
            # A document with only a MIME type and no filename: extension must come from the MIME type.
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64(PDF)}},
            {"type": "text", "text": "[Image #1] [Image #2] regarde le document"},
        ]
        items = term._items({"type": "user", "uuid": "u1", "message": {"content": blocks}}, 0)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item["role"], item["text"]), ("user", "[Image #1] [Image #2] regarde le document"))
        paths = item.get("images") or []
        self.assertEqual(len(paths), 3, paths)
        self.assertFile(paths[0], "png", PNG)
        self.assertFile(paths[1], "jpg", JPG)
        self.assertFile(paths[2], "pdf", PDF)
        self.assertEqual(term.file_kind(paths[2]), "pdf", "MIME-only PDF must render as a file card, not an image")

    def test_claude_named_document_without_extension_gets_mime_extension(self):
        # DocumentBlockParam.title and PlainTextSource {type: "text", media_type: "text/plain", data}
        # come from the installed @anthropic-ai/sdk; the base64 PDF source matches local Claude data.
        blocks = [
            {"type": "document", "title": "plan", "source": {"type": "text", "media_type": "text/plain", "data": "# Notes\n\nhello\n"}},
            {"type": "document", "title": "rapport.pdf", "source": {"type": "base64", "media_type": "application/pdf", "data": b64(PDF)}},
            {"type": "document", "title": "plan-md", "source": {"type": "base64", "media_type": "text/markdown", "data": b64(MD)}},
        ]
        item = term._items({"type": "user", "uuid": "u2", "message": {"content": blocks}}, 0)[0]
        p1, p2, p3 = item["images"]
        self.assertTrue(p1.endswith("-plan.txt"), p1)
        self.assertTrue(p2.endswith("-rapport.pdf"), p2)
        self.assertTrue(p3.endswith("-plan-md.md"), p3)
        self.assertFile(p1, "txt", b"# Notes\n\nhello\n")
        self.assertFile(p2, "pdf", PDF)
        self.assertFile(p3, "md", MD)
        self.assertEqual(term.file_kind(p3), "markdown")

    def test_pi_multiple_images_in_one_message(self):
        # Pi image blocks: {type: "image", data, mimeType} (local ~/.pi/agent/sessions/*.jsonl
        # toolResult images; the same content shape for user prompts in @earendil-works/pi-agent-core README).
        msg = {"type": "message", "id": "m1", "message": {"role": "user", "content": [
            {"type": "text", "text": "voici deux captures"},
            {"type": "image", "data": b64(PNG), "mimeType": "image/png"},
            {"type": "image", "data": b64(JPG), "mimeType": "image/jpeg"},
        ]}}
        items = term._pi_items(msg, "0")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["role"], "user")
        paths = items[0].get("images") or []
        self.assertEqual(len(paths), 2, paths)
        self.assertFile(paths[0], "png", PNG)
        self.assertFile(paths[1], "jpg", JPG)
        self.assertEqual(term.file_kind(paths[0]), "image")

    def test_opencode_files_mime_only_document_and_multiple_assets(self):
        # Shape captured from ~/.local/share/opencode/opencode.db session_message (type=user) data.files:
        # {name, mime, data, source: {type: inline|uri, uri}, mention}. The last entry omits data to exercise
        # the source.uri fallback (source.uri is present on every local file entry).
        d = {"text": "[Image 1] les pieces jointes", "files": [
            {"name": "photo.png", "mime": "image/png", "data": b64(PNG), "source": {"type": "inline"},
             "mention": {"start": 0, "end": 9, "text": "[Image 1]"}},
            {"mime": "application/pdf", "data": b64(PDF)},
            {"name": "notes", "mime": "text/markdown", "data": b64(MD)},
            {"name": "shot.png", "mime": "image/png", "source": {"type": "uri", "uri": "file:///tmp/elsewhere/shot.png"}},
        ]}
        items = term._oc_items("m1", "user", d, [], True)
        self.assertEqual(len(items), 1)
        self.assertNotIn("N files", items[0]["text"])
        self.assertNotIn("[image]", items[0]["text"])
        paths = items[0].get("images") or []
        self.assertEqual(len(paths), 4, paths)
        self.assertFile(paths[0], "png", PNG)
        self.assertFile(paths[1], "pdf", PDF)
        self.assertEqual(term.file_kind(paths[1]), "pdf", "openCode MIME-only PDF is a file card")
        self.assertFile(paths[2], "md", MD)
        self.assertEqual(paths[3], "/tmp/elsewhere/shot.png")

    def test_opencode_documented_filepart_aliases(self):
        # FilePartInput in @opencode-ai/sdk documents filename/mime/url for opencode file attachments.
        d = {"text": "alias shape", "files": [
            {"filename": "photo.png", "mime": "image/png", "data": b64(PNG)},
            {"url": "data:image/jpeg;base64," + b64(JPG)},
        ]}
        item = term._oc_items("m2", "user", d, [], True)[0]
        paths = item.get("images") or []
        self.assertEqual(len(paths), 2, paths)
        self.assertFile(paths[0], "png", PNG)
        self.assertFile(paths[1], "jpg", JPG)

    def test_claude_queued_command_keeps_text_and_extracts_images(self):
        # Captured from ~/.claude/projects/*.jsonl attachment.queued_command.prompt:
        # image block {type, source: {type: base64, media_type, data}} plus text block.
        entry = {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": [
            {"type": "text", "text": "[Image #1][Image #2]look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(PNG)}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64(JPG)}},
        ]}}
        item = term._items(entry, 0)[0]
        self.assertEqual(item["text"], "[Image #1][Image #2]look")
        paths = item.get("images") or []
        self.assertEqual(len(paths), 2, paths)
        self.assertFile(paths[0], "png", PNG)
        self.assertFile(paths[1], "jpg", JPG)

    def test_all_asset_mime_extensions_resolve_and_match_frontend_kind(self):
        html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
        m = re.search(r"const FKIND=\{([^}]*)\}", html)
        self.assertIsNotNone(m)
        fkind = dict(re.findall(r'([\w]+|"[\w]+"):"(\w+)"', m.group(1)))
        fkind = {k.strip('"'): v for k, v in fkind.items()}
        for mime, ext in term._ASSET_EXT.items():
            self.assertTrue(ext in term.MEDIA or ext in term.DOCS, (mime, ext))
            self.assertIn(ext, fkind, (mime, ext))
            self.assertEqual(fkind[ext], term.file_kind("probe." + ext), (mime, ext))
            path = os.path.join(self.tmp, "probe." + ext)
            with open(path, "wb") as f:
                f.write(b"probe")
            found = term.doc_path("t1", path) or term.media_path("t1", path)
            self.assertIsNotNone(found, (mime, ext))
            self.assertEqual(found[0], os.path.realpath(path))

    def test_filename_derived_archive_extension_resolves_and_unknown_suffix_is_dropped(self):
        p = term._asset_path(b64(b"not-a-real-archive"), "", "archive.tgz")
        self.assertTrue(p.endswith(".gz"), p)
        self.assertIsNotNone(term.doc_path("t1", p), "a filename-derived .tgz attachment maps to a previewable path")
        self.assertEqual(term._asset_path(b64(b"opaque-bytes"), "application/octet-stream", "note.xyz"), "")
        self.assertEqual(term._asset_ref("/tmp/note.rtf"), "", "a referenced file with a dead extension is not attached")


if __name__ == "__main__":
    unittest.main()
