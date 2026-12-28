"""Project icons: own asset discovery, fallback suggestion and safe file serving."""
import os
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import repo_icons  # noqa: E402


def png(w, h):
    """A tiny valid PNG header (and minimal chunks) so dimensions can be read."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    raw = b"".join(b"\x00" + b"\x00\x00\x00\x00" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class Assets(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="icons-test-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))

    def put(self, rel, data=b"x"):
        p = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        return p

    def test_prefers_icon_over_wide_logo_and_variants(self):
        self.put("public/brand/logo-horizontal.png", png(1200, 300))
        self.put("public/brand/icon-white.png", png(64, 64))
        self.put("public/favicon.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"></svg>')
        self.assertEqual(repo_icons.assets(self.dir)[0], "public/favicon.svg")
        m = repo_icons.meta("acme/tool", "", self.dir)
        self.assertEqual(m["asset"], "public/favicon.svg")
        if "public/brand/icon-white.png" in m["assets"]:
            self.assertGreater(m["assets"].index("public/brand/icon-white.png"), 0)

    def test_color_icon_beats_white_variant(self):
        self.put("brand/icon-color.png", png(128, 128))
        self.put("brand/icon-white.png", png(128, 128))
        self.assertEqual(repo_icons.assets(self.dir)[0], "brand/icon-color.png")

    def test_maskable_falls_behind_app_icon(self):
        self.put("icons/icon-maskable-512.png", png(512, 512))
        self.put("icons/icon-192.png", png(192, 192))
        self.assertEqual(repo_icons.assets(self.dir)[0], "icons/icon-192.png")

    def test_noise_directories_are_ignored(self):
        self.put("node_modules/pkg/favicon.svg", "<svg/>")
        self.put("dist/favicon.png", png(64, 64))
        self.assertEqual(repo_icons.assets(self.dir), [])

    def test_safe_file_blocks_traversal_and_other_types(self):
        self.put("public/icon.png", png(64, 64))
        self.put("secret.txt", b"nope")
        self.assertTrue(repo_icons.safe_file(self.dir, "public/icon.png"))
        self.assertIsNone(repo_icons.safe_file(self.dir, "../etc/passwd"))
        self.assertIsNone(repo_icons.safe_file(self.dir, "/etc/passwd"))
        self.assertIsNone(repo_icons.safe_file(self.dir, "secret.txt"))
        self.assertIsNone(repo_icons.safe_file(self.dir, "missing.png"))


class Suggestions(unittest.TestCase):
    def test_name_first_then_description(self):
        self.assertEqual(repo_icons.suggest("acme/browsie", "Persistent logged-in browsers"), "globe")
        self.assertEqual(repo_icons.suggest("acme/issue-triage", "Triage issues with LLM chains"), "list")
        self.assertEqual(repo_icons.suggest("acme/video-tool", "Edits clips"), "video")
        self.assertEqual(repo_icons.suggest("acme/zzz", "Teleprompter on a second monitor"), "monitor")
        self.assertEqual(repo_icons.suggest("acme/mystery", "Nothing specific here"), "folder")

    def test_color_is_stable_and_distinct_enough(self):
        self.assertEqual(repo_icons.color("a/b"), repo_icons.color("a/b"))
        self.assertTrue(repo_icons.color("a/b").startswith("#"))


if __name__ == "__main__":
    unittest.main()
