"""The issue view no longer offers the "Assign to Browsie" action."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RemoveAssignToBrowsie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_issue_dialog_has_no_browsie_assignment_action(self):
        m = re.search(r'<dialog id="iDlg">.*?</dialog>', self.html, flags=re.S)
        self.assertIsNotNone(m, "issue dialog is missing")
        dialog = m.group(0)
        self.assertNotIn("Assign to Browsie", dialog)
        self.assertIsNone(re.search(r'\bid="iAgents(?:Box)?"', dialog),
                          "the issue dialog still carries the Browsie assignment controls")

    def test_assign_to_browsie_label_is_gone(self):
        self.assertNotIn("Assign to Browsie", self.html)

    def test_no_visible_browsie_assignment_controls_remain(self):
        legacy = re.search(r'<div id="iAgentsLegacy"([^>]*)>', self.html)
        self.assertIsNotNone(legacy, "legacy hidden mount missing")
        self.assertRegex(legacy.group(1), r'\bhidden\b')
        box = re.search(r'id="agentsbox"[^>]*>', self.html)
        self.assertIsNotNone(box, "project Browsie box is missing")
        self.assertRegex(box.group(0), r'\bhidden\b')


if __name__ == "__main__":
    unittest.main()
