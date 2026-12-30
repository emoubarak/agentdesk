"""Chat view: user input images and assets from conversations become previewable files, like output files."""
import base64, json, os, pathlib, shutil, subprocess, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="dash-input-att-")
os.environ["DASH_CONFIG"] = os.devnull
os.environ["DASH_HOME"] = TMP
os.environ["DASH_TERM_STATE"] = os.path.join(TMP, "term")
os.environ["DASH_TERM_IMG"] = os.path.join(TMP, "term-images")
sys.path.insert(0, ROOT)
import term  # noqa: E402
from unittest import mock  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"input-image-one"
JPG = b"\xff\xd8\xff\xe0" + b"input-image-two"
PDF = b"%PDF-1.4\n%input asset\n"
B = lambda b: base64.b64encode(b).decode()
R = lambda p: pathlib.Path(p).read_bytes()

# Fixture shapes checked against real transcripts on this machine (no network):
# - Claude: ~/.claude/projects/*/*.jsonl user line with content blocks text + image
#   {type, source:{type:"base64", media_type, data}}, and attachment.queued_command.prompt as a list;
# - Pi: ImageContent {type:"image", data, mimeType} in message.content (types.d.ts and real sessions);
# - opencode: session_message.data user.files entries
#   {name, mime, data, source:{type:"uri", uri:"file:///..."} | {type:"inline"}, mention};
#   FilePartInput also accepts a url (data: URI or file: URL).
CLAUDE_USER = {"type": "user", "uuid": "u1", "message": {"role": "user", "content": [
    {"type": "text", "text": "[Image #1] [Image #2] regarde ces deux images"},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B(PNG)}},
    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": B(JPG)}},
]}}
CLAUDE_QUEUED = {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": [
    {"type": "text", "text": "[Image #1]look"},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B(PNG)}},
]}}
PI_USER = {"type": "message", "id": "p1", "message": {"role": "user", "content": [
    {"type": "text", "text": "lis ca"},
    {"type": "image", "data": B(JPG), "mimeType": "image/jpeg"},
]}}


class InputAttachments(unittest.TestCase):
    def test_claude_user_images_stay_with_message_as_previews(self):
        item = term._items(CLAUDE_USER, 0)
        self.assertEqual(len(item), 1, "one user message, not a separate chip item per attachment")
        it = item[0]
        self.assertIn("[Image #1]", it["text"], "the original markers stay for voice reading")
        imgs = it.get("images") or []
        self.assertEqual(len(imgs), 2, "both input images are attached")
        self.assertEqual([R(p) for p in imgs], [PNG, JPG])
        self.assertTrue(all(os.path.dirname(p) == term.TERM_IMG for p in imgs))
        self.assertEqual([term.file_kind(p) for p in imgs], ["image", "image"])

    def test_claude_queued_command_image(self):
        item = term._items(CLAUDE_QUEUED, 0)
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0]["text"], "[Image #1]look")
        self.assertEqual(len(item[0].get("images") or []), 1)
        self.assertEqual(R(item[0]["images"][0]), PNG)

    def test_claude_image_only_keeps_a_marker(self):
        o = {"type": "user", "uuid": "u2", "message": {"content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B(PNG)}}]}}
        item = term._items(o, 0)
        self.assertEqual(item[0]["text"], "[image]")
        self.assertEqual(len(item[0].get("images") or []), 1)

    def test_pi_image_blocks(self):
        item = term._pi_items(PI_USER, 0)
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0]["role"], "user")
        imgs = item[0].get("images") or []
        self.assertEqual(len(imgs), 1)
        self.assertEqual(R(imgs[0]), JPG)
        only = term._pi_items({"type": "message", "id": "p2", "message": {"role": "user", "content": [
            {"type": "image", "data": B(JPG), "mimeType": "image/jpeg"}]}}, 0)
        self.assertEqual(only[0]["text"], "[image]", "an image-only message keeps a marker for voice reading")
        self.assertEqual(len(only[0].get("images") or []), 1)

    def test_opencode_real_inline_and_uri_files(self):
        # real opencode entry: data is base64, source is a file URI (or inline), with the mention marker
        d = {"text": "[Image 1] lis la capture et le rapport", "files": [
            {"name": "capture.png", "mime": "image/png", "data": B(PNG),
             "source": {"type": "uri", "uri": "file:///home/dev/.local/share/agentdesk/term-images/capture.png"},
             "mention": {"start": 0, "end": 9, "text": "[Image 1]"}},
            {"name": "rapport.pdf", "mime": "application/pdf", "data": B(PDF), "source": {"type": "inline"}},
        ]}
        item = term._oc_items("m1", "user", d, [], True)
        self.assertEqual(len(item), 1)
        it = item[0]
        imgs = it.get("images") or []
        self.assertEqual(len(imgs), 2, "multiple attachments in one message")
        self.assertEqual([R(p) for p in imgs], [PNG, PDF])
        self.assertEqual([term.file_kind(p) for p in imgs], ["image", "pdf"])
        # uri source without data (real uri source shape): falls back to the file on disk
        d2 = tempfile.mkdtemp(prefix="dash-oc-uri-")
        self.addCleanup(shutil.rmtree, d2, True)
        disk = os.path.join(d2, "shot.png")
        pathlib.Path(disk).write_bytes(PNG)
        d = {"text": "[Image 1]", "files": [
            {"name": "shot.png", "mime": "image/png", "source": {"type": "uri", "uri": "file://" + disk},
             "mention": {"start": 0, "end": 9, "text": "[Image 1]"}}]}
        it = term._oc_items("m2", "user", d, [], True)[0]
        self.assertEqual(it["text"], "[Image 1]")
        self.assertEqual(len(it.get("images") or []), 1)
        self.assertEqual(R(it["images"][0]), PNG)

    def test_opencode_data_uri_and_url_forms(self):
        d = {"text": "", "files": [
            {"name": "shot.png", "mime": "image/png", "url": "data:image/png;base64," + B(PNG)},
            {"name": "doc.pdf", "mime": "application/pdf", "url": "data:application/pdf;base64," + B(PDF)},
        ]}
        it = term._oc_items("m3", "user", d, [], True)[0]
        self.assertEqual(it["text"], "[image]\n[image]")
        imgs = it.get("images") or []
        self.assertEqual([R(p) for p in imgs], [PNG, PDF])
        self.assertEqual([term.file_kind(p) for p in imgs], ["image", "pdf"])

    def test_claude_file_url_and_data_uri_sources(self):
        d = tempfile.mkdtemp(prefix="dash-claude-url-")
        self.addCleanup(shutil.rmtree, d, True)
        disk = os.path.join(d, "url-shot.png")
        pathlib.Path(disk).write_bytes(PNG)
        o = {"type": "user", "uuid": "u3", "message": {"role": "user", "content": [
            {"type": "image", "source": {"type": "url", "url": "file://" + disk}},
            {"type": "image", "source": {"type": "url", "url": "data:image/jpeg;base64," + B(JPG)}},
        ]}}
        it = term._items(o, 0)[0]
        imgs = it.get("images") or []
        self.assertEqual([R(p) for p in imgs], [PNG, JPG])
        self.assertEqual(it["text"], "[image]\n[image]")

    def test_remote_host_serves_saved_local_attachments(self):
        png = term._save_attachment(B(PNG), "image/png", "remote-shot.png")
        pdf = term._save_attachment(B(PDF), "application/pdf", "remote-doc.pdf")
        self.assertTrue(png and pdf)
        with mock.patch.object(term, "host_of", return_value=term.REMOTE_ID):
            self.assertEqual(term.media_path("t1", png), (os.path.realpath(png), "image/png"))
            self.assertEqual(term.doc_path("t1", pdf), (os.path.realpath(pdf), "application/pdf"))
        # _existing_attachment maps remote paths and the shared-home view (REMOTE_VIEW) before checking the file
        d = tempfile.mkdtemp(prefix="dash-remote-")
        self.addCleanup(shutil.rmtree, d, True)
        home, remote = os.path.join(d, "home"), os.path.join(d, "remote")
        os.makedirs(os.path.join(home, "shared"))
        os.makedirs(os.path.join(remote, "proj"))
        local_pic = os.path.join(home, "shared", "pic.png")
        remote_doc = os.path.join(remote, "proj", "doc.pdf")
        pathlib.Path(local_pic).write_bytes(PNG)
        pathlib.Path(remote_doc).write_bytes(PDF)
        with mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "REMOTE_VIEW", "/mnt/dash-home"), \
                mock.patch.object(term, "REMOTE_MOUNT", remote):
            self.assertEqual(term._existing_attachment("file:///mnt/dash-home/shared/pic.png", term.REMOTE_ID),
                             os.path.realpath(local_pic))
            self.assertEqual(term._existing_attachment(os.path.join(home, "proj", "doc.pdf"), term.REMOTE_ID),
                             os.path.realpath(remote_doc))

    def test_attachments_prune_old_and_cap_folder(self):
        d = tempfile.mkdtemp(prefix="dash-prune-")
        self.addCleanup(shutil.rmtree, d, True)
        with mock.patch.object(term, "TERM_IMG", d):
            term._ATT_CACHE.clear()
            old = os.path.join(d, "old.png")
            pathlib.Path(old).write_bytes(b"old")
            os.utime(old, (time.time() - 8 * 86400, time.time() - 8 * 86400))
            term._save_attachment(B(PNG + b"prune1"), "image/png", "fresh.png")
            self.assertFalse(os.path.exists(old), "files older than 7 days are pruned like uploaded files")
            with mock.patch.object(term, "_ATT_MAX_FILES", 2):
                for i in range(3):
                    p = term._save_attachment(B(PNG + ("cap%d" % i).encode()), "image/png", "cap%d.png" % i)
                    self.assertTrue(os.path.isfile(p))
                left = [x for x in os.listdir(d) if x.endswith(".png")]
                self.assertLessEqual(len(left), 2, "the folder stays capped when chats reference many attachments")

    def test_chat_ui_renders_image_only_after_marker_chip(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()

        def between(a, b):
            i = html.index(a)
            j = html.index(b, i)
            return html[i:j]

        js = r"""
const userSrc = __USER__, chatUSrc = __CHATU__, renderSrc = __RENDER__;
const window = { marked: null, DOMPurify: null };
const J = JSON.stringify;
const si = k => '<svg class="i" data-i="' + k + '"></svg>';
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const FKIND = { png: "image", jpg: "image", jpeg: "image", gif: "image", webp: "image", pdf: "pdf", md: "markdown" };
const canonP = p => String(p).replace(/^\/home\/[^/]+\//, "").replace(/^\/+/, "");
const fBase = p => String(p).split("/").pop() || String(p);
const fKind = p => { const e = String(p).split(".").pop().toLowerCase(); return FKIND[e] || "file"; };
const isMedia = p => ["image", "video", "audio"].includes(fKind(p));
const fURL = (id, p) => `/api/term/${fKind(p) === "image" || fKind(p) === "video" ? "media" : "file"}?id=${id}&p=${encodeURIComponent(p)}`;
const mediaFig = () => "", fileHtml = () => "", dirsAdd = () => {}, docsRegAdd = () => {};
eval(userSrc + "\n" + chatUSrc + "\n" + renderSrc);
const appended = [];
const msgs = {
  lastElementChild: null,
  querySelectorAll: () => [],
  insertAdjacentHTML(pos, h) {
    this.lastElementChild = { html: h, querySelector: sel => sel === ".ichip" && h.includes('class="ichip"') ? {} : null };
    appended.push(h);
  }
};
const c = { id: "t1", seen: new Set(), items: [], dirty: false, msgs, oldR: [], docs: {}, group: null, tools: new Map() };
chatRender(c, [
  { id: "1", role: "user", text: "[Image #1]" },
  { id: "2", role: "user", text: "[image]", images: ["/home/dev/.local/share/agentdesk/term-images/input-only.png"] }
]);
if (!appended[0] || !appended[0].includes('class="ichip"')) throw new Error("first marker-only bubble has no .ichip");
if (appended.length < 2) throw new Error("image-only user message was skipped after the marker chip");
if (!appended[1].includes('class="bimgs"') || !appended[1].includes("input-only.png"))
  throw new Error("second bubble has no input image preview");
"""
        js = (js.replace("__USER__", json.dumps(between("function userFiles(", "function chatU(")))
                .replace("__CHATU__", json.dumps(between("function chatU(", "function cimgPaint(")))
                .replace("__RENDER__", json.dumps(between("function chatRender(", "function chatCopies("))))
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)


if __name__ == "__main__":
    unittest.main()
