import os, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agy_usage as cu


class ResetPassed(unittest.TestCase):
    def test_passed_reset_is_reread(self):
        old = {"limits": [{"percent": 93, "resets_at": "2020-01-01T00:00:00+00:00"}]}
        cu._CACHE.update(t=time.time(), res=old)
        calls = []
        cu._fetch = lambda: calls.append(1) or {"limits": [{"percent": 0, "resets_at": "2099-01-01T00:00:00+00:00"}]}
        self.assertEqual(cu.usage()["limits"][0]["percent"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cu.usage()["limits"][0]["percent"], 0)
        self.assertEqual(len(calls), 1)

    def test_failure_after_reset_does_not_keep_the_old_value(self):
        cu._CACHE.update(t=time.time(), res={"limits": [{"percent": 93, "resets_at": "2020-01-01T00:00:00+00:00"}]})
        calls = []
        cu._fetch = lambda: calls.append(1) or {"error": "HTTP 429"}
        self.assertIn("error", cu.usage())
        cu.usage()
        self.assertEqual(len(calls), 1)

    def test_invalid_formats(self):
        self.assertFalse(cu._reset_passed({"limits": [{"resets_at": None}, {}]}))
        self.assertFalse(cu._reset_passed(None))

    def test_five_hour_reset_passed_is_reread(self):
        old = {"limits": [{"percent": 50, "resets_at": "2099-01-01T00:00:00+00:00"}],
               "five_hour": {"percent": 100, "resets_at": "2020-01-01T00:00:00+00:00"}}
        cu._CACHE.update(t=time.time(), res=old)
        calls = []
        cu._fetch = lambda: calls.append(1) or {"limits": [{"percent": 50, "resets_at": "2099-01-01T00:00:00+00:00"}],
                                                "five_hour": {"percent": 0, "resets_at": "2099-01-01T05:00:00+00:00"}}
        self.assertEqual(cu.usage()["five_hour"]["percent"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cu.usage()["five_hour"]["percent"], 0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(cu._reset_passed({"five_hour": {"resets_at": "2020-01-01T00:00:00Z"}}))
        self.assertFalse(cu._reset_passed({"five_hour": {"resets_at": "2099-01-01T00:00:00Z"}}))

    def test_parse_agy(self):
        raw = {
            "status": "SUCCESS",
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "buckets": [
                    {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.425, "reset_time": "2026-12-20T16:53:21Z"},
                    {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.1, "reset_time": "2026-12-16T00:06:52Z"},
                ]},
                {"name": "Claude and GPT models", "buckets": [
                    {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1},
                ]},
            ]}},
        }
        res = cu._parse_agy(raw)
        self.assertEqual(res["plan"], "Antigravity")
        self.assertEqual(res["limits"][0]["kind"], "weekly_all")
        self.assertEqual(res["limits"][0]["percent"], 57.5)
        self.assertEqual(res["limits"][0]["resets_at"], "2026-12-20T16:53:21Z")
        self.assertEqual(res["five_hour"], {"percent": 90.0, "resets_at": "2026-12-16T00:06:52Z"})
        self.assertIn("error", cu._parse_agy({"status": "ERROR", "error": "not signed in"}))


if __name__ == "__main__":
    unittest.main()
