"""Assign to agent: "Auto" follows the loop's coding chain and moves down it on verifiable failures only; a harness,
model and effort can be picked by hand. GitHub and tmux are replaced: no terminal is opened."""
import json, os, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="dashboard-assign-")
os.environ["DASH_CONFIG"] = os.devnull
for _k in ("DASH_HOME", "DASH_DATA", "DASH_GH_CACHE", "DASH_SECRETS", "DASH_TERM_STATE"):
    os.environ.setdefault(_k, os.path.join(TMP, _k.lower()))
os.environ.setdefault("DASH_NO_SYNC", "1")
sys.path.insert(0, ROOT)
import server  # noqa: E402

CHAIN = "local:local-model,agy:gemini-x:medium,claude:sonnet,opencode-go/muse#high,claude:opus:max"


def pr(n, author="me", ci="SUCCESS", body="Fixes #3"):
    return {"number": n, "title": "t", "url": f"https://github.com/a/b/pull/{n}", "isDraft": False, "createdAt": "1",
            "updatedAt": "1", "repository": {"nameWithOwner": "a/b"}, "author": {"login": author}, "reviewDecision": None,
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": ci}}}]}, "body": body}


class Assign(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(dir=TMP)
        self.data = os.path.join(d, "data.json")
        self.save_chain(CHAIN)
        self.open, self.closed, self.started, self.names = [], [], [], []
        tree = {"owners": [{"login": "me", "me": True, "repos": [{"full": "a/b", "issues": [{"n": 3, "title": "t"}]}]}]}

        def gql(query, variables=None):
            q = variables["q"]
            return {"search": {"nodes": [] if "label:" in q else self.open if "is:open" in q else self.closed}}

        def create(repo, folder, kind, env, cmd=None, host=""):
            self.started.append((kind, cmd))
            return "t00000001"

        for p in (mock.patch.object(server, "DATA", self.data), mock.patch.object(server, "HOST", "127.0.0.1"),
                  mock.patch.object(server, "LOOP_CMD", []), mock.patch.object(server, "clone_path", lambda full: d),
                  mock.patch.object(server.GH, "tree", lambda *a, **k: tree), mock.patch.object(server.GH, "aprs", None),
                  mock.patch.object(server.github, "gql", gql), mock.patch.object(server.term, "STATE", os.path.join(d, "term")),
                  mock.patch.object(server.term, "create", create), mock.patch.object(server.term.WATCH, "poke", lambda: None),
                  mock.patch.object(server.term, "rename", lambda tid, name: self.names.append(name) or name),
                  mock.patch.dict(os.environ, {"DASH_LOCAL_TERMINALS": "1", "DASH_AGENT": "claude-ask"})):
            p.start()
            self.addCleanup(p.stop)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def save_chain(self, chain):
        with open(self.data, "w") as f:
            json.dump({"ui": {"loop": {"fix_chain": chain}}}, f)

    def assign(self, choice):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}/api/term/new",
                                     json.dumps({"repo": "a/b", "n": 3, "kind": "claude-ask", "assign": choice}).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def last(self):
        """(kind, model, effort) of the last terminal opened."""
        kind, cmd = self.started[-1]
        after = lambda *flags: next((cmd[cmd.index(f) + 1] for f in flags if f in cmd), "")
        return kind, after("--model", "-m"), after("--effort")

    def test_auto_takes_the_first_startable_tier_of_the_coding_chain(self):
        code, d = self.assign("auto")
        self.assertEqual(code, 200, d)
        self.assertEqual(self.last(), ("agy", "gemini-x", "medium"))
        self.assertIn("a/b#3", self.started[-1][1][-1])
        self.assertEqual(self.names[-1], "#3 agy gemini-x medium")
        self.assertEqual((d["kind"], d["name"]), ("agy", "#3 agy gemini-x medium"))
        self.assign("auto")
        self.assertEqual(self.last()[1], "gemini-x", "asking again is not a failure")

    def test_escalates_once_per_verifiable_failure(self):
        self.open = [pr(8, author="stranger", ci="FAILURE"), pr(7, ci="FAILURE", body="Fixes #4")]
        self.assign("auto")
        self.assertEqual(self.last()[1], "gemini-x", "neither someone else's pull request nor another issue's counts")
        self.open = [pr(9, ci="FAILURE")]
        code, d = self.assign("auto")
        self.assertEqual(self.last(), ("claude-ask", "sonnet", ""), d)
        self.assertIn("tier 2 of 4: CI failed", d["message"])
        self.assertEqual(self.started[-1][1][:3], ["env", "-u", "CLAUDE_ROUTE"], "the tier's model is not routed away")
        self.assign("auto")
        self.assertEqual(self.last()[1], "sonnet", "the same failure counts once")
        self.open, self.closed = [], [pr(9)]
        self.assign("auto")
        self.assertEqual(self.last(), ("opencode", "opencode-go/muse#high", ""))
        self.closed = []
        self.assign("auto")
        self.assertEqual(self.last()[1], "gemini-x", "no failure left: first tier again")

    def test_a_rejected_review_moves_one_tier_down(self):
        self.open = [{**pr(9), "reviewDecision": "CHANGES_REQUESTED"}]
        code, d = self.assign("auto")
        self.assertEqual(self.last(), ("claude-ask", "sonnet", ""), d)
        self.assertIn("tier 2 of 4: review rejected", d["message"])
        self.open = [pr(10)]
        loop = {"loop": {"pr_reviews": {"https://github.com/a/b/pull/10": {"verdict": "changes_requested"}}}}
        with mock.patch.object(server, "LOOP_CMD", ["loop"]), mock.patch.object(server, "loop_state", lambda fresh=False: loop):
            code, d = self.assign("auto")
        self.assertEqual(self.last(), ("opencode", "opencode-go/muse#high", ""), d)
        self.assertIn("tier 3 of 4: review rejected", d["message"])

    def test_a_cached_pull_request_the_live_queries_no_longer_list_does_not_count(self):
        gone = [{"url": f"https://github.com/{repo}/pull/12", "repo": repo, "fixes": 3, "ci": "failure", "updated": "1"}
                for repo in ("a/b", "a/other")]  # merged since the list of the loop's pull requests was read
        with mock.patch.object(server.GH, "aprs", (time.time(), gone)):
            self.assertEqual(server.GH.issue_prs("a/b", "me"), [])
            self.assign("auto")
        self.assertEqual(self.last()[1], "gemini-x")

    def test_loop_chain_and_blocked_ticket(self):
        self.save_chain("")
        loop = {"loop": {"fix_chain": "agy:low-model,claude:opus:max", "blocked": []}}
        with mock.patch.object(server, "LOOP_CMD", ["loop"]), mock.patch.object(server, "loop_state", lambda fresh=False: loop):
            self.assign("auto")
            self.assertEqual(self.last()[1], "low-model")
            loop["loop"]["blocked"] = [{"key": "a/b#3", "status": "blocked", "reason": "3 attempts"}]
            self.assign("auto")
            self.assertEqual(self.last(), ("claude-ask", "opus", "max"))

    def test_without_a_chain_auto_is_the_default_agent(self):
        self.save_chain("")
        code, d = self.assign("auto")
        self.assertEqual(code, 200, d)
        self.assertEqual(self.last(), ("claude-ask", "", ""))
        self.assertEqual(self.started[-1][1][:2], ["env", "CLAUDE_ROUTE=auto"])

    def test_picked_by_hand(self):
        for choice, want in (("opencode-go/muse#low", ("opencode", "opencode-go/muse#low", "")), ("opencode", ("opencode", "", "")),
                             ("claude::high", ("claude-ask", "", "high")), ("agy:m1:none", ("agy", "m1", ""))):
            code, d = self.assign(choice)
            self.assertEqual(code, 200, (choice, d))
            self.assertEqual(self.last(), want, choice)
        n = len(self.started)
        for choice in ("local:local-model", "codex:openai/x", "claude:opus; rm -rf /", ""):
            self.assertEqual(self.assign(choice)[0], 400, choice)
        self.assertEqual(len(self.started), n)


if __name__ == "__main__":
    unittest.main()
