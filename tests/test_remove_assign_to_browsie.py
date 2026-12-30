"""The issues UI no longer offers "Assign to Browsie" or its assignment flow."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RemoveAssignToBrowsie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_assign_to_browsie_button_and_form_are_gone(self):
        self.assertNotIn("Assign to Browsie", self.html)
        self.assertNotIn("Send to Browsie", self.html)
        for elem_id in (
            "iAgents", "iAgentsBox", "iAgentsSt", "iAgentsForm",
            "jProf", "jEng", "jWhen", "jAt", "jAtT", "jFreq", "jDow", "jDom",
            "jTime", "jQuiet", "jCancel", "jSend", "jStop",
            "agentsbox", "agentsProj",
        ):
            self.assertNotRegex(
                self.html,
                r'\bid=["\']' + re.escape(elem_id) + r'["\']',
                f"leftover Browsie assignment element #{elem_id}",
            )

    def test_no_browsie_assignment_flow_or_project_panel_remains(self):
        for ref in (
            "/api/agents/send", "/api/agents/stop", '"#iAgents"', '"#jProf"',
            '"#jSend"', '"#agentsProj"', "agentsBox(", "agentsTag(", "agentsEvents(",
            "loadAgents(",
        ):
            self.assertNotIn(ref, self.html, f"leftover Browsie assignment flow reference {ref}")

    def test_assign_to_agent_button_stays(self):
        self.assertIn('id="iClaude"', self.html)
        self.assertIn("Assign to agent", self.html)


if __name__ == "__main__":
    unittest.main()
