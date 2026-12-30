import json, os, sqlite3, sys, tempfile, time, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import claude_usage as cu
import opencode_usage as ou


class ClaudeUsage(unittest.TestCase):
    def setUp(self):
        cu._CACHE.update(t=0, res=None)

    def test_parse_limits(self):
        raw = {
            "five_hour": {"utilization": 19.0, "resets_at": "2026-12-30T09:30:00+00:00"},
            "seven_day": {"utilization": 11.0, "resets_at": "2026-12-30T17:00:00+00:00"},
            "limits": [
                {"kind": "session", "group": "session", "percent": 18.1, "resets_at": "2026-12-30T09:30:00+00:00"},
                {"kind": "weekly_all", "group": "weekly", "percent": 10.8, "resets_at": "2026-12-30T17:00:00+00:00"},
            ],
        }
        res = cu._parse(raw)
        self.assertEqual(res["plan"], "Claude")
        self.assertEqual(res["five_hour"]["percent"], 18.1)
        self.assertEqual(res["limits"][0]["kind"], "weekly_all")
        self.assertEqual(res["limits"][0]["percent"], 10.8)
        self.assertEqual(res["limits"][0]["resets_at"], "2026-12-30T17:00:00+00:00")

    def test_parse_top_level_only(self):
        res = cu._parse({"five_hour": {"utilization": 50}, "seven_day": {"utilization": 25.4, "resets_at": "x"}})
        self.assertEqual(res["limits"][0]["percent"], 25.4)
        self.assertEqual(res["five_hour"], {"percent": 50.0, "resets_at": ""})
        self.assertIn("error", cu._parse({}))

    def test_not_signed_in(self):
        with mock.patch.object(cu, "_creds_file", return_value="/nonexistent/creds.json"):
            self.assertIn("error", cu._fetch())

    def test_expired_token(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"claudeAiOauth": {"accessToken": "t", "expiresAt": 1}}, f)
            p = f.name
        try:
            with mock.patch.object(cu, "_creds_file", return_value=p):
                self.assertIn("expired", cu._fetch()["error"])
        finally:
            os.unlink(p)

    def test_reset_passed_rereads_and_keeps_stale(self):
        old = {"limits": [{"percent": 93, "resets_at": "2020-01-01T00:00:00+00:00"}]}
        cu._CACHE.update(t=time.time(), res=old)
        calls = []
        cu._fetch = lambda: calls.append(1) or {"limits": [{"percent": 0, "resets_at": "2099-01-01T00:00:00+00:00"}]}
        self.assertEqual(cu.usage()["limits"][0]["percent"], 0)
        self.assertEqual(len(calls), 1)
        cu._CACHE.update(t=0, res={"limits": [{"percent": 93, "resets_at": "2099-01-01T00:00:00+00:00"}]})
        cu._fetch = lambda: {"error": "offline"}
        self.assertEqual(cu.usage()["stale"], "offline")


class OpenCodeUsage(unittest.TestCase):
    def setUp(self):
        ou._CACHE.update(t=0, res=None)

    def test_parse(self):
        raw = {"usage": {
            "rolling": {"status": "ok", "percent": 0, "resetsAt": "2026-12-30T10:21:46.244Z"},
            "weekly": {"status": "rate-limited", "percent": 100, "resetsAt": "2027-01-04T00:00:00.000Z"},
            "monthly": {"status": "ok", "percent": 66, "resetsAt": "2027-01-21T03:45:43.000Z"},
        }}
        res = ou._parse(raw)
        self.assertEqual(res["plan"], "OpenCode")
        self.assertEqual(res["limits"][0]["kind"], "weekly_all")
        self.assertEqual(res["limits"][0]["percent"], 100)
        self.assertEqual(res["limits"][0]["resets_at"], "2027-01-04T00:00:00.000Z")
        self.assertEqual(res["five_hour"]["percent"], 0)
        self.assertEqual(res["monthly"]["percent"], 66)
        self.assertIn("error", ou._parse({"usage": {"rolling": {"percent": 1}}}))
        self.assertIn("subscription required", ou._parse({"error": {"message": "OpenCode Go subscription required."}})["error"])

    def test_db_key_and_env(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            dbf = f.name
        try:
            db = sqlite3.connect(dbf)
            db.execute("create table credential (id text, integration_id text, label text, value text, active int)")
            db.execute("insert into credential values ('1','opencode','EMM',?,1)", (json.dumps({"type": "oauth", "access": "shared-tok"}),))
            db.execute("insert into credential values ('2','opencode-go','Go',?,1)", (json.dumps({"type": "api", "key": "go-tok"}),))
            db.execute("insert into credential values ('3','opencode-go','old',?,0)", (json.dumps({"type": "api", "key": "old-tok"}),))
            db.commit()
            db.close()
            with mock.patch.object(ou, "_db_path", return_value=dbf), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("OPENCODE_GO_API_KEY", None)
                os.environ.pop("OPENCODE_API_KEY", None)
                self.assertEqual(ou._db_key(), "go-tok")
                db = sqlite3.connect(dbf)
                db.execute("delete from credential where id='2'")
                db.commit()
                db.close()
                self.assertEqual(ou._db_key(), "shared-tok")
                with mock.patch.dict(os.environ, {"OPENCODE_GO_API_KEY": "env-tok"}):
                    self.assertEqual(ou._key(), "env-tok")
        finally:
            os.unlink(dbf)

    def test_reset_passed(self):
        self.assertTrue(ou._reset_passed({"limits": [{"resets_at": "2020-01-01T00:00:00Z"}]}))
        self.assertTrue(ou._reset_passed({"monthly": {"resets_at": "2020-01-01T00:00:00Z"}}))
        self.assertFalse(ou._reset_passed({"limits": [{"resets_at": "2099-01-01T00:00:00Z"}], "five_hour": {"resets_at": None}, "monthly": {}}))


if __name__ == "__main__":
    unittest.main()
