"""The issues UI no longer offers assigning an issue to Browsie (Browsie is driven by AI agents)."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RemoveBrowsieAssign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_no_assign_to_browsie_action(self):
        self.assertNotIn("Assign to Browsie", self.html)
        self.assertNotIn("Send to Browsie", self.html)
        self.assertNotRegex(self.html, r'\bid="iAgents"')
        self.assertNotRegex(self.html, r'\bid="iAgents(?:Box|Form|St)"')
        self.assertNotRegex(self.html, r'\bid="j(?:Prof|Eng|When|At|AtT|RepBox|Freq|Dow|Dom|Time|Quiet|Cancel|Send|Stop)"')
        self.assertNotRegex(self.html, r'\bid="(?:agentsbox|agentsProj)"')

    def test_no_ui_flow_calls_the_assignment_endpoints(self):
        self.assertNotIn("/api/agents/send", self.html)
        self.assertNotIn("/api/agents/stop", self.html)
        self.assertNotIn("function agentsSt", self.html)
        self.assertNotIn("function agentsBox", self.html)
        self.assertNotIn("function agentsTag", self.html)
        self.assertNotIn("function agentsEvents", self.html)
        self.assertNotIn("default Browsie profile", self.html)
        self.assertNotIn("Used when an issue is assigned to Browsie", self.html)

    def test_issue_dialog_keeps_assign_to_agent(self):
        self.assertIn('id="iClaude"', self.html)
        self.assertIn("Assign to agent", self.html)


if __name__ == "__main__":
    unittest.main()
