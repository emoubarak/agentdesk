"""Server and calendar: iCal parsing, HTTP answers (cache, gzip, conflicts), files, agent command."""
import contextlib, gzip, json, os, shlex, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="dashboard-test-")
_TMP_ROOT = os.path.realpath(tempfile.gettempdir())
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in dict(DASH_DATA=os.path.join(TMP, "data.json"), DASH_FILES=os.path.join(TMP, "files"),
                  DASH_BACKUPS=os.path.join(TMP, "backups"),
                  DASH_GH_CACHE=os.path.join(TMP, "gh.json"), DASH_NO_SYNC="1", DASH_CONFIG=os.devnull, DASH_HOME=TMP, DASH_SECRETS=os.path.join(TMP, "secrets"), DASH_BYPASS="1", DASH_SCRUB_PREFIXES="RUNNER_,_RUNNER_,TERMINAL_", DASH_SCRUB_DIR=os.path.expanduser("~/.runner"), DASH_LOCAL_TERMINALS="1", DASH_SCOPE="0",
                  DASH_REMOTE_ID="laptop", DASH_REMOTE_LABEL="Laptop", DASH_REMOTE_HOST="laptop", DASH_REMOTE_VIEW="/mnt/dash-home", DASH_REMOTE_MOUNT="/mnt/dash-remote",
                  DASH_AGENTS=os.path.join(TMP, "agents.json"), DASH_AGENTS_LINKS=os.path.join(TMP, "agent-links.json")).items():
    if _k.startswith("DASH_") and _k in ("DASH_DATA", "DASH_FILES", "DASH_BACKUPS", "DASH_HOME", "DASH_GH_CACHE", "DASH_SECRETS", "DASH_AGENTS", "DASH_AGENTS_LINKS"):
        if not os.path.realpath(os.environ.get(_k, "")).startswith(_TMP_ROOT + os.sep):
            os.environ[_k] = _v
    else:
        os.environ.setdefault(_k, _v)
sys.path.insert(0, ROOT)
import caldav, github, server  # noqa: E402

if not os.path.realpath(server.DATA).startswith(_TMP_ROOT + os.sep):
    server.DATA = os.environ["DASH_DATA"]
if not os.path.realpath(server.BACKUPS).startswith(_TMP_ROOT + os.sep):
    server.BACKUPS = os.environ["DASH_BACKUPS"]
server.TRASH = os.path.join(TMP, "corbeille")




class ICal(unittest.TestCase):
    def test_failed_automations(self):
        import routines_cal
        e = {"tasks": [{"id": "a", "active": True, "last": {"status": "failed", "started": 1}}, {"id": "b", "active": True, "last": {"status": "ok"}},
                       {"id": "c", "active": True, "paused": True, "last": {"status": "failed"}}],
             "others": {"timers": [{"unit": "x.timer", "result": "exit-code"}, {"unit": "y.timer", "result": "ok"}, {"unit": "z.timer", "result": "exit-code", "system": True}]}}
        self.assertEqual([f["id"] for f in routines_cal.failures(e)], ["a", "x"])

    def test_kind_and_done(self):
        m = caldav.cat_meta(["demo-lab/content", "kind:deadline", "done:2026-12-08", "kind:other"])
        self.assertEqual(m, {"kind": "deadline", "done": ["2026-12-08"]})
        p = caldav.Sync._props({"title": "x", "repo": "a/b", "kind": "check", "_cats": ["kind:move", "done:2026-12-08"]}, dates=False)
        self.assertIn("CATEGORIES:done:2026-12-08,a/b,kind:check", p)
        p = caldav.Sync._props({"title": "x", "repo": "a/b", "_cats": ["kind:move"]}, dates=False)
        self.assertIn("CATEGORIES:kind:move,a/b", p)
        with self.assertRaises(ValueError):
            caldav.Sync._props({"title": "x", "repo": "", "kind": "zz"}, dates=False)

    def test_vevent_alarm_and_timezone(self):
        ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:Meeting\\, review\r\nDTSTART;TZID=Europe/Paris:20261017T090000\r\n"
               "CATEGORIES:perso,demo-other/widget\r\nBEGIN:VALARM\r\nSUMMARY:rappel\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        ev = caldav.vevents(ics)[0]
        self.assertEqual(caldav.unesc(ev["SUMMARY"][1]), "Meeting, review")
        self.assertEqual(caldav.local_date(*ev["DTSTART"]), "2026-10-17")
        self.assertEqual(caldav.cats(ev["CATEGORIES"][1]), ["perso", "demo-other/widget"])
        self.assertEqual(caldav.utc_key(*ev["DTSTART"]), "20261017T070000Z")

    def test_utf8_folding(self):
        line = "DESCRIPTION:" + "é" * 80
        folded = caldav.fold(line)
        self.assertTrue(all(len(x.encode()) <= 75 for x in folded.split("\r\n")))
        self.assertEqual(caldav.unfold(folded), [line])

    def test_duration(self):
        self.assertEqual(caldav.duration("PT1H30M").total_seconds(), 5400)
        self.assertIsNone(caldav.duration("n'importe quoi"))


class Renames(unittest.TestCase):
    """An event linked to an old repository name follows the rename table."""
    TABLE = ('# old new\n  "acme-sas/drafts demo-lab/content"\n'
             'demo-lab/sample-dev demo-lab/sample-research  # moved\n  "o/a o/b"\n  "o/b o/c"\nx y z\n')

    def setUp(self):
        self.f = os.path.join(TMP, "renamed-repos")
        open(self.f, "w").write(self.TABLE)
        self.before = caldav.RENAMES_FILE, dict(caldav._REN)
        caldav.RENAMES_FILE, caldav._REN["mtime"] = self.f, None

    def tearDown(self):
        caldav.RENAMES_FILE = self.before[0]
        caldav._REN.update(self.before[1])

    def test_old_name_resolved_keeping_owner_case(self):
        self.assertEqual(caldav.resolve_repo("acme-sas/drafts"), "demo-lab/content")
        self.assertEqual(caldav.resolve_repo("ACME-SAS/drafts"), "demo-lab/content")
        self.assertEqual(caldav.resolve_repo("demo-lab/sample-dev"), "demo-lab/sample-research")
        self.assertEqual(caldav.resolve_repo("o/a"), "o/c")
        self.assertEqual(caldav.resolve_repo("demo-lab/books"), "demo-lab/books")
        self.assertEqual(caldav.resolve_repo(""), "")
        self.assertNotIn("x/y", caldav.repo_renames())

    def test_missing_or_reshaped_table_breaks_nothing(self):
        open(self.f, "w").write("#!/bin/sh\necho something else\n")
        os.utime(self.f, (time.time() + 5, time.time() + 5))
        self.assertEqual(caldav.resolve_repo("acme-sas/drafts"), "acme-sas/drafts")
        os.remove(self.f)
        self.assertEqual(caldav.resolve_repo("acme-sas/drafts"), "acme-sas/drafts")

    def test_a_write_with_the_old_name_stores_the_new_one(self):
        p = caldav.Sync._props({"title": "T", "repo": "ACME-SAS/drafts", "allDay": True, "start": "2026-11-25", "end": "2026-11-26"})
        self.assertIn("CATEGORIES:demo-lab/content", p)

    def test_monthly_repeat_and_refused_rule(self):
        p = caldav.Sync._props({"title": "T", "allDay": True, "start": "2026-11-28", "rrule": "freq=monthly"})
        self.assertIn("RRULE:FREQ=MONTHLY", p)
        with self.assertRaises(ValueError):
            caldav.Sync._props({"title": "T", "allDay": True, "start": "2026-11-28", "rrule": "FREQ=MONTHLY\r\nATTENDEE:x"})


class GitHubParse(unittest.TestCase):
    def test_pr_and_ci(self):
        p = github._pr({"number": 3, "title": "t", "url": "u", "isDraft": False, "createdAt": "c", "updatedAt": "u", "author": None,
                        "repository": {"nameWithOwner": "a/b"}, "reviewDecision": None, "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}})
        self.assertEqual((p["ci"], p["author"], p["repo"]), ("failure", "", "a/b"))

    def test_labels_added_and_removed_one_by_one(self):
        g, calls = github.GitHub.__new__(github.GitHub), []
        g.recent, g.gen, g.written, g.closed_all, g.at = {}, 0, False, None, 0
        g.wlock = threading.Lock()

        def fake(method, path, body=None):
            calls.append((method, path, body))
            if method == "GET" and path.endswith("/labels"):
                return [{"name": "status:in-progress"}, {"name": "old"}, {"name": "prio:high"}]
            if method in ("POST", "DELETE") and "/labels" in path:
                return [{"name": "status:in-progress", "color": ""}, {"name": "new", "color": ""}]
            return {"state": "open", "number": 1, "title": "t", "html_url": "u", "created_at": "c", "updated_at": "u", "labels": []}
        old, github.call = github.call, fake
        try:
            g.set_labels("a/b", 1, ["new", "status:to-review"])
        finally:
            github.call = old
        writes = [(m, p.rsplit("/labels", 1)[-1], b) for m, p, b in calls if m in ("POST", "DELETE", "PUT")]
        self.assertEqual(writes, [("DELETE", "/old", None), ("POST", "", {"labels": ["new"]})])
        self.assertTrue(g.written, "after a write the copy is no longer served before a new read")


class CopyAfterWrite(unittest.TestCase):
    """After a write the page gets the cached copy without waiting for GitHub."""

    def test_serves_the_copy_and_rereads_in_background(self):
        g = github.GitHub.__new__(github.GitHub)
        github.GitHub.__init__(g)
        g.cached = {"owners": [{"login": "a", "repos": [{"full": "a/b", "issues": [{"n": 1, "title": "old"}], "open": 1}]}], "at": "x"}
        g.recent = {"a/b#1": (time.time(), None), "a/b#2": (time.time(), {"n": 2, "title": "fresh"})}
        g.written, g.at, g.err = True, 0, None
        started = []
        g._background = lambda: started.append(1)
        g._read = lambda: self.fail("full GitHub read while waiting")
        d = g.tree()
        self.assertEqual([i["n"] for i in d["owners"][0]["repos"][0]["issues"]], [2])
        self.assertEqual(started, [1])

    def test_fresh_waits_for_the_read(self):
        g = github.GitHub.__new__(github.GitHub)
        github.GitHub.__init__(g)
        g.cached, g.written = {"owners": [], "at": "x"}, True
        g._read = lambda: "lu"
        self.assertEqual(g.tree(fresh=True), "lu")


class NewRepository(unittest.TestCase):
    """Create a repository in an account or organisation: right REST call, clear refusal when the token cannot."""

    def g(self, owners):
        g = github.GitHub.__new__(github.GitHub)
        github.GitHub.__init__(g)
        g.owners, g.owners_at = owners, 1e12
        return g

    def capture(self, ret):
        calls = []

        def fake(method, path, body=None):
            calls.append((method, path, body))
            return ret
        return calls, fake

    def test_in_own_account(self):
        g = self.g([{"login": "demo-user", "me": True, "canCreate": True, "repos": []}])
        calls, fake = self.capture({"full_name": "demo-user/fresh", "name": "fresh", "html_url": "u", "private": True})
        old, github.call = github.call, fake
        try:
            r = g.create_repo("demo-user", "fresh", "Desc", True, True)
        finally:
            github.call = old
        self.assertEqual(calls, [("POST", "/user/repos", {"name": "fresh", "description": "Desc", "private": True,
                                                          "has_issues": True, "auto_init": True})])
        self.assertEqual(r["full"], "demo-user/fresh")
        self.assertTrue(g.written, "after the creation the project list is reread (the new one must be in it)")

    def test_in_a_public_org_without_readme(self):
        g = self.g([{"login": "demo-user", "me": True, "canCreate": True, "repos": []},
                    {"login": "Acme-Agency", "me": False, "canCreate": True, "repos": []}])
        calls, fake = self.capture({"full_name": "Acme-Agency/fresh", "name": "fresh", "html_url": "u", "private": False})
        old, github.call = github.call, fake
        try:
            g.create_repo("acme-agency", "fresh", "", False, False)
        finally:
            github.call = old
        self.assertEqual((calls[0][1], calls[0][2]["private"], calls[0][2]["auto_init"]), ("/orgs/Acme-Agency/repos", False, False))

    def test_org_without_permission(self):
        g = self.g([{"login": "ACME-SAS", "me": False, "canCreate": False, "repos": []}])
        calls, fake = self.capture({})
        old, github.call = github.call, fake
        try:
            with self.assertRaises(github.GitHubError) as e:
                g.create_repo("ACME-SAS", "fresh")
        finally:
            github.call = old
        self.assertEqual((e.exception.code, calls), (403, []))

    def test_unknown_account(self):
        g = self.g([{"login": "demo-user", "me": True, "canCreate": True, "repos": []}])
        with self.assertRaises(github.GitHubError) as e:
            g.create_repo("not-mine", "fresh")
        self.assertEqual(e.exception.code, 400)


class Failure(unittest.TestCase):
    def test_no_burst_when_github_fails(self):
        g = github.GitHub.__new__(github.GitHub)
        github.GitHub.__init__(g)
        g.cached, g.owners, g.owners_at, g.at = {"owners": [], "at": "2026-10-17T10:00:00+0200"}, [{"login": "x", "me": True, "repos": []}], 1e12, 0
        n = [0]

        def boom(*a, **k):
            n[0] += 1
            raise github.GitHubError(401, "GitHub 401 : Bad credentials")
        old, github.gql = github.gql, boom
        try:
            res = [g.tree() for _ in range(5)]
            for _ in range(50):
                if not g.bg:
                    break
                time.sleep(0.02)
            res += [g.tree() for _ in range(5)]
        finally:
            github.gql = old
        self.assertEqual(n[0], 1, "a single GitHub call, then one minute of waiting")
        self.assertFalse(any(r.get("refreshing") for r in res[5:]))
        self.assertEqual(res[-1]["error"]["code"], 401)


class HTTP(unittest.TestCase):
    def test_funnel_refused_everywhere(self):
        for path in ("/", "/api/data", "/api/gh", "/api/term", "/api/term/ws?id=t00000001"):
            for m in ("GET", "HEAD"):
                self.assertEqual(self.req(path, m, headers={"Tailscale-Funnel-Request": "?1"})[0], 403, path)
        for m in ("POST", "PUT", "DELETE"):
            self.assertEqual(self.req("/api/data", m, b"{}", {"Tailscale-Funnel-Request": "?1", "Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.req("/")[0], 200)

    @classmethod
    def setUpClass(cls):
        assert os.path.realpath(server.DATA).startswith(_TMP_ROOT + os.sep), f"Refusing to overwrite non-temp DATA: {server.DATA}"
        with open(server.DATA, "w") as f:
            json.dump({"rev": 1, "ui": {}, "notes": {}}, f)
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def req(self, path, method="GET", body=None, headers=None):
        h = {"X-Dashboard": "1", **(headers or {})}
        r = urllib.request.Request(self.url + path, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(r) as x:
                return x.status, dict(x.headers), x.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_usage_reads_only_the_plans_asked(self):
        names, seen = ("agy", "claude", "codex", "grok", "opencode"), []
        def fake(n):
            return lambda fresh=False: seen.append(n) or {"plan": n}
        with unittest.mock.patch.dict(os.environ, {"DASH_USAGE": "1"}), contextlib.ExitStack() as st:
            st.enter_context(unittest.mock.patch.object(server.subscriptions, "add", lambda k, usage: usage))
            for n in names:
                st.enter_context(unittest.mock.patch.object(getattr(server, n + "_usage"), "usage", fake(n)))
            self.assertEqual(set(json.loads(self.req("/api/claude-usage")[2])), {"antigravity", "claude", "codex", "grok", "opencode"})
            seen.clear()
            self.assertEqual(json.loads(self.req("/api/claude-usage?only=codex,grok,nope")[2]), {"codex": {"plan": "codex"}, "grok": {"plan": "grok"}})
            self.assertEqual(sorted(seen), ["codex", "grok"])
            self.assertEqual(self.req("/api/claude-usage?only=nope")[0], 400)

    def test_page_gzip_etag_head(self):
        st, h, body = self.req("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual((st, h["Content-Encoding"]), (200, "gzip"))
        self.assertIn(b"<title>agentdesk</title>", gzip.decompress(body))
        st, _, _ = self.req("/", headers={"If-None-Match": h["ETag"]})
        self.assertEqual(st, 304)
        st, h2, body = self.req("/", method="HEAD")
        self.assertEqual((st, body), (200, b""))

    def test_revision_conflict(self):
        st, _, b = self.req("/api/data", "PUT", json.dumps({"rev": 1, "ui": {"theme": "dark"}}).encode(), {"Content-Type": "application/json"})
        self.assertEqual((st, json.loads(b)["rev"]), (200, 2))
        st, _, b = self.req("/api/data", "PUT", json.dumps({"rev": 1, "ui": {}}).encode(), {"Content-Type": "application/json"})
        self.assertEqual((st, json.loads(b)["rev"]), (409, 2))

    def test_unknown_host_refused(self):
        self.assertEqual(self.req("/api/data", headers={"Host": "piege.example.com"})[0], 421)
        ts = {"Self": {"DNSName": "pc.tail1234.example.net."}}
        with unittest.mock.patch.object(server, "tailnet", lambda: ts):
            for h in ("pc:8420", "203.0.113.20:8420", "pc.tail1234.example.net", "localhost:8420"):
                self.assertEqual(self.req("/api/data", headers={"Host": h})[0], 200, h)

    def test_write_without_header_refused(self):
        r = urllib.request.Request(self.url + "/api/data", data=b"{}", method="PUT", headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r)
        self.assertEqual(e.exception.code, 403)

    def test_agent_chain_model_lists(self):
        self.assertEqual(server._parse_agy_models("Fetching available models...\ngemini-4-hydrogen-medium\tGemini Hydrogen (Medium)\ngemini-4-carbon-low\tGemini Carbon (Low)\n"),
                         ["gemini-4-hydrogen-medium", "gemini-4-carbon-low"])
        self.assertEqual(server._parse_opencode_models("opencode-go/muse-ember-1.1\nopenrouter/meta/muse-ember-1.1\nlocal/local-model\njunk\n"),
                         {"opencode-go": ["muse-ember-1.1"], "openrouter": ["meta/muse-ember-1.1"]})
        # No CLI answering: the editor still gets usable defaults.
        with unittest.mock.patch.dict(server._CHAIN_CACHE, {"at": 0.0, "agy": None, "opencode": None}), \
                unittest.mock.patch.object(server.subprocess, "run", side_effect=OSError("no cli")):
            st, _, b = self.req("/api/agent-chain")
            d = json.loads(b)
            self.assertEqual(st, 200)
            self.assertIn("gemini-4-hydrogen-medium", d["agyModels"])
            self.assertIn("muse-ember-1.1", d["opencodeModels"]["opencode-go"])
            self.assertIn("muse-ember-1.1-vertex", d["opencodeModels"]["openrouter"])

    def test_agent_chain_roundtrip(self):
        # A throwaway settings file behind a symlink, like the real instance: the link and the other lines survive.
        target = os.path.join(TMP, "instance-env")
        with open(target, "w") as f:
            f.write("# keep me\nDASH_AGENT=agy-auto\nDASH_AGENT_CHAIN=agy:old-model\n")
        link = os.path.join(TMP, "agentdesk-env")
        os.symlink(target, link)
        post = lambda chain: self.req("/api/agent-chain", "POST", json.dumps({"chain": chain}).encode(), {"Content-Type": "application/json"})
        with unittest.mock.patch.object(server.config, "FILE", link):
            st, _, b = self.req("/api/agent-chain")
            d = json.loads(b)
            self.assertEqual((st, d["chain"], d["writable"]), (200, "agy:old-model", True))
            self.assertIn("agyModels", d)
            self.assertIn("opencodeModels", d)
            st, _, b = post("agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1")
            self.assertEqual(st, 200, b)
            self.assertTrue(os.path.islink(link))
            body = open(target).read()
            self.assertIn("# keep me\nDASH_AGENT=agy-auto\n", body)
            self.assertIn("DASH_AGENT_CHAIN=agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1\n", body)
            self.assertEqual(os.environ.get("DASH_AGENT_CHAIN"), "agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1")
            st, _, b = self.req("/api/agent-chain")
            self.assertEqual(json.loads(b)["chain"], "agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1")
            self.assertEqual(post("pas un agent !")[0], 400)
            chain2 = "agy:gemini-4-hydrogen-low:high,opencode-go/muse-ember-1.1#high,openrouter/muse-ember-1.1-vertex"
            self.assertEqual(post(chain2)[0], 200)
            self.assertEqual(os.environ.get("DASH_AGENT_CHAIN"), chain2)
            self.assertEqual(post("")[0], 200)
            self.assertNotIn("DASH_AGENT_CHAIN", os.environ)

    def test_new_repository(self):
        bad = lambda d: self.req("/api/gh/new-repo", "POST", json.dumps(d).encode(), {"Content-Type": "application/json"})[0]
        self.assertEqual(bad({"owner": "demo-user", "name": "my project"}), 400)
        self.assertEqual(bad({"owner": "../x", "name": "ok"}), 400)
        self.assertEqual(bad({"name": "ok"}), 400)
        seen = {}

        def fake(owner, name, desc="", private=True, readme=True):
            seen.update(owner=owner, name=name, desc=desc, private=private, readme=readme)
            return {"full": f"{owner}/{name}", "name": name, "url": "u", "private": private}
        gh = server.GH
        old, gh.create_repo = gh.create_repo, fake
        try:
            st, _, body = self.req("/api/gh/new-repo", "POST", json.dumps(
                {"owner": "Acme-Agency", "name": "site-2027", "desc": "Client", "private": False, "readme": False}).encode(),
                {"Content-Type": "application/json"})
        finally:
            gh.create_repo = old
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["full"], "Acme-Agency/site-2027")
        self.assertEqual(seen, {"owner": "Acme-Agency", "name": "site-2027", "desc": "Client", "private": False, "readme": False})

    def test_html_files_downloaded_trash_rename(self):
        self.assertEqual(self.req("/api/files/a__b/piege.html", "POST", b"<script>x</script>")[0], 200)
        st, h, _ = self.req("/api/files/a__b/piege.html")
        self.assertIn("attachment", h["Content-Disposition"])
        self.assertEqual(h["Content-Security-Policy"], "sandbox")
        st, h, _ = self.req("/api/files/a__b/piege.html?preview=1")
        self.assertEqual(h["Content-Type"], "text/html; charset=utf-8")
        self.assertNotIn("Content-Disposition", h)
        self.assertEqual(h["Content-Security-Policy"], "sandbox allow-scripts")
        op = lambda d: self.req("/api/files-op", "POST", json.dumps(d).encode(), {"Content-Type": "application/json"})
        self.assertEqual(op({"pid": "a__b", "op": "rename", "name": "piege.html", "to": "page.html"})[0], 200)
        st, _, b = self.req("/api/files/a__b/page.html", "DELETE")
        trash = json.loads(b)["trash"]
        self.assertFalse(os.path.exists(os.path.join(os.environ["DASH_FILES"], "a__b", "page.html")))
        self.assertEqual(op({"pid": "a__b", "op": "restore", "trash": trash})[0], 200)
        self.assertTrue(os.path.exists(os.path.join(os.environ["DASH_FILES"], "a__b", "page.html")))
        self.assertEqual(op({"pid": "a__b", "op": "rename", "name": "page.html", "to": "../evil"})[0], 200)
        self.assertTrue(os.path.exists(os.path.join(os.environ["DASH_FILES"], "a__b", "evil")))

    def test_repo_icon_endpoint(self):
        d = os.path.join(TMP, "icon-clone")
        os.makedirs(os.path.join(d, "public"), exist_ok=True)
        with open(os.path.join(d, "public", "favicon.svg"), "w") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"></svg>')
        with open(os.path.join(d, "public", "notes.txt"), "w") as f:
            f.write("nope")
        with unittest.mock.patch.object(server, "clone_path", lambda full: d if full == "demo-user/tool" else None):
            st, h, b = self.req("/api/repo-icon?repo=demo-user/tool&p=public/favicon.svg")
            self.assertEqual(st, 200)
            self.assertEqual(h["Content-Type"], "image/svg+xml")
            self.assertIn("sandbox", h["Content-Security-Policy"])
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertTrue(b.startswith(b"<svg"))
            self.assertEqual(self.req("/api/repo-icon?repo=demo-user/tool&p=public/notes.txt")[0], 404)
            self.assertEqual(self.req("/api/repo-icon?repo=demo-user/tool&p=../outside.svg")[0], 404)
            self.assertEqual(self.req("/api/repo-icon?repo=other/repo&p=public/favicon.svg")[0], 404)

    def test_with_clones_adds_icon_meta(self):
        d = os.path.join(TMP, "icon-clone-2")
        os.makedirs(os.path.join(d, "assets"), exist_ok=True)
        with open(os.path.join(d, "assets", "favicon.svg"), "w") as f:
            f.write("<svg/>")
        tree = {"owners": [{"login": "demo-user", "repos": [
            {"full": "demo-user/alpha-browser", "desc": "browser automation", "name": "alpha-browser"}]}]}
        with unittest.mock.patch.object(server, "clone_path", lambda full: d if full == "demo-user/alpha-browser" else None), \
                unittest.mock.patch.object(server, "clone_state_at", lambda full, path: "clean" if path else None):
            out = server.with_clones(tree)
        r = out["owners"][0]["repos"][0]
        self.assertEqual(r["local"], "clean")
        self.assertEqual(r["icon"]["asset"], "assets/favicon.svg")
        self.assertIn("assets/favicon.svg", r["icon"]["assets"])
        self.assertTrue(r["icon"]["suggest"])
        self.assertTrue(r["icon"]["color"].startswith("#"))

    def test_head_then_get_keepalive(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        try:
            c.request("HEAD", "/api/data")
            r1 = c.getresponse()
            self.assertEqual(r1.status, 200)
            self.assertEqual(r1.read(), b"")
            c.request("GET", "/api/data")
            r2 = c.getresponse()
            self.assertEqual(r2.status, 200)
            self.assertTrue(r2.read().startswith(b"{"))
        finally:
            c.close()


class Claude(unittest.TestCase):
    def test_issue_command(self):
        cmd = server.claude_cmd({"repo": "a/b", "n": 4, "title": "Fix \"the export\""})
        self.assertEqual(cmd[:2], ["env", "CLAUDE_ROUTE=auto"], "automatic routing of the model-router plugin")
        self.assertTrue(cmd[2].endswith("claude"))
        self.assertEqual(cmd[3], "--dangerously-skip-permissions")
        self.assertIn("a/b#4", cmd[4])
        self.assertIn("“Fix \"the export\"”", cmd[4])

    def test_issue_agy_command(self):
        cmd = server.agy_cmd({"repo": "a/b", "n": 4, "title": "Fix \"the export\""}, "/tmp")
        self.assertTrue(cmd[0].endswith("agy"))
        self.assertEqual(cmd[1], "--dangerously-skip-permissions")
        self.assertEqual(cmd[2], "--settings")
        self.assertIn("trustedWorkspaces", cmd[3])
        self.assertEqual(cmd[4], "-i")
        self.assertIn("a/b#4", cmd[5])

    def test_no_more_external_window(self):
        self.assertNotIn("ptyxis", server.local_action.__code__.co_consts + server.local_action.__code__.co_names)


class ClonePath(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="agentdesk-clones-")
        self.root = self.td.name
        self.old_repos = server.REPOS
        server.REPOS = self.root
        server._CLONE_PATHS.clear()
        server._CLONE_INDEX["t"] = 0

    def tearDown(self):
        server.REPOS = self.old_repos
        server._CLONE_PATHS.clear()
        server._CLONE_INDEX["t"] = 0
        self.td.cleanup()

    def _mkrepo(self, rel, url):
        d = os.path.join(self.root, rel)
        os.makedirs(os.path.join(d, ".git"), exist_ok=True)
        with open(os.path.join(d, ".git", "config"), "w", encoding="utf-8") as f:
            f.write(f'[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n\turl = {url}\n')
        return d

    def test_finds_clone_under_previous_owner_and_renamed_folder(self):
        same = self._mkrepo("old-owner/alpha", "https://github.com/new-owner/alpha.git")
        renamed = self._mkrepo("old-owner/old-owner.github.io", "git@github.com:new-owner/new-owner.github.io.git")
        dotgh = self._mkrepo("old-owner/.github", "https://github.com/new-owner/.github.git")
        flat = self._mkrepo("flat-tool", "https://github.com/new-owner/flat-tool")
        self.assertEqual(server.clone_path("new-owner/alpha"), same)
        self.assertEqual(server.clone_path("new-owner/new-owner.github.io"), renamed)
        self.assertEqual(server.clone_path("new-owner/.github"), dotgh)
        self.assertEqual(server.clone_path("new-owner/flat-tool"), flat)
        self.assertIsNone(server.clone_path("new-owner/not-cloned"))

    def test_canonical_folder_wins_over_old_owner_folder(self):
        self._mkrepo("old-owner/beta", "https://github.com/new-owner/beta.git")
        canon = self._mkrepo("new-owner/beta", "https://github.com/new-owner/beta.git")
        self.assertEqual(server.clone_path("new-owner/beta"), canon)


if __name__ == "__main__":
    unittest.main()
