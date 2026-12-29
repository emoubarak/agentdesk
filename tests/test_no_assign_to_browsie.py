"""The issues view no longer offers Assign to Browsie: its button, assignment form and flow are gone."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoAssignToBrowsie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_assign_button_and_form_are_removed(self):
        self.assertNotIn("Assign to Browsie", self.html)
        self.assertNotIn("Send to Browsie", self.html)
        for elem_id in ("iAgents", "iAgentsBox", "iAgentsSt", "iAgentsForm", "jProf", "jEng", "jWhen",
                        "jFreq", "jDow", "jDom", "jTime", "jAt", "jAtT", "jQuiet", "jCancel", "jSend",
                        "jStop", "agentsbox", "agentsProj"):
            self.assertNotRegex(self.html, r'\bid="%s"' % re.escape(elem_id), f"leftover #{elem_id}")

    def test_no_leftover_assignment_flow(self):
        self.assertNotIn("/api/agents/send", self.html)
        self.assertNotIn("/api/agents/stop", self.html)
        self.assertNotIn("function agentsBox(", self.html)
        self.assertNotIn("function agentsSt(", self.html)
        self.assertNotIn("assign the issue to Browsie", self.html)

    def test_assign_to_agent_stays_available(self):
        self.assertIn('id="iClaude"', self.html)
        self.assertIn("Assign to agent", self.html)


if __name__ == "__main__":
    unittest.main()
