"""The issues dialog no longer offers "Assign to Browsie"."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _style(html):
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S))


class AssignToBrowsieRemoved(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_phrase_is_gone_from_the_page(self):
        self.assertNotIn("Assign to Browsie", self.html)

    def test_issue_dialog_actions_do_not_include_the_button(self):
        row = re.search(r'<span class="dbtns">(.*?)</span>', self.html, flags=re.S)
        self.assertIsNotNone(row, "issue dialog action row is missing")
        self.assertNotIn("iAgents", row.group(1))
        self.assertNotIn("Browsie", row.group(1))
        self.assertIn('id="iClaude"', row.group(1))

    def test_assign_control_and_form_are_not_shown(self):
        css = _style(self.html)
        self.assertRegex(
            css,
            r"#iAgents\s*,\s*#iAgentsForm\s*\{[^}]*display\s*:\s*none\s*!important",
        )


if __name__ == "__main__":
    unittest.main()
