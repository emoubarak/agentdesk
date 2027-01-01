"""The issues view no longer offers "Assign to Browsie", and nothing of that flow is left in the page."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AssignToBrowsieRemoved(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_no_wording_offers_the_assignment(self):
        self.assertNotRegex(self.html, r"(?i)assign (the issue |it )?to browsie")

    def test_button_form_and_default_profile_are_gone(self):
        ids = ("iAgents", "iAgentsForm", "jProf", "jEng", "jWhen", "jAt", "jAtT", "jFreq", "jDow", "jDom",
               "jTime", "jQuiet", "jCancel", "jSend", "agentsProj")
        left = [i for i in ids if re.search(rf"""(["'#]){i}(?![\w-])""", self.html)]
        self.assertEqual(left, [])

    def test_the_page_sends_no_issue_to_browsie(self):
        self.assertNotIn("/api/agents/send", self.html)

    def test_tasks_already_sent_can_still_be_followed_and_stopped(self):
        self.assertIn('id="iAgentsSt"', self.html)
        self.assertIn("/api/agents/stop", self.html)


if __name__ == "__main__":
    unittest.main()
