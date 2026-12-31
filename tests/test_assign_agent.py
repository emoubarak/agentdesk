"""Issue #19: split "Assign to agent" (Auto policy + harness/model/effort picker), shared with the loop.

Auto tiers come from the loop coding chain (ui.loop.fix_chain), then DASH_AGENT_CHAIN, then defaults.
Escalation only on verifiable signals; a first Auto assignment always starts at the first tier.
"""
import json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="agentdesk-assign-test-")
os.environ["DASH_CONFIG"] = os.devnull
os.environ["DASH_LOCAL_TERMINALS"] = "1"
os.environ["DASH_BYPASS"] = "1"
os.environ["DASH_SCOPE"] = "0"
sys.path.insert(0, ROOT)
import server, term  # noqa: E402

DATA = os.path.join(TMP, "data.json")
CLONE = os.path.join(TMP, "clone")
os.makedirs(CLONE, exist_ok=True)
REPO, N = "o/r", 7
ISSUE = {"n": N, "title": "Fix it", "body": "", "url": "u", "created": "2026-01-01", "updated": "2026-01-01",
         "repo": REPO, "author": "me", "comments": 0, "labels": []}
PRS = {"prs": []}  # replaced per test
# patched only while this file runs: `unittest discover` shares `server` with the other test files
PATCHES = [unittest.mock.patch.object(server, "DATA", DATA),
           unittest.mock.patch.object(server, "BACKUPS", os.path.join(TMP, "backups")),
           unittest.mock.patch.object(server.term, "BYPASS", True),
           unittest.mock.patch.dict(server._LOOP_CACHE)]


def setUpModule():
    for p in PATCHES:
        p.start()


def tearDownModule():
    for p in reversed(PATCHES):
        p.stop()


def write_data(ui):
    with open(DATA, "w") as f:
        json.dump({"rev": 1, "ui": ui, "notes": {}}, f)


def record(level=None, attempts=None, label="x"):
    rec = {"label": label}
    if level is not None:
        rec["level"] = level
    if attempts is not None:
        rec["attempts"] = attempts
    write_data({"loop": {"fix_chain": "agy:m1:medium,claude:sonnet"},
                "assignLevels": {f"{REPO}#{N}": rec}})


class ParseTiers(unittest.TestCase):
    def test_reads_each_harness_and_skips_local(self):
        self.assertEqual(term.parse_tiers("local/foo,agy:gem:medium,claude:sonnet:high,opencode-go/muse#low,local:lm"),
                         [("agy", "gem", "medium"), ("claude", "sonnet", "high"),
                          ("opencode", "opencode-go/muse", "low")])

    def test_all_local_is_empty_not_an_error(self):
        self.assertEqual(term.parse_tiers("local/foo,local:bar"), [])


class ResolveAuto(unittest.TestCase):
    def setUp(self):
        self.old_env = os.environ.pop("DASH_AGENT_CHAIN", None)
        p = unittest.mock.patch.object(server.GH, "agent_prs", lambda: PRS)
        p.start()
        self.addCleanup(p.stop)

        def restore_env():
            if self.old_env is None:
                os.environ.pop("DASH_AGENT_CHAIN", None)
            else:
                os.environ["DASH_AGENT_CHAIN"] = self.old_env
        self.addCleanup(restore_env)
        server._LOOP_CACHE["data"] = {"loop": {}}
        write_data({"loop": {"fix_chain": "agy:m1:medium,claude:sonnet"}})

    def test_first_auto_on_failing_issue_starts_at_first_tier(self):
        PRS["prs"] = [{"repo": REPO, "fixes": N, "ci": "failure", "review": ""}]
        got = server.resolve_assign({"assign": "auto"}, REPO, N, "claude-ask")
        self.assertEqual((got["tier"], got["harness"], got["model"], got["effort"]), (0, "agy", "m1", "medium"))
        self.assertIn("tier 1/2", got["label"])

    def test_auto_escalates_one_tier_above_last_used_on_signal(self):
        record(level=0, attempts=1)
        PRS["prs"] = [{"repo": REPO, "fixes": N, "ci": "failure", "review": ""}]
        got = server.resolve_assign({"assign": "auto"}, REPO, N, "claude-ask")
        self.assertEqual((got["tier"], got["harness"]), (1, "claude"))
        self.assertIn("CI red", got["signals"])

    def test_auto_without_signal_restarts_at_first_tier(self):
        record(level=1, attempts=1)
        PRS["prs"] = []
        got = server.resolve_assign({"assign": "auto"}, REPO, N, "claude-ask")
        self.assertEqual(got["tier"], 0)

    def test_failed_attempts_and_blocked_are_signals(self):
        record(level=0, attempts=2)
        PRS["prs"] = []
        server._LOOP_CACHE["data"] = {"loop": {"blocked": [{"key": f"{REPO}#{N}", "status": "blocked"}]}}
        sig = server.failure_signals(REPO, N)
        self.assertTrue(any("failed attempts" in s for s in sig), sig)
        self.assertIn("blocked", sig)
        got = server.resolve_assign({"assign": "auto"}, REPO, N, "claude-ask")
        self.assertEqual(got["tier"], 1)

    def test_review_verdict_is_a_signal(self):
        PRS["prs"] = [{"repo": REPO, "fixes": N, "ci": "success", "review": "CHANGES_REQUESTED"}]
        self.assertTrue(any("review" in s for s in server.failure_signals(REPO, N)))

    def test_local_and_bogus_choices_are_value_errors(self):
        for bad in ({"assign": "local/foo"}, {"assign": {"harness": "local", "model": "foo"}},
                    {"assign": {"harness": "bogus"}}, {"assign": {"harness": "claude", "effort": "ludicrous"}},
                    {"assign": {"harness": "claude", "model": "a b"}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                server.resolve_assign(bad, REPO, N, "claude-ask")

    def test_permission_level_follows_the_requested_kind(self):
        for harness in ("claude", "agy"):
            for kind, unattended in (("claude-ask", False), ("agy", False), ("claude", True), ("agy-auto", True)):
                got = server.resolve_assign({"assign": {"harness": harness}}, REPO, N, kind)
                cmd = server.assign_cmd(got, {"repo": REPO, "n": N, "title": "t"}, CLONE)
                self.assertEqual("--dangerously-skip-permissions" in cmd, unattended, (harness, kind, cmd))

    def test_first_auto_after_a_picked_agent_starts_at_first_tier(self):
        record(attempts=1)
        PRS["prs"] = [{"repo": REPO, "fixes": N, "ci": "failure", "review": ""}]
        self.assertEqual(server.resolve_assign({"assign": "auto"}, REPO, N, "claude-ask")["tier"], 0)

    def test_chain_reported_by_the_loop_is_used_when_none_is_saved(self):
        write_data({"loop": {}})
        server._LOOP_CACHE["data"] = {"loop": {"fix_chain": "claude:haiku:low"}}
        self.assertEqual(server.auto_tiers(), [("claude", "haiku", "low")])

    def test_auto_tiers_precedence(self):
        write_data({"loop": {"fix_chain": "local/foo,claude:opus:max"}})
        self.assertEqual(server.auto_tiers()[0], ("claude", "opus", "max"))
        write_data({"loop": {"fix_chain": "local/foo"}})
        os.environ["DASH_AGENT_CHAIN"] = "agy:envm:low"
        self.assertEqual(server.auto_tiers()[0], ("agy", "envm", "low"))
        os.environ.pop("DASH_AGENT_CHAIN", None)
        write_data({"loop": {}})
        self.assertEqual(server.auto_tiers()[0], ("agy", "", "medium"))


class AssignHTTP(unittest.TestCase):
    created = []

    @classmethod
    def setUpClass(cls):
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"
        cls._p = [
            unittest.mock.patch.object(server.GH, "tree", lambda fresh=False: {"owners": [
                {"login": "me", "me": True, "repos": [{"full": REPO, "issues": [ISSUE]}]}]}),
            unittest.mock.patch.object(server.GH, "agent_prs", lambda: PRS),
            unittest.mock.patch.object(server, "clone_path", lambda full: CLONE),
            unittest.mock.patch.object(server.term, "create",
                                       lambda repo, d, kind, env, cmd=None, host="", **kw: cls.created.append(
                                           {"repo": repo, "kind": kind, "cmd": cmd, **kw}) or "t00000001"),
            unittest.mock.patch.object(server.term.WATCH, "poke", lambda: None),
        ]
        for p in cls._p:
            p.start()

    @classmethod
    def tearDownClass(cls):
        for p in cls._p:
            p.stop()
        cls.srv.shutdown()

    def setUp(self):
        self.created.clear()
        PRS["prs"] = [{"repo": REPO, "fixes": N, "ci": "failure", "review": ""}]
        server._LOOP_CACHE["data"] = {"loop": {}}
        os.environ.pop("DASH_AGENT_CHAIN", None)
        write_data({"loop": {"fix_chain": "agy:m1:medium,claude:sonnet"}})

    def post(self, body):
        r = urllib.request.Request(self.url + "/api/term/new",
                                   data=json.dumps(body).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "X-Dashboard": "1"})
        try:
            with urllib.request.urlopen(r) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def levels(self):
        with open(DATA) as f:
            return json.load(f)["ui"].get("assignLevels", {})[f"{REPO}#{N}"]

    def test_auto_first_tier_then_escalation_and_recording(self):
        st, d = self.post({"repo": REPO, "kind": "claude-ask", "n": N, "assign": "auto"})
        self.assertEqual(st, 200, d)
        self.assertEqual((d["harness"], d["tier"]), ("agy", 1))
        self.assertIn("tier 1/2", d["label"])
        self.assertIn("--effort", self.created[-1]["cmd"])
        self.assertEqual((self.levels()["level"], self.levels()["attempts"]), (0, 1))
        st, d = self.post({"repo": REPO, "kind": "claude-ask", "n": N, "assign": "auto"})
        self.assertEqual(st, 200, d)
        self.assertEqual((d["harness"], d["tier"]), ("claude", 2))
        self.assertIn("--model", self.created[-1]["cmd"])
        self.assertEqual((self.levels()["level"], self.levels()["attempts"]), (1, 2))

    def test_local_tier_is_a_clean_400(self):
        st, d = self.post({"repo": REPO, "kind": "claude-ask", "n": N, "assign": "local/foo"})
        self.assertEqual(st, 400, d)
        self.assertEqual(self.created, [])

    def test_explicit_picker_choice(self):
        st, d = self.post({"repo": REPO, "kind": "claude-ask", "n": N,
                           "assign": {"harness": "opencode", "model": "opencode-go/muse-ember-1.1", "effort": "high"}})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["harness"], "opencode")
        self.assertIn("opencode-go/muse-ember-1.1#high", self.created[-1]["cmd"])
        self.assertIn("opencode", d["label"])
        st, d = self.post({"repo": REPO, "kind": "claude-ask", "n": N,
                           "assign": {"harness": "claude", "model": "opus", "effort": "max"}})
        self.assertEqual(st, 200, d)
        cmd = self.created[-1]["cmd"]
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--effort") + 1], "max")


if __name__ == "__main__":
    unittest.main()
