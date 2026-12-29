"""Terminal toolbar: Talk is a phone-icon-only button, add-terminal is "+" plus a terminal icon."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function(src, name):
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    depth, j = 0, src.find("{", i)
    while j < len(src):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


class ToolbarIcons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_talk_button_is_phone_icon_only(self):
        self.assertRegex(self.html, r"\bphone\s*:\s*'<[^']*'", "a phone icon is defined")
        talk = _function(self.html, "talkBarBtn")
        self.assertIn('si("phone")', talk)
        self.assertNotIn('si("mic")', talk, "the Talk button no longer uses the microphone icon")
        self.assertNotRegex(talk, r"<span[^>]*class=\"[^\"]*\blb\b", "no visible text label in the Talk button")
        self.assertNotIn(">Talk<", talk)
        self.assertIn("aria-label=", talk)
        self.assertIn("title=", talk)

    def test_talk_paint_updates_accessible_label_when_toggled(self):
        paint = _function(self.html, "talkPaint")
        self.assertIn("aria-label", paint)
        self.assertIn("title", paint)
        self.assertNotIn('querySelector(".lb")', paint)

    def test_add_terminal_button_is_plus_and_terminal_icon(self):
        bar = _function(self.html, "termBar")
        m = re.search(r'<button[^>]*class="tadd tnew"[^>]*>(.*?)</button>', bar, flags=re.S)
        self.assertIsNotNone(m, "add-terminal button found in the terminal toolbar")
        inner = m.group(1)
        self.assertIn('si("plus")', inner)
        self.assertIn('si("term")', inner, "the add-terminal button shows a terminal icon")
        self.assertNotIn("<span", inner, "no visible text label in the add-terminal button")
        self.assertNotIn('si("chev")', inner, "no dropdown chevron in the add-terminal button")
        self.assertRegex(m.group(0), r'aria-label="[^"]+"')
        self.assertRegex(m.group(0), r'title="[^"]+"')

    def test_add_terminal_icons_are_not_hidden_on_touch(self):
        self.assertNotRegex(self.html, r"\.tbar \.tnew svg\.i\{display:none\}")
        self.assertNotRegex(self.html, r"\.tbar \.tnew>svg\.i:last-child\{display:none\}")


if __name__ == "__main__":
    unittest.main()
