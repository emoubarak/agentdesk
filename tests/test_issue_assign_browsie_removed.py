"""Issues view: "Assign to Browsie" is gone from the issue dialog, and no part of its send flow is left in the page."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AssignToBrowsieRemoved(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_issue_dialog_has_no_assign_to_browsie_button(self):
        self.assertNotIn("Assign to Browsie", self.html)
        self.assertIsNone(re.search(r'<button[^>]*\bid="iAgents"', self.html))

    def test_no_leftover_browsie_send_flow(self):
        leftovers = ("iAgents", "jSend", "jCancel", "jStop", "jProf", "jWhen", "Send to Browsie",
                     "/api/agents/send", "/api/agents/stop", "canAgents", "agentsSt(", "agentsCron")
        for leftover in leftovers:
            self.assertNotIn(leftover, self.html, f"{leftover} is still in index.html")

    def test_assign_to_agent_button_is_kept(self):
        self.assertIn('id="iClaude"', self.html)
        self.assertIn('$("#iClaude").onclick', self.html)


if __name__ == "__main__":
    unittest.main()
