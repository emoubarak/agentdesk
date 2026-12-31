"""Assigning an issue to an agent: the Auto tiers shared with the agent loop, escalation on verifiable signals only, one
chosen harness/model/effort, and what the terminal shows. No tmux, no GitHub, no agent: all replaced."""
import json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="assign-test-")
for _k in ("HOST", "DASH_AGENT", "DASH_BYPASS", "DASH_LOOP_CMD", "DASH_PROGRAMS"):
    os.environ.pop(_k, None)
os.environ.update(DASH_CONFIG=os.devnull, DASH_HOME=TMP, DASH_DATA=os.path.join(TMP, "data.json"),
                  DASH_TERM_STATE=os.path.join(TMP, "term"), DASH_GH_CACHE=os.path.join(TMP, "gh.json"),
                  DASH_SECRETS=os.path.join(TMP, "secrets"), DASH_BACKUPS=os.path.join(TMP, "backups"),
                  DASH_NO_SYNC="1", DASH_LOCAL_TERMINALS="1", DASH_TMUX="assign-test-none")
sys.path.insert(0, ROOT)
import server, term  # noqa: E402

REPO = "demo-user/tool"
CHAIN = ("local:local-model,agy:gemini-4-hydrogen-medium:none,claude:sonnet,"
         "opencode-go/muse-ember-1.1,claude:opus:max")


class Assign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        self.prs, self.opened = [], []
        tree = {"owners": [{"login": "demo-user", "me": True, "repos": [
            {"full": REPO, "issues": [{"n": 7, "title": "Fix it"}, {"n": 8, "title": "Other"}]}]}]}

        def create(repo, d, kind, env, cmd=None, host=""):
            self.opened.append((kind, cmd))
            return "t%08x" % len(self.opened)
        for target, name, value in (
                (server.GH, "tree", lambda fresh=False: tree),
                (server.GH, "agent_prs", lambda: {"prs": self.prs}),
                (server, "clone_path", lambda full: TMP),
                (server.term, "create", create),
                (server.term.WATCH, "poke", lambda: None),
                (server.term, "agy_quota_exhausted", lambda: False)):
            p = unittest.mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        levels = os.path.join(term.STATE, "assign-levels.json")
        if os.path.exists(levels):
            os.remove(levels)
        self.chain(CHAIN)

    def chain(self, value):
        with open(server.DATA, "w") as f:
            json.dump({"rev": 1, "ui": {"loop": {"fix_chain": value}}}, f)

    def assign(self, choice, n=7):
        body = json.dumps({"repo": REPO, "n": n, "kind": "claude-ask", "assign": choice}).encode()
        req = urllib.request.Request(self.url + "/api/term/new", body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def flag(self, cmd, name):
        return cmd[cmd.index(name) + 1] if name in cmd else None

    def test_auto_takes_the_first_tier_of_the_loop_chain(self):
        status, d = self.assign("auto")
        self.assertEqual(status, 200)
        kind, cmd = self.opened[-1]
        self.assertEqual((kind, d["kind"]), ("agy", "agy"))
        self.assertEqual(self.flag(cmd, "--model"), "gemini-4-hydrogen-medium")
        self.assertNotIn("--effort", cmd)
        self.assertIn("demo-user/tool#7", self.flag(cmd, "-i"))
        self.assertEqual((d["run"], d["why"]), ("Auto tier 1/4: Antigravity gemini-4-hydrogen-medium", []))

    def test_auto_moves_up_only_on_verifiable_signals(self):
        self.assign("auto")
        # running checks, an approval or the agent's own opinion are not failures
        self.prs = [{"repo": REPO, "fixes": 7, "ci": "pending", "review": "APPROVED", "verdict": "too hard for me"}]
        self.assertTrue(self.assign("auto")[1]["run"].startswith("Auto tier 1/4"))
        self.prs = [{"repo": REPO, "fixes": 7, "ci": "failure", "review": ""}]
        runs = [self.assign("auto")[1]["run"] for _ in range(4)]
        self.assertEqual(runs, ["Auto tier 2/4: Claude sonnet", "Auto tier 3/4: OpenCode opencode-go/muse-ember-1.1",
                                "Auto tier 4/4: Claude opus, max", "Auto tier 4/4: Claude opus, max"])
        self.assertEqual(self.flag(self.opened[-1][1], "--effort"), "max")
        self.assertTrue(self.assign("auto", n=8)[1]["run"].startswith("Auto tier 1/4"), "another issue")
        self.prs = []
        self.assertTrue(self.assign("auto")[1]["run"].startswith("Auto tier 1/4"), "no signal left")
        self.prs = [{"repo": REPO, "fixes": 7, "ci": "success", "review": "CHANGES_REQUESTED"}]
        self.assertEqual(self.assign("auto")[1]["why"], ["changes requested"])

    def test_blocked_in_the_loop_and_the_loop_own_chain(self):
        self.chain("")
        state = {"loop": {"fix_chain": "claude:sonnet,claude:opus",
                          "blocked": [{"key": "Demo-User/tool#7", "status": "failed"}]}}
        with unittest.mock.patch.object(server, "LOOP_CMD", ["loop"]), \
                unittest.mock.patch.object(server, "loop_state", lambda fresh=False: state):
            d = self.assign("auto")[1]
        self.assertEqual((d["run"], d["why"]), ("Auto tier 2/2: Claude opus", ["blocked in the agent loop"]))

    def test_no_tier_list_keeps_the_default_agent(self):
        self.chain("")
        d = self.assign("auto")[1]
        self.assertEqual((d["kind"], d["run"]), ("claude-ask", "Auto: Claude"))
        self.assertNotIn("--model", self.opened[-1][1])

    def test_picked_harness_model_and_effort(self):
        d = self.assign("claude:opus:high")[1]
        cmd = self.opened[-1][1]
        self.assertEqual((self.flag(cmd, "--model"), self.flag(cmd, "--effort"), d["run"]),
                         ("opus", "high", "Claude opus, high"))
        d = self.assign("openrouter/muse-ember-1.1-vertex#high")[1]
        kind, cmd = self.opened[-1]
        self.assertEqual((kind, self.flag(cmd, "-m")), ("opencode", "openrouter/muse-ember-1.1-vertex#high"))
        self.assertIn("demo-user/tool#7", self.flag(cmd, "--prompt"))
        self.assertEqual(self.assign("sh -c id")[0], 400)
        self.assertEqual(len(self.opened), 2)

    def test_terminal_shows_what_runs_on_the_issue(self):
        tid = self.assign("claude:sonnet:low")[1]["id"]
        row = {"id": tid, "repo": REPO, "kind": "claude-ask", "pid": "", "host": "", "created": 0}
        with unittest.mock.patch.object(term, "_list", lambda: [dict(row)]), \
                unittest.mock.patch.object(term, "chat_agent", lambda *a: ""):
            s = term.sessions()[0]
        self.assertEqual((s["issue"], s["run"]), (REPO + "#7", "Claude sonnet, low"))
        term._forget(tid)
        self.assertEqual(term.read_run(tid), {})


if __name__ == "__main__":
    unittest.main()
