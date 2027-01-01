"""The issues view no longer assigns issues to Browsie; issues already linked can still be followed and stopped."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
    HTML = f.read()


class NoBrowsieAssign(unittest.TestCase):
    def test_no_assign_action_or_flow(self):
        for gone in ("Assign to Browsie", "Send to Browsie", 'id="iAgents"', 'id="iAgentsForm"', "agentsProj",
                     "/api/agents/send", "assigned to Browsie."):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, HTML)

    def test_existing_links_are_still_tracked(self):
        for kept in ('id="iAgentsSt"', "/api/agents/stop", "agentsTag(i,repo)", "agentsEvents(a,b)"):
            with self.subTest(kept=kept):
                self.assertIn(kept, HTML)


if __name__ == "__main__":
    unittest.main()
