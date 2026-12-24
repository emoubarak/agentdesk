import os, unittest
from unittest import mock

import routines_cal


class Aliases(unittest.TestCase):
    def test_other_field_names_and_statuses_are_mapped(self):
        source = {"jobs": [{"id": "a", "enabled": True, "final": {"state_": "crashed_hard"}}]}
        aliases = {"jobs": "tasks", "enabled": "active", "final": "last", "state_": "status", "crashed": "failed"}
        with mock.patch.object(routines_cal, "ALIASES", aliases):
            got = routines_cal._normalize(source)
        self.assertEqual(got, {"tasks": [{"id": "a", "active": True, "last": {"status": "failed_hard"}}]})
        self.assertEqual([f["id"] for f in routines_cal.failures(got)], ["a"])
