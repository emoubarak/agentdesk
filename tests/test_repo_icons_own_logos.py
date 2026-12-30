"""Each repository picks its own logo, not a client site's logo nested in the same clone."""
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import repo_icons  # noqa: E402


def png(w, h):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    raw = b"".join(b"\x00" + b"\x00\x00\x00\x00" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"></svg>'


class OwnLogo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="own-icons-test-")
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def put(self, rel, data):
        p = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        return p

    def test_browsie_app_icon_named_after_repo_is_found(self):
        self.put("browsie/browsie/static/icons/browsie-192.png", png(192, 192))
        self.put("browsie/browsie/static/icons/browsie-512.png", png(512, 512))
        self.put("data/files/1/photo.png", png(64, 64))
        m = repo_icons.meta("mahdidaemon/browsie", "", self.dir)
        self.assertEqual(m["asset"], "browsie/browsie/static/icons/browsie-192.png")

    def test_ksur_client_prefers_its_own_logo_not_a_client_site(self):
        self.put("central-garage/images/favicon.svg", SVG)
        self.put("aminas/assets/apple-touch-icon.png", png(180, 180))
        self.put("assets/logo-ksur.svg", SVG)
        m = repo_icons.meta("acme-client-org/ksur-client", "", self.dir)
        self.assertEqual(m["asset"], "assets/logo-ksur.svg")

    def test_the_icon_client_prefers_its_own_logo_not_a_client_site(self):
        self.put("baudouin-dereine/favicon.svg", SVG)
        self.put("forestpneus/images/favicon.svg", SVG)
        self.put("assets/the-icon-logo.svg", SVG)
        m = repo_icons.meta("acme-client-org/the-icon-client", "", self.dir)
        self.assertEqual(m["asset"], "assets/the-icon-logo.svg")

    def test_client_collections_ignore_nested_site_logos_when_no_own_logo(self):
        self.put("central-garage/images/favicon.svg", SVG)
        self.put("ghizoplast/assets/images/favicon.png", png(64, 64))
        self.assertEqual(repo_icons.assets(self.dir, "acme-client-org/ksur-client"), [])
        self.put("baudouin-dereine/favicon.svg", SVG)
        self.assertEqual(repo_icons.assets(self.dir, "acme-client-org/the-icon-client"), [])

    def test_site_favicon_is_found(self):
        self.put("site/favicon.svg", SVG)
        self.assertEqual(repo_icons.assets(self.dir, "acme/tool"), ["site/favicon.svg"])

    def test_resources_icon_is_found(self):
        self.put("resources/icon.png", png(64, 64))
        self.assertEqual(repo_icons.assets(self.dir, "acme/tool"), ["resources/icon.png"])

    def test_src_tauri_icons_icon_is_found(self):
        self.put("src-tauri/icons/icon.png", png(64, 64))
        self.assertEqual(repo_icons.assets(self.dir, "acme/tool"), ["src-tauri/icons/icon.png"])

    def test_nested_client_folder_under_allowlisted_root_is_rejected(self):
        self.put("public/central-garage/favicon.svg", SVG)
        self.assertEqual(repo_icons.assets(self.dir, "acme-client-org/ksur-client"), [])
        self.assertEqual(repo_icons.assets(self.dir, "acme/tool"), [])
        self.put("assets/logo-ksur.svg", SVG)
        m = repo_icons.meta("acme-client-org/ksur-client", "", self.dir)
        self.assertEqual(m["asset"], "assets/logo-ksur.svg")

    def test_unknown_root_folder_still_falls_back_for_other_repos(self):
        self.put("custom-root/favicon.svg", SVG)
        self.assertEqual(repo_icons.assets(self.dir, "acme/tool"), ["custom-root/favicon.svg"])


if __name__ == "__main__":
    unittest.main()
