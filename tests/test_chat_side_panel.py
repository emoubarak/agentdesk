"""The Chat view has a collapsible left panel with chat info and shared media."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ChatSidePanel(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.html = f.read()
        self.style = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", self.html, flags=re.S))
        self.script = "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", self.html, flags=re.S))

    def test_panel_is_part_of_the_chat_view(self):
        self.assertIn('class="cside"', self.script, "the chat view builds its left side panel")
        self.assertIn('class="csideBd"', self.script, "a backdrop closes the panel on narrow screens")
        self.assertIn("This chat", self.script, "the panel has a chat information section")
        self.assertIn("Shared media", self.script, "the panel has a shared media section")
        self.assertIn("<div class=\"cmain\">", self.script, "the conversation lives beside the panel, not inside it")

    def test_panel_layout_and_mobile_drawer(self):
        self.assertRegex(self.style, r"\.tchat\s*\{[^}]*display:\s*flex")
        self.assertIn(".tchat .cside{", self.style)
        self.assertIn(".tchat .cside[hidden]{display:none}", self.style)
        self.assertIn(".tchat .cside{position:absolute", self.style, "the panel overlays the chat on mobile")
        pos = self.style.index(".tchat .cside{position:absolute")
        self.assertIn("@media(max-width:700px){", self.style[max(0, pos - 1200):pos])

    def test_toggle_persists_and_updates_every_chat(self):
        self.assertIn("localStorage.chatSide", self.script)
        self.assertIn("function chatSideSet(open,persist)", self.script)
        self.assertIn('localStorage.chatSide=chatSideOpen?"on":"off"', self.script)
        self.assertIn("c.side.hidden=!chatSideOpen", self.script)
        self.assertIn('data-cside aria-controls="cside-', self.script)
        self.assertIn("if(d.cside!==undefined){chatSideSet(!chatSideOpen,true);return}", self.script)
        self.assertIn("if(d.csideClose!==undefined){chatSideSet(false,true);return}", self.script)

    def test_info_and_shared_media_are_listed_and_openable(self):
        for label in ("Terminal", "Project", "Agent", "Status", "Session", "Messages"):
            self.assertIn('"%s"' % label, self.script, "chat info shows %s" % label)
        self.assertIn("function chatMediaList(c)", self.script)
        self.assertIn("userFiles(it.text,it.images,c.id).paths", self.script)
        self.assertIn("for(const p of mediaPaths(raw))add(p,dirs)", self.script)
        self.assertIn("for(const p of docPaths(raw))add(p,dirs)", self.script)
        self.assertIn('data-cside-media="${i}"', self.script)
        self.assertIn('const sm=e.target.closest("[data-cside-media]")', self.script)
        self.assertIn("openFilePreview({id:c.id,p,dirs:dd,name,gallery:g,chatGallery:g});return", self.script)


if __name__ == "__main__":
    unittest.main()
