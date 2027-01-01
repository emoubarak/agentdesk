"""Assign an issue to an agent: the Auto tiers shared with the loop, the picker's choice, escalation on facts only."""
import json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="assign-test-")
os.environ["DASH_CONFIG"] = os.devnull
# never the real data of this machine; another test file of the same run keeps the temporary folders it chose
for _k, _v in dict(DASH_HOME="", DASH_DATA="data.json", DASH_GH_CACHE="gh.json", DASH_SECRETS="secrets",
                   DASH_AGENTS="agents.json", DASH_AGENTS_LINKS="links.json").items():
    if not os.environ.get(_k, "").startswith(tempfile.gettempdir() + os.sep):
        os.environ[_k] = os.path.join(TMP, _v) if _v else TMP
os.environ.setdefault("DASH_NO_SYNC", "1")
sys.path.insert(0, ROOT)
import assign, server, term  # noqa: E402

CHAIN = "local:local-model,agy:gemini-medium,claude:sonnet,opencode-go/muse#high,claude:opus:max"
TREE = {"owners": [{"login": "a", "repos": [{"full": "a/b", "issues": [{"n": n, "title": "t"} for n in (3, 4, 5)]}]}]}


class Assign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.prs, self.opened = [], []
        d = tempfile.mkdtemp(dir=TMP)
        data = os.path.join(d, "data.json")
        with open(data, "w") as f:
            json.dump({"rev": 1, "ui": {"loop": {"fix_chain": CHAIN}}}, f)

        def create(repo, d, kind, env, cmd=None, host="", meta=None):
            self.opened.append({"kind": kind, "cmd": cmd, "meta": meta})
            return "t00000009"
        for p in (mock.patch.object(server, "DATA", data),
                  mock.patch.dict(os.environ, {"DASH_ASSIGN": os.path.join(d, "assign.json"), "DASH_LOCAL_TERMINALS": "1"}),
                  mock.patch.object(server, "HOST", "127.0.0.1"),
                  mock.patch.object(server.GH, "tree", lambda *a, **k: TREE),
                  mock.patch.object(server.GH, "issue_prs", lambda repo, n: self.prs),
                  mock.patch.object(server, "clone_path", lambda full: TMP),
                  mock.patch.object(server, "LOOP_CMD", []),
                  mock.patch.object(server, "default_agent", lambda: "claude-ask", create=True),
                  mock.patch.object(term, "create", create),
                  mock.patch.object(term.WATCH, "poke", lambda: None)):
            p.start()
            self.addCleanup(p.stop)

    def post(self, body):
        req = urllib.request.Request(self.url + "/api/term/new", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def assign(self, n=3, **choice):
        code, d = self.post({"repo": "a/b", "n": n, "kind": "claude-ask", "assign": choice or {"harness": "auto"}})
        self.assertEqual(code, 200, d)
        return d["assign"], self.opened[-1]

    def value(self, cmd, flag):
        return cmd[cmd.index(flag) + 1]

    def test_auto_takes_the_first_tier_of_the_loop_chain_a_terminal_can_open(self):
        got, opened = self.assign()
        self.assertEqual(got, {"harness": "agy", "model": "gemini-medium", "effort": ""})
        self.assertEqual(opened["kind"], "agy")
        self.assertEqual(self.value(opened["cmd"], "--model"), "gemini-medium")
        self.assertIn("a/b#3", " ".join(opened["cmd"]))
        self.assertEqual(opened["meta"], {"issue": 3, "spec": "agy|gemini-medium|"}, "shown on the issue and terminal")

    def test_escalates_only_on_new_concrete_failures(self):
        self.assertEqual(self.assign()[0]["harness"], "agy")
        self.assertEqual(self.assign()[0]["harness"], "agy", "asking again is not a failure")
        pr = {"n": 9, "url": "u", "head": "c1", "asked": "", "ci": "failure"}
        self.prs = [pr]
        self.assertEqual(self.assign()[0], {"harness": "claude", "model": "sonnet", "effort": ""})
        self.assertEqual(self.assign()[0]["model"], "sonnet", "the same red CI counts once")
        self.prs = [{**pr, "head": "c2", "asked": "d1", "ci": "success"}]
        got, opened = self.assign()
        self.assertEqual(got, {"harness": "opencode", "model": "opencode-go/muse", "effort": "high"})
        self.assertEqual(self.value(opened["cmd"], "-m"), "opencode-go/muse#high")
        self.prs = []
        self.assertEqual(self.assign()[0]["harness"], "opencode", "never back down on the same issue")
        self.assertEqual(self.assign(n=4)[0]["harness"], "agy", "another issue starts at the bottom")

    def test_the_same_failure_counts_once_and_a_new_red_push_is_another(self):
        pr = {"n": 9, "url": "u", "head": "c1", "asked": "d1", "ci": "failure"}
        self.prs = [pr]
        self.assertEqual(self.assign()[0]["model"], "sonnet")
        self.assertEqual(self.assign()[0]["model"], "sonnet", "same red CI, same request")
        self.prs = [{**pr, "head": "c2", "ci": "pending"}]
        self.assertEqual(self.assign()[0]["model"], "sonnet", "pushed again, nothing known yet; the old request still stands")
        self.prs = [{**pr, "head": "c2"}]
        self.assertEqual(self.assign()[0]["model"], "opencode-go/muse", "the new push is red too")
        self.prs = [{**pr, "head": "c3", "ci": "success", "asked": "d2"}]
        self.assertEqual(self.assign()[0], {"harness": "claude", "model": "opus", "effort": "max"}, "a second review asks again")

    def test_pull_requests_of_an_issue(self):
        def node(n, mine, labels=(), reviews=(), ci="FAILURE"):
            return {"number": n, "url": f"u{n}", "viewerDidAuthor": mine, "labels": {"nodes": [{"name": x} for x in labels]},
                    "latestOpinionatedReviews": {"nodes": [{"state": s, "submittedAt": d} for s, d in reviews]},
                    "commits": {"nodes": [{"commit": {"oid": f"c{n}", "statusCheckRollup": {"state": ci} if ci else None}}]}}
        nodes = [node(1, True, reviews=[("CHANGES_REQUESTED", "d1"), ("CHANGES_REQUESTED", "d2"), ("APPROVED", "d3")]),
                 node(2, False, [server.github.AGENT_LABEL], ci=None), node(3, False, ["bug"], [("CHANGES_REQUESTED", "d4")])]
        seen = []

        def gql(q, v):
            seen.append(v)
            return {"repository": {"issue": {"closedByPullRequestsReferences": {"nodes": nodes}}}}
        with mock.patch.object(server.github, "gql", gql):
            got = server.github.GitHub().issue_prs("a/b", 3)
        self.assertEqual(seen, [{"o": "a", "r": "b", "n": 3}])
        self.assertEqual(got, [{"n": 1, "url": "u1", "head": "c1", "asked": "d2", "ci": "failure"},
                               {"n": 2, "url": "u2", "head": "c2", "asked": "", "ci": ""}], "someone else's pull request is not an attempt")
        self.assertEqual(sorted(assign.signals("a/b", 3, got, [])), ["ci:u1@c1", "review:u1@d2"])
        with mock.patch.object(server.github, "gql", lambda q, v: {"repository": {"issue": None}}):
            self.assertEqual(server.github.GitHub().issue_prs("a/b", 99), [])

    def test_the_agent_is_told_to_link_its_pull_request(self):
        self.assertIn("write `Fixes #3` in its body", server.claude_prompt({"repo": "a/b", "n": 3, "title": "t"}))

    def test_an_effort_the_program_does_not_know_is_dropped(self):
        self.assertEqual(assign.tiers("agy:gemini:max,agy:gemini:none,claude:opus:minimal,claude:opus:max,a/b#minimal,a/b#huge"),
                         [("agy", "gemini", ""), ("agy", "gemini", ""), ("claude", "opus", ""), ("claude", "opus", "max"),
                          ("opencode", "a/b", "minimal"), ("opencode", "a/b", "")])

    def test_entries_of_the_loop_alone_give_no_tier(self):
        self.assertEqual(assign.tiers("local:m,grok:grok-4.7:medium,codex:gpt-6-luna:high,claude:haiku:high"), [("claude", "haiku", "high")])
        self.assertEqual(assign.auto("a/b#3", "grok:grok-4.7", "agy-auto", {})["harness"], "agy", "the DASH_AGENT agent")

    def test_ticket_blocked_in_the_loop(self):
        loop = {"loop": {"blocked": [{"key": "a/b#5", "status": "failed", "reason": "3 attempts"}]}}
        with mock.patch.object(server, "LOOP_CMD", ["loop"]), mock.patch.object(server, "loop_state", lambda fresh=False: loop):
            self.assertEqual(self.assign(n=5)[0]["model"], "sonnet")

    def test_picked_harness_model_and_effort(self):
        got, opened = self.assign(harness="claude", model="opus", effort="max")
        self.assertEqual(got, {"harness": "claude", "model": "opus", "effort": "max"})
        self.assertEqual(opened["kind"], "claude-ask")
        cmd = opened["cmd"]
        self.assertEqual((self.value(cmd, "--model"), self.value(cmd, "--effort")), ("opus", "max"))
        self.assertNotIn("CLAUDE_ROUTE=auto", cmd, "routing would replace the chosen model")
        self.assertNotIn("--dangerously-skip-permissions", cmd)

    def test_refused_choices(self):
        for choice in ({"harness": "rm"}, {"harness": "claude", "model": "--dangerously-skip-permissions"},
                       {"harness": "agy", "effort": "max"}, {"harness": "opencode", "effort": "high"}):
            code, d = self.post({"repo": "a/b", "n": 3, "kind": "claude-ask", "assign": choice})
            self.assertEqual(code, 400, (choice, d))
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
