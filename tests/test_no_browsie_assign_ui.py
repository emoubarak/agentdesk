"""The issues view no longer offers "Assign to Browsie" or its assignment form."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoBrowsieAssignUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_assign_to_browsie_button_and_form_are_gone(self):
        self.assertNotIn("Assign to Browsie", self.html)
        self.assertNotIn("Send to Browsie", self.html)
        for elem_id in ("iAgents", "iAgentsBox", "iAgentsForm", "iAgentsSt", "jSend",
                        "jProf", "jEng", "jWhen", "jCancel", "agentsProj"):
            self.assertNotRegex(self.html, rf'\bid="{elem_id}"', f"leftover assignment UI #{elem_id}")
        self.assertNotIn("Default Browsie profile", self.html)

    def test_no_frontend_assignment_flow_remains(self):
        self.assertNotIn("/api/agents/send", self.html)
        self.assertNotIn("/api/agents/stop", self.html)
        self.assertNotRegex(self.html, r'\$\("#iAgents')
        self.assertNotIn("assign the issue to Browsie again", self.html)

    def test_assign_to_agent_stays(self):
        self.assertIn('id="iClaude"', self.html)
        self.assertIn("Assign to agent", self.html)


if __name__ == "__main__":
    unittest.main()
