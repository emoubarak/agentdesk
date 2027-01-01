import datetime, io, json, os, sqlite3, stat, sys, tempfile, time, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import claude_usage as cu
import codex_usage as cx
import grok_usage as gk
import opencode_usage as ou
import plan_usage
import subscriptions as subs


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


class CodexUsage(unittest.TestCase):
    def rl(self, *w):
        w = [{"usedPercent": p, "windowDurationMins": m, "resetsAt": 1800642430} for p, m in w] + [None, None]
        return {"rateLimits": {"limitId": "codex", "primary": w[0], "secondary": w[1]}}

    def test_parse_windows_by_length(self):
        res = cx._parse(self.rl((12, 300), (40.26, 10080)))
        self.assertEqual((res["five_hour"]["percent"], res["limits"][0]["percent"], res["limits"][0]["kind"]), (12, 40.3, "weekly_all"))
        self.assertEqual(res["limits"][0]["resets_at"], "2027-01-22T18:27:10+00:00")
        res = cx._parse(self.rl((5, 43200)))
        self.assertEqual((res["limits"][0]["group"], res["limits"][0]["percent"], res["five_hour"]), ("monthly", 5, None))
        self.assertEqual(res["limits"][0]["days"], 30)
        for bad in (None, {}, self.rl(), self.rl((5, 300))):
            self.assertIn("error", cx._parse(bad))

    def run_fake(self, body):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "codex")
            with open(f, "w") as h:
                h.write("#!%s\nimport json, sys, time\n%s" % (sys.executable, body))
            os.chmod(f, stat.S_IRWXU)
            with mock.patch.dict(os.environ, {"DASH_CODEX_BIN": f}):
                return cx._fetch()

    def test_app_server_exchange(self):
        answer = ("for l in sys.stdin:\n d = json.loads(l)\n"
                  " if d['method'] == 'initialize': print('noise'); print(json.dumps({'method': 'note'})); print(json.dumps({'id': 1, 'result': {}}), flush=True)\n"
                  " if d['method'] == 'account/rateLimits/read': print(json.dumps({'id': 2, %s}), flush=True)\n")
        self.assertEqual(self.run_fake(answer % ("'result': json.loads(%r)" % json.dumps(self.rl((7, 10080)))))["limits"][0]["percent"], 7)
        self.assertIn("not signed in", self.run_fake(answer % "'error': {'message': 'codex account authentication required to read rate limits'}")["error"])
        self.assertIn("stopped", self.run_fake("")["error"])
        with mock.patch.object(cx, "TIMEOUT", 0.3):
            self.assertIn("timed out", self.run_fake("time.sleep(30)")["error"])

    def test_no_cli(self):
        with mock.patch.dict(os.environ, {"DASH_CODEX_BIN": "/nonexistent/codex"}):
            self.assertIn("not found", cx._fetch()["error"])


class GrokUsage(unittest.TestCase):
    def test_parse(self):
        week = {"type": "USAGE_PERIOD_TYPE_WEEKLY", "start": "2026-12-28T00:00:00Z", "end": "2027-01-04T00:00:00Z"}
        res = gk._parse({"config": {"creditUsagePercent": 42.51, "currentPeriod": week}})
        self.assertEqual((res["limits"][0]["kind"], res["limits"][0]["percent"], res["limits"][0]["resets_at"]),
                         ("weekly_all", 42.5, "2027-01-04T00:00:00+00:00"))
        self.assertEqual(gk._parse({"config": {"currentPeriod": week}})["limits"][0]["percent"], 0, "a zero is left out by the API")
        res = gk._parse({"config": {"creditUsagePercent": 3, "billingPeriodStart": "2026-12-01T00:00:00Z", "billingPeriodEnd": "2027-01-01T00:00:00Z"}})
        self.assertEqual((res["limits"][0]["group"], res["limits"][0]["days"]), ("monthly", 31))
        for bad in (None, {}, {"config": {}}):
            self.assertIn("error", gk._parse(bad))

    def test_login(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GROK_HOME": d, "DASH_GROK_BIN": "/nonexistent/grok"}):
            self.assertIn("not signed in", gk._fetch()["error"])
            with open(os.path.join(d, "auth.json"), "w") as f:
                json.dump({"https://accounts.x.ai/sign-in": {"key": "old"},
                           "https://auth.x.ai::abc": {"key": "new", "expires_at": "2020-01-01T00:00:00Z"}}, f)
            self.assertEqual(gk._login()[0], "new")
            self.assertIn("expired", gk._fetch()["error"])

    def test_expired_login_renewed_by_the_cli(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GROK_HOME": d, "DASH_GROK_BIN": os.path.join(d, "grok")}):
            auth, log = os.path.join(d, "auth.json"), os.path.join(d, "log")
            def login(key, year):
                return json.dumps({"https://auth.x.ai::abc": {"key": key, "expires_at": "%d-01-01T00:00:00Z" % year}})
            with open(auth, "w") as f:
                f.write(login("old", 2020))
            with open(os.path.join(d, "grok"), "w") as f:
                f.write("#!/bin/sh\necho \"$@\" >> '%s'\ncat > '%s' <<'E'\n%s\nE\n" % (log, auth, login("new", 2099)))
            os.chmod(os.path.join(d, "grok"), stat.S_IRWXU)
            sent = []
            def reply(req, timeout):
                sent.append(req.get_header("Authorization"))
                return io.BytesIO(json.dumps({"config": {"creditUsagePercent": 32, "billingPeriodEnd": "2099-01-01T00:00:00Z"}}).encode())
            with mock.patch.object(gk.urllib.request, "urlopen", reply):
                self.assertEqual(gk._fetch()["limits"][0]["percent"], 32)
                gk._fetch()
            self.assertEqual(sent, ["Bearer new"] * 2)
            with open(log) as f:
                self.assertEqual(f.read(), "models\n", "renewed once, only when expired")


class PlanUsageReader(unittest.TestCase):
    def test_cache_stale_and_reset(self):
        def res(p, reset):
            return {"limits": [{"percent": p, "resets_at": reset}]}
        answers = [res(1, "2099-01-01T00:00:00Z"), {"error": "offline"}, res(2, "2020-01-01T00:00:00Z"), {"error": "offline"}]
        read = plan_usage.Reader(lambda: answers.pop(0))
        self.assertEqual(read()["limits"][0]["percent"], 1)
        read()
        self.assertEqual(len(answers), 3, "cached")
        self.assertEqual(read(True)["stale"], "offline")
        self.assertEqual(read(True)["limits"][0]["percent"], 2)
        self.assertEqual(read(), {"error": "offline"}, "a window already reset is read again and never kept")


class Subscriptions(unittest.TestCase):
    NOW = datetime.datetime(2027, 1, 1, tzinfo=datetime.timezone.utc)

    def setUp(self):
        p = mock.patch.object(subs, "_now", lambda: self.NOW)
        p.start()
        self.addCleanup(p.stop)

    def test_codex(self):
        d = {"plan_type": "go", "active_until": "2027-01-02T14:03:54Z", "will_renew": True, "entitlement": {"cancels_at": "2027-12-02T14:03:54+00:00"}}
        self.assertEqual(subs.parse_codex(d), {"name": "ChatGPT Go", "date": "2027-12-02T14:03:54+00:00", "ends": True, "estimate": False})
        d["entitlement"]["cancels_at"] = None
        res = subs.parse_codex(d)
        self.assertEqual((res["date"], res["ends"]), ("2027-01-02T14:03:54+00:00", False))
        self.assertTrue(subs.parse_codex(dict(d, will_renew=False))["ends"])
        self.assertEqual(subs.parse_codex(dict(d, active_until="2026-12-02T14:03:54Z"))["date"], "", "a past date is left out")

    def test_claude_next_month_from_the_start(self):
        o = {"organization_type": "claude_max", "rate_limit_tier": "default_claude_max_5x", "subscription_status": "active", "subscription_created_at": "2026-07-17T15:29:44Z"}
        self.assertEqual(subs.parse_claude({"organization": o}), {"name": "Claude Max 5x", "date": "2027-01-17T15:29:44+00:00", "ends": False, "estimate": True})
        self.assertEqual(subs.parse_claude({"organization": dict(o, subscription_status="canceled")})["date"], "")
        day = lambda a, b: subs.next_month_day(plan_usage.when(a), plan_usage.when(b)).date().isoformat()
        self.assertEqual(day("2026-08-31", "2027-02-01"), "2027-02-28")
        self.assertEqual(day("2026-08-10", "2026-12-20"), "2027-01-10")

    def test_grok(self):
        lite = {"status": "SUBSCRIPTION_STATUS_ACTIVE", "plan": "supergrok.lite", "billingPeriodEnd": "2027-01-05T19:10:44Z", "google": {"autoRenewEnabled": True}}
        d = {"subscriptions": [{"x": {}, "status": "SUBSCRIPTION_STATUS_ACTIVE"}, lite], "dominantPlan": {"plan": "supergrok.lite", "surfaceNames": {"SURFACE_DISPLAY": "SuperGrok Lite"}}}
        self.assertEqual(subs.parse_grok(d), {"name": "SuperGrok Lite", "date": "2027-01-05T19:10:44+00:00", "ends": False, "estimate": False})
        lite["google"]["autoRenewEnabled"] = False
        self.assertTrue(subs.parse_grok(d)["ends"])
        self.assertEqual(subs.parse_grok({"subscriptions": [{"x": {}, "status": "SUBSCRIPTION_STATUS_ACTIVE"}]})["date"], "")

    def test_add(self):
        usage = {"limits": [], "monthly": {"percent": 1, "resets_at": "2027-01-21T03:45:43Z"}}
        self.assertEqual(subs.add("opencode", usage)["subscription"]["date"], "2027-01-21T03:45:43+00:00")
        self.assertEqual(subs.add("antigravity", usage), usage)
        self.assertEqual(subs.add("codex", {"error": "x"}), {"error": "x"})
        def broken():
            raise KeyError("tokens")
        with mock.patch.dict(subs.READERS, {"codex": plan_usage.Reader(subs._safe(broken), 9)}):
            self.assertEqual(subs.add("codex", usage), usage, "the bars stay when the date cannot be read")


if __name__ == "__main__":
    unittest.main()
