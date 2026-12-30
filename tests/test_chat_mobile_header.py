"""Narrow Chat header stays on one line: compact selector, no clipped count, no overflowing actions."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _style(html):
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))


def _media_blocks(css):
    out = []
    for m in re.finditer(r"@media[^{]*\{", css):
        i = m.end()
        depth = 1
        j = i
        while j < len(css) and depth:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        out.append((m.group(0)[len("@media"):-1].strip(), css[i:j - 1]))
    return out


def _rules(body):
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", body):
        yield m.group(1).strip(), m.group(2)


def _decls(body, selector):
    out = {}
    for head, decl in _rules(body):
        if any(s.strip() == selector for s in head.split(",")):
            out.update({k.strip(): v.strip() for k, v in
                        (part.split(":", 1) for part in decl.split(";") if ":" in part)})
    return out


class ChatMobileHeader(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.css = _style(f.read())
        self.blocks = _media_blocks(self.css)

    def test_mobile_chat_header_compact_selectors_do_not_overflow(self):
        coarse = "\n".join(b for m, b in self.blocks
                           if "max-width:800px" in m and "pointer:coarse" in m)
        self.assertTrue(coarse, "narrow touch layout exists")
        tcur = _decls(coarse, ".termhost.chatmode .tbar .tcur")
        self.assertEqual(tcur.get("overflow"), "hidden", "chat selector clips its own content instead of spilling over the view controls")
        self.assertIn("padding", tcur)
        self.assertEqual(_decls(coarse, ".termhost.chatmode .tbar .tcur small").get("display"), "none",
                         "the terminal count badge does not crowd out the terminal title in the chat header")
        self.assertEqual(_decls(coarse, ".termhost.chatmode .tbar .tcur b").get("flex"), "1 1 auto",
                         "the title takes the remaining room and truncates with an ellipsis")

    def test_narrow_chat_header_actions_stay_inline_and_hide_long_notification_label(self):
        self.assertEqual(_decls(self.css, ".termhost.chatmode .tbar .tctl").get("flex"), "none",
                         "chat header controls keep their natural width beside the tabs")
        narrow = [b for m, b in self.blocks if "max-width:800px" in m]
        hidden = "\n".join(b for b in narrow if ".termhost.chatmode" in b and "[data-tnotif]" in b)
        self.assertTrue(hidden, "narrow chat header hides the long notification prompt")
        self.assertRegex(hidden, r"[^{}]*\[data-tnotif\][^{}]*\{[^{}]*display\s*:\s*none")


if __name__ == "__main__":
    unittest.main()
