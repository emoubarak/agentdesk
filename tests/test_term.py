"""Terminals: who may open one, tmux sessions, WebSocket handshake, input and output, agent state written by hooks. Needs
tmux; the test server is stopped at the end."""
import base64, re, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="dashboard-term-")
_TMP_ROOT = os.path.realpath(tempfile.gettempdir())
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in dict(DASH_DATA=os.path.join(TMP, "data.json"), DASH_FILES=os.path.join(TMP, "files"),
                  DASH_BACKUPS=os.path.join(TMP, "backups"),
                  DASH_GH_CACHE=os.path.join(TMP, "gh.json"), DASH_NO_SYNC="1", DASH_CONFIG=os.devnull, DASH_HOME=TMP, DASH_SECRETS=os.path.join(TMP, "secrets"), DASH_BYPASS="1", DASH_SCRUB_PREFIXES="RUNNER_,_RUNNER_,TERMINAL_", DASH_SCRUB_DIR=os.path.expanduser("~/.runner"), DASH_LOCAL_TERMINALS="1", DASH_SCOPE="0",
                  DASH_REMOTE_ID="laptop", DASH_REMOTE_LABEL="Laptop", DASH_REMOTE_HOST="laptop", DASH_REMOTE_VIEW="/mnt/dash-home", DASH_REMOTE_MOUNT="/mnt/dash-remote",
                  DASH_AGENTS=os.path.join(TMP, "agents.json"), DASH_AGENTS_LINKS=os.path.join(TMP, "agent-links.json")).items():
    if _k in ("DASH_DATA", "DASH_FILES", "DASH_BACKUPS", "DASH_HOME", "DASH_GH_CACHE", "DASH_SECRETS", "DASH_AGENTS", "DASH_AGENTS_LINKS"):
        if not os.path.realpath(os.environ.get(_k, "")).startswith(_TMP_ROOT + os.sep):
            os.environ[_k] = _v
    else:
        os.environ.setdefault(_k, _v)
sys.path.insert(0, ROOT)
import server, term  # noqa: E402
from unittest import mock  # noqa: E402

term.SOCK = os.environ["DASH_TMUX"] = f"dashtest-unit-{os.getpid()}"
term.STATE = os.path.join(TMP, "term")
HOOK = os.environ.get("DASH_TEST_HOOK", "")  # a richer hook of your own
TS = {"Self": {"TailscaleIPs": ["203.0.113.1"], "UserID": 7, "DNSName": "pc.tail.example.net."}, "User": {"7": {"LoginName": "me@x"}},
      "Peer": {"a": {"TailscaleIPs": ["203.0.113.2"], "UserID": 7}, "b": {"TailscaleIPs": ["203.0.113.3"], "UserID": 7, "Tags": ["tag:srv"]},
               "c": {"TailscaleIPs": ["203.0.113.4"], "UserID": 9}}}


class Fake(server.Handler):
    def __init__(self, peer, headers):
        self.client_address, self.headers = (peer, 1), headers


class Access(unittest.TestCase):
    def setUp(self):
        self.old = server.tailnet, server.HOST
        server.tailnet, server.HOST = (lambda: TS), "203.0.113.1"

    def tearDown(self):
        server.tailnet, server.HOST = self.old

    def ok(self, peer, **h):
        return Fake(peer, {"Host": "pc:8420", **h})._term_ok()

    def test_who_may_open_a_terminal(self):
        self.assertTrue(self.ok("203.0.113.1"))
        serve = lambda ip, login="me@x": {"Tailscale-User-Login": login, "X-Forwarded-For": ip} if login else {"X-Forwarded-For": ip}
        self.assertTrue(self.ok("203.0.113.1", **serve("203.0.113.2")))
        self.assertTrue(self.ok("203.0.113.1", **serve("203.0.113.1")))                 # through serve from the host
        self.assertFalse(self.ok("203.0.113.1", **serve("203.0.113.2", "other@x")))
        self.assertFalse(self.ok("203.0.113.1", **serve("203.0.113.3", None)))
        self.assertFalse(self.ok("203.0.113.1", **serve("203.0.113.3")))
        self.assertTrue(self.ok("203.0.113.2"))
        self.assertFalse(self.ok("203.0.113.3"))
        self.assertFalse(self.ok("203.0.113.4"))                                      # another account
        self.assertFalse(self.ok("203.0.113.9"))                                      # unknown
        self.assertFalse(self.ok("127.0.0.1"))
        self.assertFalse(self.ok("203.0.113.2", Origin="http://evil.example"))         # foreign page
        self.assertTrue(self.ok("203.0.113.2", Origin="http://pc:8420"))
        self.assertFalse(Fake("203.0.113.2", {"Host": "evil.example"})._term_ok())     # DNS rebinding

    def test_files_of_a_sandboxed_preview(self):
        """Brave sends Origin: null for every file of a sandboxed page: they load, a script of the page reads nothing."""
        def ok(dest, mode, page=True, origin="null"):
            h = {"Host": "pc:8420", "Origin": origin, "Sec-Fetch-Dest": dest, "Sec-Fetch-Mode": mode}
            return Fake("203.0.113.2", h)._term_ok(page=page)
        for dest, mode in (("style", "no-cors"), ("script", "no-cors"), ("script", "cors"), ("font", "cors"), ("image", "no-cors"),
                           ("video", "no-cors"), ("iframe", "navigate")):
            self.assertTrue(ok(dest, mode), (dest, mode))
            self.assertFalse(ok(dest, mode, page=False), (dest, mode))                 # the rest of the terminal API
            self.assertFalse(ok(dest, mode, origin="http://evil.example"), (dest, mode))
        self.assertFalse(ok("empty", "cors"))                                          # fetch()
        self.assertFalse(ok("image", "cors"))                                          # pixels read through a canvas
        self.assertFalse(Fake("203.0.113.2", {"Host": "pc:8420", "Origin": "null"})._term_ok(page=True))
        self.assertFalse(Fake("203.0.113.4", {"Host": "pc:8420", "Origin": "null", "Sec-Fetch-Dest": "style", "Sec-Fetch-Mode": "no-cors"})._term_ok(page=True))

    def test_ip_behind_tailscale_serve(self):
        h = {"Tailscale-User-Login": "me@x", "X-Forwarded-For": "203.0.113.2"}
        self.assertEqual(Fake("203.0.113.1", h).client_ip(), "203.0.113.2")
        self.assertEqual(Fake("203.0.113.4", h).client_ip(), "203.0.113.4")
        self.assertEqual(Fake("203.0.113.1", {"X-Forwarded-For": "203.0.113.2"}).client_ip(), "203.0.113.1")


def frame(data, op=2):
    mask, n = os.urandom(4), len(data)
    head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
    return head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data))


@unittest.skipUnless(shutil.which("tmux"), "tmux absent")
class Sessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(os.path.expanduser("~/repos"), exist_ok=True)
        cls.dir = tempfile.mkdtemp(prefix="project-")
        cls.old = server.GH.tree, server.clone_path, server.HOST
        server.HOST = "127.0.0.1"
        server.GH.tree = lambda *a, **k: {"owners": [{"login": "a", "repos": [{"full": "a/b", "issues": []}]}]}
        server.clone_path = lambda full: cls.dir if full == "a/b" else None
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.GH.tree, server.clone_path, server.HOST = cls.old
        term.tmux("kill-server")

    def post(self, a, body):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/term/{a}", json.dumps(body).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "X-Dashboard": "1"})
        try:
            with urllib.request.urlopen(r) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_pasted_image(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
        def up(b):
            r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/term/upload", b, method="POST",
                                       headers={"Content-Type": "application/octet-stream", "X-Dashboard": "1"})
            try:
                with urllib.request.urlopen(r) as x:
                    return x.status, json.loads(x.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")
        old, server.TERM_IMG = server.TERM_IMG, tempfile.mkdtemp(prefix="img-")
        try:
            code, d = up(png)
            self.assertEqual(code, 200, d)
            self.assertTrue(d["path"].startswith(server.TERM_IMG) and d["path"].endswith(".png"))
            self.assertEqual(open(d["path"], "rb").read(), png)
            self.assertEqual(up(b"#!/bin/sh\nrm -rf ~")[0], 415)
            self.assertEqual(up(b"")[0], 400)
        finally:
            shutil.rmtree(server.TERM_IMG, ignore_errors=True)
            server.TERM_IMG = old

    def test_pasted_file(self):
        """Any file attached from the Chat view: stored under its extension, served as plain text or inline document."""
        old, server.TERM_IMG = server.TERM_IMG, tempfile.mkdtemp(prefix="att-")
        try:
            def up(b, nm):
                h = {"Content-Type": "application/octet-stream", "X-Dashboard": "1"}
                if nm:
                    h["X-File-Name"] = urllib.parse.quote(nm)
                r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/term/upload", b, method="POST", headers=h)
                try:
                    with urllib.request.urlopen(r) as x:
                        return x.status, json.loads(x.read())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read() or b"{}")
            code, d = up(b"# Plan\n", "Notes de reunion.md")
            self.assertEqual(code, 200, d)
            self.assertTrue(d["path"].startswith(server.TERM_IMG) and d["path"].endswith("-Notes-de-reunion.md"))
            self.assertEqual((d["name"], d["kind"]), ("Notes de reunion.md", "markdown"))
            self.assertEqual(open(d["path"], "rb").read(), b"# Plan\n")
            code, pdf = up(b"%PDF-1.4\n", "rapport.pdf")
            self.assertEqual((code, pdf["kind"]), (200, "pdf"))
            code, html = up(b"<script>x</script>", "page.html")
            self.assertEqual((code, html["kind"]), (200, "html"))
            self.assertEqual(up(b"", "empty.txt")[0], 400)
            tid = term.create("a/b", self.dir, "shell", dict(os.environ))
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/file?id={tid}&p={urllib.parse.quote(d['path'])}") as x:
                    self.assertEqual(x.headers["Content-Type"], "text/plain")
                    self.assertTrue(x.headers["Content-Disposition"].startswith("inline;"))
                    self.assertEqual(x.read(), b"# Plan\n")
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/file?id={tid}&p={urllib.parse.quote(html['path'])}") as x:
                    self.assertEqual(x.headers["Content-Type"], "text/html")
                    self.assertEqual(x.headers["Content-Security-Policy"], "sandbox allow-scripts")
                # HTML preview route: the page, its relative assets, and a sandboxed document
                os.makedirs(os.path.join(server.TERM_IMG, "assets"), exist_ok=True)
                open(os.path.join(server.TERM_IMG, "assets", "app.js"), "w").write("window.ok=1")
                open(html["path"], "w").write("<!doctype html><script src='assets/app.js'></script><h1>Prototype</h1>")
                tok = base64.urlsafe_b64encode(json.dumps({"i": tid, "p": html["path"], "d": []}).encode()).decode().rstrip("=")
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/page/{tok}/") as x:
                    self.assertEqual(x.headers["Content-Type"], "text/html; charset=utf-8")
                    self.assertEqual(x.headers["Content-Security-Policy"], "sandbox allow-scripts")
                    self.assertIn(b"Prototype", x.read())
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/page/{tok}/assets/app.js") as x:
                    self.assertEqual(x.headers["Content-Type"], "text/javascript; charset=utf-8")
                    self.assertEqual(x.headers["Access-Control-Allow-Origin"], "*")
                    self.assertEqual(x.read(), b"window.ok=1")
                    self.assertIsNone(x.headers["Content-Security-Policy"])
                open(os.path.join(server.TERM_IMG, "assets", "next.html"), "w").write("<h1>Next</h1>")
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/page/{tok}/assets/next.html") as x:
                    self.assertEqual(x.headers["Content-Security-Policy"], "sandbox allow-scripts")
                for bad in (f"http://127.0.0.1:{self.port}/api/term/page/{tok}/../rapport.pdf",
                            f"http://127.0.0.1:{self.port}/api/term/page/{tok}/%2e%2e/rapport.pdf"):
                    with self.assertRaises(urllib.error.HTTPError) as cm:
                        urllib.request.urlopen(bad)
                    self.assertEqual(cm.exception.code, 404)
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/file?id={tid}&p={urllib.parse.quote(pdf['path'])}") as x:
                    self.assertEqual(x.headers["Content-Type"], "application/pdf")
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/file?id={tid}&p={urllib.parse.quote(pdf['path'])}&dl=1") as x:
                    self.assertTrue(x.headers["Content-Disposition"].startswith("attachment;"))
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/file?id={tid}&p=%2Fetc%2Fpasswd")
                self.assertEqual(cm.exception.code, 404)
            finally:
                term.kill(tid)
        finally:
            shutil.rmtree(server.TERM_IMG, ignore_errors=True)
            server.TERM_IMG = old

    def test_shared_clipboard(self):
        """A copy in a terminal is written to the host clipboard and given to the other pages, never to the one that
        copied."""
        old = term.CLIP.cmd
        term.CLIP.cmd = None
        qa, qb = term.CLIP.listen("pageA000"), term.CLIP.listen("pageB000")
        try:
            self.assertTrue(term.CLIP.set("hello", origin="pageA000"))
            self.assertEqual(qb.get_nowait(), "hello")
            self.assertTrue(qa.empty(), "the page that copied does not receive its own copy")
            self.assertFalse(term.CLIP.set("hello", origin="pageA000"), "same text: nothing new")
            code, d = self.post("clip", {"text": "hi", "page": "pageB000"})
            self.assertEqual(code, 200, d)
            self.assertEqual(qa.get_nowait(), "hi")
            self.assertTrue(qb.empty(), "the page that copied is excluded")
            self.assertEqual(self.post("clip", {"text": ""})[0], 400)
        finally:
            term.CLIP.cmd = old
            term.CLIP.leave(qa)
            term.CLIP.leave(qb)

    def ws(self, tid, origin=None):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall((f"GET /api/term/ws?id={tid}&cols=90&rows=20 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                   f"Origin: {origin or f'http://127.0.0.1:{self.port}'}\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += s.recv(1)
        return s, head.decode(), term.accept_key(key)

    def test_create_write_read_close(self):
        code, d = self.post("new", {"repo": "a/b", "kind": "shell"})
        self.assertEqual(code, 200, d)
        tid = d["id"]
        self.assertEqual([(x["id"], x["repo"], x["kind"]) for x in term.sessions()], [(tid, "a/b", "shell")])
        self.assertEqual(self.post("new", {"repo": "x/y", "kind": "shell"})[0], 404)
        self.assertEqual(self.post("new", {"repo": "a/b", "kind": "rm -rf"})[0], 400)
        self.assertEqual(term.PROGRAMS["claude"], "claude --dangerously-skip-permissions")
        self.assertEqual(term.PROGRAMS["opencode-auto"], "opencode --standalone --auto", "--standalone: the status extension knows the DASH_TERM of this terminal")

        s, head, accept = self.ws(tid, "http://evil.example")
        self.assertTrue(head.startswith("HTTP/1.1 403"), head)
        s.close()

        s, head, accept = self.ws(tid)
        self.assertTrue(head.startswith("HTTP/1.1 101"), head)
        self.assertIn(accept, head)
        s.sendall(frame(b'{"cols": 90, "rows": 20}', 1) + frame(b"echo SORTIE-$((6*7)); echo $DASH_TERM; pwd\r"))
        out, end = b"", time.time() + 8
        while time.time() < end and (b"SORTIE-42" not in out or self.dir.encode() not in out.split(b"SORTIE-42")[-1]):
            try:
                out += s.recv(65536)
            except socket.timeout:
                break
        self.assertIn(b"SORTIE-42", out)
        self.assertIn(tid.encode(), out)
        self.assertIn(self.dir.encode(), out)
        s.close()

        time.sleep(0.5)
        self.assertTrue(term.find(tid), "closing the page does not close the session")
        self.assertEqual(self.post("kill", {"id": tid})[0], 200)
        self.assertFalse(term.find(tid))

    def test_launch_in_the_open_terminal(self):
        """An agent button starts the agent in the terminal it is shown in: no new one, never over a running command."""
        tid = self.post("new", {"repo": "a/b", "kind": "shell"})[1]["id"]
        self.addCleanup(term.kill, tid)
        def until(ok):
            end = time.time() + 8
            while time.time() < end and not ok():
                time.sleep(0.1)
            self.assertTrue(ok(), term._screen(tid))
        until(lambda: term._screen(tid).strip() and not term._shell(tid)["busy"])
        self.assertEqual(self.post("launch", {"id": tid, "kind": "shell"})[0], 400)
        self.assertEqual(self.post("launch", {"id": "t99999999", "kind": "pi"})[0], 404)
        before = [s["id"] for s in term.sessions()]
        with mock.patch.dict(term.PROGRAMS, {"pi": "echo PI-$((6*7)) $DASH_TERM; sleep 30"}):
            term.tmux("send-keys", "-t", "=" + tid + ":", "typed and not run")
            code, d = self.post("launch", {"id": tid, "kind": "pi"})
            self.assertEqual(code, 200, d)
            until(lambda: "PI-42 " + tid in term._screen(tid) and term._shell(tid)["cmd"] == "sleep")
            code, d = self.post("launch", {"id": tid, "kind": "pi"})
            self.assertEqual(code, 409, d)
            self.assertIn("sleep is running", json.dumps(d))
        self.assertEqual([s["id"] for s in term.sessions()], before)

    def test_chat_reads_the_conversation_and_refuses_without_claude(self):
        """Chat view: the conversation is read from the file noted by the hook, from a byte offset; a message is never
        pasted into a shell where Claude no longer runs."""
        code, d = self.post("new", {"repo": "a/b", "kind": "shell"})
        tid = d["id"]
        old = term.PROJECTS
        term.PROJECTS = proj = os.path.realpath(tempfile.mkdtemp(prefix="projects-"))
        try:
            f = os.path.join(proj, "s1.jsonl")
            L = [{"type": "user", "uuid": "u1", "message": {"content": "<system-reminder>hidden</system-reminder>Hello Claude"}},
                 {"type": "user", "uuid": "m1", "isMeta": True, "message": {"content": "meta"}},
                 {"type": "assistant", "uuid": "a1", "message": {"id": "x", "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "I am looking."}]}},
                 {"type": "assistant", "uuid": "a2", "message": {"id": "x", "content": [{"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "ls -la", "description": "List"}}]}},
                 {"type": "user", "uuid": "r1", "message": {"content": [{"type": "tool_result", "tool_use_id": "tu1", "content": [{"type": "text", "text": "\x1b[1mfile\x1b[0m"}]}]}},
                 {"type": "assistant", "uuid": "s1", "isSidechain": True, "message": {"content": [{"type": "text", "text": "sous-agent"}]}},
                 {"type": "user", "uuid": "c1", "message": {"content": "<command-name>/model</command-name><command-args>opus</command-args>"}},
                 {"type": "attachment", "uuid": "q1", "attachment": {"type": "queued_command", "prompt": "typed while it was working"}},
                 {"type": "attachment", "uuid": "q2", "attachment": {"type": "queued_command", "prompt": [
                     {"type": "text", "text": "[Image #1]look"}, {"type": "image", "source": {"type": "base64", "data": "/9j/AAAA"}}]}},
                 {"type": "user", "uuid": "n1", "message": {"content": "<task-notification><summary>Build finished</summary></task-notification>"}},
                 {"type": "user", "uuid": "k1", "isCompactSummary": True, "message": {"content": "long summary"}},
                 {"type": "file-history-snapshot"}]
            with open(f, "w") as fh:
                fh.write("".join(json.dumps(x) + "\n" for x in L) + '{"type": "user", "uuid": "cut"')
            os.makedirs(term.STATE, exist_ok=True)
            with open(os.path.join(term.STATE, tid + ".claude.json"), "w") as fh:
                json.dump({"transcript": f, "session": "s1"}, fh)
            self.assertTrue(term.find(tid)["chat"], "the page knows the conversation exists")
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/chat?id={tid}") as r:
                c = json.load(r)
            self.assertEqual(c["session"], "s1")
            self.assertEqual([(i["role"], i.get("text") or i.get("summary")) for i in c["items"]],
                             [("user", "Hello Claude"), ("assistant", "I am looking."), ("tool", "ls -la"), ("result", "file"), ("system", "/model opus"),
                              ("user", "typed while it was working"), ("user", "[Image #1]look"), ("system", "Background task: Build finished")])
            self.assertEqual(c["next"], os.path.getsize(f) - len('{"type": "user", "uuid": "cut"'.encode()), "the unfinished line will be reread")
            with open(f, "a") as fh:
                fh.write(', "message": {"content": "more"}}\n')
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/chat?id={tid}&from={c['next']}") as r:
                self.assertEqual([i["text"] for i in json.load(r)["items"]], ["more"], "only what was added")
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/chat?id={tid}&from=999999999") as r:
                self.assertTrue(json.load(r)["reset"], "file replaced: the page starts over (no duplicates)")
            os.remove(f)
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/chat?id={tid}") as r:
                self.assertIsNone(json.load(r)["next"], "no file yet: no resume at byte 0")
            with open(os.path.join(term.STATE, tid + ".claude.json"), "w") as fh:
                json.dump({"transcript": "/etc/passwd", "session": "x"}, fh)
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/chat?id={tid}") as r:
                self.assertEqual(json.load(r)["items"], [], "nothing outside ~/.claude/projects")
        finally:
            term.PROJECTS = old
        code, d = self.post("say", {"id": tid, "text": "touch /tmp/do-not-create"})
        self.assertEqual(code, 409, "Claude is not running: the text is not pasted into the shell")
        self.assertEqual(self.post("interrupt", {"id": tid})[0], 409)
        self.assertEqual(self.post("say", {"id": tid, "text": "  "})[0], 400)
        self.assertEqual(self.post("kill", {"id": tid})[0], 200)
        self.assertFalse(os.path.exists(os.path.join(term.STATE, tid + ".claude.json")), "closed: the link to the conversation goes with it")

    def test_chat_pi_and_opencode(self):
        """Chat view for pi (jsonl) and opencode (sqlite): same items as Claude; an unfinished opencode message is
        reread."""
        import sqlite3
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        f = os.path.join(self.dir, "s.jsonl")
        with open(f, "w") as h:
            for o in ({"type": "session", "id": "x"}, {"type": "message", "id": "u", "message": {"role": "user", "content": [{"type": "text", "text": "Hi"}]}},
                      {"type": "message", "id": "a", "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "hum"}, {"type": "toolCall", "id": "c1", "name": "edit", "arguments": {"path": "/x", "edits": [{"oldText": "a", "newText": "b"}]}}]}},
                      {"type": "message", "id": "r", "message": {"role": "toolResult", "toolCallId": "c1", "isError": True, "content": [{"type": "text", "text": "no"}]}}):
                h.write(json.dumps(o) + "\n")
        with open(os.path.join(term.STATE, tid + ".pi.json"), "w") as h:
            json.dump({"session": f}, h)
        self.assertEqual(term.find(tid)["chat"], "pi")
        d = term.chat_read(tid)
        self.assertEqual([i["role"] for i in d["items"]], ["user", "thinking", "tool", "result"])
        self.assertEqual((d["items"][2]["name"], d["items"][2]["input"]), ("Edit", {"file_path": "/x", "old_string": "a", "new_string": "b"}))
        self.assertTrue(d["items"][3]["error"])
        dbf = os.path.join(self.dir, "oc.db")
        db = sqlite3.connect(dbf)
        db.execute("create table session_message(id,session_id,type,seq,data)")
        db.execute("create table session_part(message_id,session_id,ordinal,data)")
        sid = "ses_abcdef123456"
        db.execute("insert into session_message values('m1',?,'user',1,?)", (sid, json.dumps({"text": "Hello"})))
        db.execute("insert into session_message values('m2',?,'assistant',2,?)", (sid, json.dumps({"time": {}, "content": []})))
        db.execute("insert into session_part values('m2',?,0,?)", (sid, json.dumps({"type": "tool", "id": "k", "name": "shell", "state": {"status": "running", "input": {"command": "ls"}}})))
        db.execute("insert into session_part values('m2',?,1,?)", (sid, json.dumps({"type": "text", "text": "running"})))
        db.commit()
        with open(os.path.join(term.STATE, tid + ".opencode.json"), "w") as h:
            json.dump({"session": sid}, h)
        os.utime(os.path.join(term.STATE, tid + ".opencode.json"), (time.time() + 5,) * 2)
        with mock.patch.object(term, "OC_DB", dbf):
            d = term.chat_read(tid)
            self.assertEqual(([i["role"] for i in d["items"]], d["next"], d["agent"], d["cost"]), (["user", "tool"], 2, "opencode", 0))
            db.execute("update session_message set data=? where id='m2'", (json.dumps({"time": {"completed": 1}, "content": [], "model": {"providerID": "openrouter"}, "cost": 0.125}),))
            db.execute("insert into session_message values('m3',?,'assistant',3,?)", (sid, json.dumps({"time": {"completed": 1}, "content": [], "model": {"providerID": "opencode-go"}, "cost": 0.5})))
            db.execute("update session_part set data=? where ordinal=0", (json.dumps({"type": "tool", "id": "k", "name": "shell", "state": {"status": "completed", "input": {"command": "ls"}, "content": [{"type": "text", "text": "f"}]}}),))
            db.commit()
            d = term.chat_read(tid, 2)
            self.assertEqual([i["role"] for i in d["items"]], ["tool", "result", "assistant"])
            self.assertEqual(d["cost"], 0.125, "OpenRouter spend only, not the subscription provider")
            self.assertTrue(term.chat_read(tid, 99)["reset"])
        db.close()
        oc = os.path.join(term.STATE, tid + ".opencode.json")
        real = term.tmux
        for screen, age, expected in (("  ┃  Ask anything… \"x\"", 0, "ses_abcdef1234"), ("  ┃  Ask anything", 60, "ses_abcdef1234"), ("  ┃  Ask anything… \"x\"", 60, "")):
            with open(oc, "w") as h:
                json.dump({"session": "ses_abcdef1234"}, h)
            os.utime(oc, (time.time() - age,) * 2)
            term.tmux = lambda *a: type("R", (), {"returncode": 0, "stdout": screen})()
            try:
                term.opencode_home(tid)
            finally:
                term.tmux = real
            self.assertEqual(term.opencode_session(tid), expected, screen)
        with open(oc, "w") as h:
            json.dump({"session": "ses_abcdef1234", "src": "tui"}, h)
        os.utime(oc, (time.time() - 60,) * 2)
        term.tmux = lambda *a: type("R", (), {"returncode": 0, "stdout": "  ┃  Ask anything… \"x\""})()
        try:
            term.opencode_home(tid)
        finally:
            term.tmux = real
        self.assertEqual(term.opencode_session(tid), "ses_abcdef1234")
        os.unlink(oc)
        rule = "─" * 40
        term.tmux = lambda *a: type("R", (), {"returncode": 0, "stdout": f"❯ old\n{rule}\n❯\u00a0one two thr\n  ee\n{rule}\n  foot\n"})()
        try:
            self.assertEqual(term._input_box(tid), "onetwothree")
        finally:
            term.tmux = real
        with open(os.path.join(term.STATE, tid + ".claude.json"), "w") as h:
            json.dump({"transcript": "/x", "session": "s1"}, h)
        os.utime(os.path.join(term.STATE, tid + ".claude.json"), (1, 1))
        for n in ("claude", "pi"):
            shutil.copy("/usr/bin/bash", os.path.join(self.dir, n))
        term.tmux("send-keys", "-t", "=" + tid + ":", f"{self.dir}/claude -c '{self.dir}/pi -c \"sleep 20; true\"; true'", "Enter")
        for _ in range(40):
            if term.find(tid)["chat"] == "claude":
                break
            time.sleep(0.1)
        self.assertEqual(term.find(tid)["chat"], "claude", "an agent started by Claude does not take over its Chat")
        self.assertEqual(self.post("say", {"id": tid, "text": "x", "images": ["/etc/passwd"]})[0], 400, "only an image sent by the page")
        term.kill(tid)

    def test_claude_in_foreground_only(self):
        """A Chat message is pasted only if Claude holds the keyboard: not while suspended nor while a question is open."""
        fake = os.path.join(tempfile.mkdtemp(prefix="fake-"), "claude")
        shutil.copy("/usr/bin/sleep", fake)
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        time.sleep(0.5)
        self.assertIs(term.find(tid)["live"], False, "blank shell: no agent in it")
        term.tmux("send-keys", "-t", "=" + tid + ":", fake + " 30", "Enter")
        for _ in range(30):
            if term.claude_running(tid):
                break
            time.sleep(0.1)
        self.assertTrue(term.claude_running(tid), "\"claude\" in the foreground")
        self.assertIs(term.find(tid)["live"], True, "typed by hand in a shell: the page knows an agent runs")
        os.makedirs(term.STATE, exist_ok=True)
        with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
            json.dump({"state": "wait", "t": time.time(), "msg": "Claude veut lancer Bash", "ask": True}, f)
        self.assertTrue(term.find(tid)["ask"])
        code, d = self.post("say", {"id": tid, "text": "yes"})
        self.assertEqual(code, 409)
        self.assertIn("question", d["message"])
        term.tmux("send-keys", "-t", "=" + tid + ":", "C-z")
        for _ in range(30):
            if not term.claude_running(tid):
                break
            time.sleep(0.1)
        self.assertFalse(term.claude_running(tid), "suspended with Ctrl+Z: the shell has the keyboard")
        self.assertIs(term.find(tid)["live"], False)
        term.kill(tid)

    def test_assign_kinds(self):
        """An "asks first" kind never gets the bypass flag, even with DASH_BYPASS on; the default kind is accepted."""
        issue = {"n": 3, "title": "t", "repo": "a/b"}
        tree = lambda *a, **k: {"owners": [{"login": "a", "repos": [{"full": "a/b", "issues": [issue]}]}]}
        seen = {}
        with mock.patch.object(server.GH, "tree", tree), mock.patch.object(term, "create", side_effect=lambda *a, **k: seen.update(cmd=a[4]) or "t00000009"):
            for kind, skips in (("claude-ask", False), ("claude", True), ("agy", False), ("agy-auto", True)):
                code, d = self.post("new", {"repo": "a/b", "kind": kind, "n": 3})
                self.assertEqual(code, 200, (kind, d))
                self.assertIn("a/b#3", " ".join(seen["cmd"]), kind)
                self.assertEqual("--dangerously-skip-permissions" in seen["cmd"], skips, kind)

    def test_terminal_outside_any_project(self):
        """Terminal outside any project: opens in the repositories folder."""
        self.assertTrue(os.path.isdir(server.REPOS), server.REPOS)
        code, d = self.post("new", {"repo": term.HOME_REPOS, "kind": "shell"})
        self.assertEqual(code, 200, d)
        tid = d["id"]
        self.assertEqual(term.find(tid)["repo"], term.HOME_REPOS)
        r = term.tmux("list-panes", "-t", "=" + tid, "-F", "#{pane_current_path}")
        self.assertEqual(r.stdout.strip(), server.REPOS, "the terminal starts in ~/repos")
        r = term.tmux("show-environment", "-t", "=" + tid, "PROMPT_COMMAND")
        self.assertEqual(r.stdout.strip(), term.PROMPT_FIX, "\"$\" on its own line: cursor right after widening")
        self.assertEqual(self.post("kill", {"id": tid})[0], 200)

    def test_reopen_after_restart(self):
        """Host rebooted: tmux empty, terminals of open.json come back with name, order and folder."""
        d = tempfile.mkdtemp(dir=TMP)
        ids = [self.post("new", {"repo": "a/b", "kind": "shell"})[1]["id"] for _ in range(2)]
        self.post("rename", {"id": ids[1], "name": "second"})
        snap = json.load(open(os.path.join(term.STATE, "open.json")))
        self.assertEqual([t["id"] for t in snap["terms"] if t["id"] in ids], ids)
        self.assertEqual(term.restore({}, snap), [], "terminals still running: nothing")
        old = term.PROJECTS
        term.PROJECTS = os.path.realpath(tempfile.mkdtemp(prefix="projects-", dir=TMP))
        tr = os.path.join(term.PROJECTS, "11111111-2222-3333-4444-555555555555.jsonl")
        open(tr, "w").close()
        pr = os.path.join(tempfile.mkdtemp(prefix="sessions-", dir=TMP), "2026-12-01T00-00-00-000Z_abcdef.jsonl")
        open(pr, "w").close()
        try:
            snap = {"terms": [{"id": "t0000000a", "repo": "a/b", "kind": "shell", "dir": d, "name": ""},
                              {"id": "t0000000b", "repo": "a/b", "kind": "claude", "dir": d, "name": "second"},
                              {"id": "t0000000c", "repo": "a/b", "kind": "pi", "dir": d, "name": "pi"},
                              {"id": "t0000000d", "repo": "a/b", "kind": "opencode", "dir": d, "name": "opencode"}]}
            with open(os.path.join(term.STATE, "t0000000b.claude.json"), "w") as f:
                json.dump({"transcript": tr, "session": "11111111-2222-3333-4444-555555555555"}, f)
            with open(os.path.join(term.STATE, "t0000000c.pi.json"), "w") as f:
                json.dump({"session": pr, "id": "abcdef"}, f)
            with open(os.path.join(term.STATE, "t0000000d.opencode.json"), "w") as f:
                json.dump({"session": "ses_abcdef123456", "t": time.time()}, f)
            seen = []
            real = term.create
            with mock.patch.object(term, "create", lambda r, dd, k, e, c=None: seen.append((dd, k, c)) or real(r, dd, "shell", dict(os.environ))):
                done = term.restore({}, snap, force=True)
            self.assertEqual([o for o, _ in done], ["t0000000a", "t0000000b", "t0000000c", "t0000000d"])
            self.assertEqual(seen[1], (d, "claude", ["claude", "--dangerously-skip-permissions", "--resume", "11111111-2222-3333-4444-555555555555"]))
            self.assertEqual(seen[2], (d, "pi", ["pi", "--session", pr]), "pi: reopened on its conversation")
            self.assertEqual(seen[3], (d, "opencode", ["opencode", "--standalone", "--session", "ses_abcdef123456"]),
                             "opencode: reopened on its conversation, with its own server (DASH_TERM of this terminal)")
            self.assertEqual(seen[0][2], None, "shell: reopened in its folder, without a command")
            self.assertEqual(term.find(done[1][1])["name"], "second")
            self.assertFalse(os.path.exists(os.path.join(term.STATE, "t0000000b.claude.json")), "state of the old id removed")
            self.assertFalse(os.path.exists(os.path.join(term.STATE, "t0000000c.pi.json")), "pi conversation of the old id removed")
            self.assertFalse(os.path.exists(os.path.join(term.STATE, "t0000000d.opencode.json")), "opencode conversation of the old id removed")
            ids += [n for _, n in done]
        finally:
            term.PROJECTS = old
            for t in ids:
                term.kill(t)

    def test_rename_and_move_tabs(self):
        """Tab names and order are kept server side."""
        ids = [self.post("new", {"repo": "a/b", "kind": "shell"})[1]["id"] for _ in range(3)]
        try:
            mine = lambda: [s["id"] for s in term.sessions() if s["id"] in ids]
            self.assertEqual(mine(), ids, "without a chosen order: oldest first")
            for name, want in (("Site redesign", "Site redesign"), ("a;", "a;"), ("x\\;", "x\\;"), ("#{session_name}", "#{session_name}"),
                               ("é ü 🚀", "é ü 🚀"), ("-x", "-x"), ("  two\twords\n ", "two words"), ("<b>x</b>", "<b>x</b>"),
                               ("z" * 90, "z" * term.NAME_MAX)):
                code, d = self.post("rename", {"id": ids[0], "name": name})
                self.assertEqual((code, d.get("name")), (200, want), name)
                self.assertEqual(term.find(ids[0])["name"], want, name)
            self.assertEqual(term.find(ids[1])["name"], "", "the others keep their default name")
            self.assertEqual(self.post("rename", {"id": ids[0], "name": "   "})[0], 200)
            self.assertEqual(term.find(ids[0])["name"], "", "empty name: back to the default name")
            self.assertNotIn(ids[0], term.tabs()["names"])
            self.assertEqual(self.post("rename", {"id": "t99999999", "name": "x"})[0], 404)
            self.assertEqual(self.post("rename", {"id": ids[0], "name": 3})[0], 400)
            others = [s["id"] for s in term.sessions() if s["id"] not in ids]
            want = [ids[2], ids[0], ids[1]]
            self.assertEqual(self.post("order", {"ids": others + want + ["t99999999", "not-an-id"]})[0], 200)
            self.assertEqual(mine(), want)
            self.assertEqual(term.tabs()["order"], others + want, "unknown ids removed")
            new = self.post("new", {"repo": "a/b", "kind": "shell"})[1]["id"]
            ids.append(new)
            self.assertEqual(mine(), want + [new], "a new terminal comes at the end")
            self.assertEqual(self.post("order", {"ids": "x"})[0], 400)
            self.assertEqual(self.post("order", {"ids": [new, want[0]]})[0], 200)
            self.assertEqual(mine(), [new, want[1], want[2], want[0]])
            self.assertEqual([s["id"] for s in term.sessions() if s["id"] not in ids], others, "the other terminals keep their place")
            self.post("rename", {"id": ids[1], "name": "garde"})
            self.assertEqual(self.post("kill", {"id": ids[1]})[0], 200)
            self.post("rename", {"id": ids[0], "name": "other"})
            self.assertNotIn(ids[1], term.tabs()["names"], "terminal closed: its name is forgotten")
            self.assertNotIn(ids[1], term.tabs()["order"])
        finally:
            for tid in ids:
                self.post("kill", {"id": tid})

    def test_remote_menu_and_remote_terminal(self):
        """The new-terminal menu asks for the remote state; a remote terminal goes through the real create."""
        with mock.patch.object(term, "remote_info", return_value={"ok": True, "checking": False, "reason": "", "programs": ["claude"]}), \
                mock.patch.object(term, "remote_kinds", return_value=["shell", "claude-ask", "claude"]):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/term/hosts") as r:
                h = json.load(r)
            self.assertEqual(h["laptop"]["programs"], ["claude-ask", "claude"])
        with mock.patch.object(term, "remote_ready", return_value=False):
            code, d = self.post("new", {"repo": "a/b", "kind": "shell", "host": "laptop"})
            self.assertEqual(code, 502)
            self.assertIn("Laptop", d["message"])
        with mock.patch.object(term, "remote_ready", return_value=True), mock.patch.object(term, "remote_kinds", return_value=["shell"]):
            self.assertEqual(self.post("new", {"repo": "a/b", "kind": "pi", "host": "laptop"})[0], 400)
            self.assertEqual(self.post("new", {"repo": "a/b", "kind": "shell", "host": "x"})[0], 400)
            with mock.patch.object(term, "_remote_script", return_value="script"), \
                    mock.patch.object(term, "_remote_launch", return_value=["bash", "-lc", "sleep 30"]), \
                    mock.patch.object(term, "remote_ok", return_value=True):
                code, d = self.post("new", {"repo": "a/b", "kind": "shell", "host": "laptop"})
                self.assertEqual(code, 200, d)
                tid = d["id"]
                try:
                    self.assertEqual(term.host_of(tid), "laptop")
                    self.assertEqual(term.find(tid)["host"], "laptop")
                    with open(os.path.join(term.STATE, "open.json")) as f:
                        snap = json.load(f)
                    self.assertEqual([x["host"] for x in snap["terms"] if x["id"] == tid], ["laptop"])
                finally:
                    self.post("kill", {"id": tid})

    @unittest.skipUnless(os.path.exists(HOOK), "needs DASH_TEST_HOOK, a hook that tracks permission prompts and goals")
    def test_claude_state_from_the_hook(self):
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        fake = os.path.join(self.dir, "bin")
        os.makedirs(fake, exist_ok=True)
        calls = os.path.join(self.dir, "notify-send.txt")
        with open(os.path.join(fake, "notify-send"), "w") as f:
            f.write(f"#!/bin/sh\necho \"$*\" >> {calls}\n")
        os.chmod(os.path.join(fake, "notify-send"), 0o755)
        env = {**os.environ, "DASH_TERM": tid, "DASH_TERM_STATE": term.STATE, "PATH": fake + ":/usr/bin:/bin"}
        sent = lambda: open(calls).read().count("\n") if os.path.exists(calls) else 0
        seen = []
        for ev in ({"hook_event_name": "UserPromptSubmit"}, {"hook_event_name": "Notification", "notification_type": "permission_prompt", "message": "Bash ?"},
                   {"hook_event_name": "PostToolUse"}, {"hook_event_name": "Stop"}, {"hook_event_name": "Notification", "notification_type": "idle_prompt"}):
            subprocess.run([sys.executable, HOOK], input=json.dumps({**ev, "session_id": "test-" + tid}), text=True, env=env, timeout=10)
            x = term.find(tid)
            seen.append((x["state"], x["unseen"]))
        self.assertEqual(seen, [("busy", False), ("wait", False), ("busy", False), ("done", True), ("done", True)])
        self.assertEqual(sent(), 0, "the page or the phone notifies, never the host")
        term.PAGES.connect("pagehttp1", False)
        try:
            subprocess.run([sys.executable, HOOK], input=json.dumps({"hook_event_name": "Stop", "session_id": "test-" + tid}), text=True, env=env, timeout=10)
            self.assertEqual(sent(), 0, "a page that cannot notify changes nothing")
        finally:
            term.PAGES.disconnect("pagehttp1")
        term.PAGES.connect("pagetest1", True)
        try:
            subprocess.run([sys.executable, HOOK], input=json.dumps({"hook_event_name": "Stop", "session_id": "test-" + tid}), text=True, env=env, timeout=10)
            self.assertEqual(sent(), 0)
        finally:
            term.PAGES.disconnect("pagetest1")
        subprocess.run([sys.executable, HOOK], input=json.dumps({"hook_event_name": "Stop", "session_id": "test-" + tid}), text=True, env=env, timeout=10)
        self.assertEqual(sent(), 0, "page closed")
        self.assertEqual(term.find(tid)["msg"], "")
        term.mark_seen(tid)
        self.assertFalse(term.find(tid)["unseen"])
        subprocess.run([sys.executable, HOOK], input='{"hook_event_name": "SessionEnd"}', text=True, env=env, timeout=10)
        self.assertEqual(term.find(tid)["state"], "")
        term.kill(tid)

    def test_done_with_commands_still_running(self):
        """Shown as finished at once; the notification waits BG_HOLD in case the agent resumes."""
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        def at(age, **k):
            with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
                json.dump({"t": time.time() - age, **k}, f)
            x = term.find(tid)
            return x["state"], x["bg"], x["hold"]
        self.assertEqual(at(5, state="done", bg=2), ("done", 2, True))
        self.assertEqual(at(term.BG_HOLD + 5, state="done", bg=2), ("done", 2, False))
        self.assertEqual(at(5, state="done"), ("done", 0, False))
        self.assertEqual(at(5, state="busy", bg=2), ("busy", 0, False))
        term.kill(tid)

    def test_pi_terminal_dot(self):
        """The pi extension writes the same state file as the Claude hook, so the server knows it is pi."""
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
            json.dump({"state": "done", "t": time.time(), "msg": "Pi has finished", "ask": False, "agent": "Pi"}, f)
        self.assertEqual((term.find(tid)["state"], term.find(tid)["agent"], term.find(tid)["unseen"]), ("done", "Pi", True))
        fake = os.path.join(self.dir, "pi")
        shutil.copy("/usr/bin/sleep", fake)
        term.tmux("send-keys", "-t", "=" + tid + ":", fake + " 30", "Enter")
        for _ in range(30):
            if term.agent_running(tid):
                break
            time.sleep(0.1)
        self.assertTrue(term.agent_running(tid), "\"pi\" in the foreground: text can be pasted to it")
        term.tmux("send-keys", "-t", "=" + tid + ":", "C-z")
        for _ in range(30):
            if not term.agent_running(tid):
                break
            time.sleep(0.1)
        self.assertFalse(term.agent_running(tid), "suspended: the shell has the keyboard")
        term.kill(tid)

    def test_opencode_terminal_dot(self):
        """The opencode extension writes the same state file as the Claude hook."""
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
            json.dump({"state": "busy", "t": time.time(), "msg": "", "ask": False, "agent": "opencode"}, f)
        self.assertEqual((term.find(tid)["state"], term.find(tid)["agent"], term.find(tid)["unseen"]), ("busy", "opencode", False))
        with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
            json.dump({"state": "wait", "t": time.time(), "msg": "opencode is waiting for your answer (bash)", "ask": True, "agent": "opencode"}, f)
        self.assertEqual((term.find(tid)["state"], term.find(tid)["ask"]), ("wait", True))
        with open(os.path.join(term.STATE, tid + ".opencode.json"), "w") as f:
            json.dump({"session": "ses_abcdef123456", "t": time.time()}, f)
        self.assertEqual(term.opencode_session(tid), "ses_abcdef123456", "the noted conversation is resumed after a restart")
        with open(os.path.join(term.STATE, tid + ".opencode.json"), "w") as f:
            json.dump({"session": "n'importe quoi"}, f)
        self.assertEqual(term.opencode_session(tid), "", "a badly noted conversation resumes nothing")
        fake = os.path.join(self.dir, "opencode")
        shutil.copy("/usr/bin/sleep", fake)
        term.tmux("send-keys", "-t", "=" + tid + ":", fake + " 30", "Enter")
        for _ in range(30):
            if term.agent_running(tid):
                break
            time.sleep(0.1)
        self.assertTrue(term.agent_running(tid), "\"opencode\" in the foreground: text can be pasted to it")
        term.kill(tid)
        self.assertFalse(os.path.exists(os.path.join(term.STATE, tid + ".opencode.json")), "closing the terminal erases the noted conversation")

    @unittest.skipUnless(os.path.exists(HOOK), "needs DASH_TEST_HOOK, a hook that tracks permission prompts and goals")
    def test_goal_and_interruption(self):
        """A refused goal keeps the state busy; an interruption sets it to idle."""
        tid = term.create("a/b", self.dir, "shell", dict(os.environ))
        projects = os.path.realpath(os.path.join(self.dir, "projects"))
        os.makedirs(os.path.join(projects, "p"), exist_ok=True)
        tr = os.path.join(projects, "p", "s.jsonl")
        fake = os.path.join(self.dir, "bin2")
        os.makedirs(fake, exist_ok=True)
        calls = os.path.join(self.dir, "notify-send2.txt")
        with open(os.path.join(fake, "notify-send"), "w") as f:
            f.write(f"#!/bin/sh\necho \"$*\" >> {calls}\n")
        os.chmod(os.path.join(fake, "notify-send"), 0o755)
        env = {**os.environ, "DASH_TERM": tid, "DASH_TERM_STATE": term.STATE, "PATH": fake + ":/usr/bin:/bin"}
        sent = lambda: open(calls).read().count("\n") if os.path.exists(calls) else 0
        iso = lambda: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + ".%03dZ" % (time.time() % 1 * 1000)
        add = lambda o: open(tr, "a").write(json.dumps(o) + "\n")
        goal = lambda **k: add({"type": "attachment", "attachment": {"type": "goal_status", "condition": "test everything", **k}, "timestamp": iso()})
        hook = lambda name: subprocess.run([sys.executable, HOOK], text=True, env=env, timeout=10, input=json.dumps(
            {"hook_event_name": name, "session_id": "goal-" + tid, "transcript_path": tr}))
        state = lambda: term.find(tid)["state"]

        def until(want):
            for _ in range(40):
                if state() == want:
                    return want
                time.sleep(0.1)
            return state()
        with mock.patch.object(term, "PROJECTS", projects):
            add({"type": "user", "message": {"role": "user", "content": "<command-name>/goal</command-name>"}, "timestamp": iso()})
            goal(met=False, sentinel=True)
            hook("UserPromptSubmit")
            self.assertEqual(state(), "busy")
            hook("Stop")
            self.assertEqual(state(), "busy", "Stop during /goal: not \"done\" before the verdict")
            goal(met=False, reason="not done")
            time.sleep(1.2)
            self.assertEqual((state(), sent()), ("busy", 0), "goal not reached: Claude carries on, Stop button, no notification")
            hook("Stop")
            goal(met=True, reason="done", iterations=2, durationMs=10, tokens=5)
            self.assertEqual(until("done"), "done", "goal reached: done")
            self.assertEqual(sent(), 0, "the page or the phone notifies, never the host")
            hook("Stop")  # goal finished: ordinary Stop
            self.assertEqual(state(), "done")
            hook("UserPromptSubmit")
            self.assertEqual(state(), "busy")
            time.sleep(0.01)
            add({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}, "timestamp": iso()})
            self.assertEqual(state(), "", "interrupted (Escape, Stop button): no longer busy, no hook says so")
            hook("UserPromptSubmit")
            self.assertEqual(state(), "busy", "new message after the interruption: busy again")
        term.kill(tid)


    def test_only_one_page_notifies(self):
        """Pages open on two machines: only the one used last notifies."""
        P = term.Pages()
        P.connect("pagepc01", True, "203.0.113.1")
        P.connect("laptop01", True, "203.0.113.2")
        self.assertTrue(P.lead("pagepc01") and P.lead("laptop01"), "nobody active: all notify")
        P.here("pagepc01", True, True)
        time.sleep(0.01)
        P.here("laptop01", True, True)
        self.assertEqual((P.lead("pagepc01"), P.lead("laptop01")), (False, True))
        P.write()
        with open(os.path.join(term.STATE, "pages.json")) as f:
            self.assertEqual(json.load(f)["lead"], "203.0.113.2", "the device used last is noted (links, browser)")
        P.here("pagepc01", True, True)
        with open(os.path.join(term.STATE, "pages.json")) as f:
            self.assertEqual(json.load(f)["lead"], "203.0.113.1", "back on the host: noted at once")
        P.here("laptop01", True, True)
        P.d["laptop01"]["act"] -= P.IDLE + 5
        P.d["pagepc01"]["act"] -= P.IDLE + 5
        self.assertTrue(P.lead("pagepc01"), "nobody active for 10 min: all notify")
        P.disconnect("laptop01")
        self.assertTrue(P.lead("inconnue"), "unknown page: it notifies (twice is better than never)")
        self.assertFalse(P.here("../x", True, True))
        P.connect("http0001", False, "203.0.113.3")
        P.write()
        with open(os.path.join(term.STATE, "pages.json")) as f:
            self.assertEqual(json.load(f), {"pages": 2, "notif": 1, "lead": "203.0.113.1"})
        P.here("http0001", True, False)
        with open(os.path.join(term.STATE, "pages.json")) as f:
            self.assertEqual(json.load(f), {"pages": 2, "notif": 2, "lead": "203.0.113.1"})


class OtherConfigFolder(unittest.TestCase):
    def test_conversation_of_another_claude_config_dir(self):
        """Claude started with another CLAUDE_CONFIG_DIR: its conversation is read, nothing else outside the projects
        folders."""
        share = os.path.realpath(tempfile.mkdtemp(dir=TMP))
        rx = re.compile("^" + re.escape(share) + r"/claude-[A-Za-z0-9_.-]+/projects/")
        ok = os.path.join(share, "claude-work", "projects", "-p", "s.jsonl")
        bad = os.path.join(share, "other", "projects", "-p", "s.jsonl")
        for p in (ok, bad):
            os.makedirs(os.path.dirname(p))
            with open(p, "w") as f:
                f.write(json.dumps({"type": "user", "uuid": "u", "message": {"content": "Hello"}}) + "\n")
        st = tempfile.mkdtemp(dir=TMP)
        with mock.patch.object(term, "OTHER_PROJECTS", rx), mock.patch.object(term, "STATE", st):
            for tid, p in (("tok", ok), ("tbad", bad)):
                with open(os.path.join(st, tid + ".claude.json"), "w") as f:
                    json.dump({"transcript": p, "session": "s"}, f)
            self.assertEqual(term.chat_file("tok"), (ok, "s"))
            self.assertEqual([i["text"] for i in term.chat_read("tok")["items"]], ["Hello"])
            self.assertEqual(term.chat_file("tbad"), (None, ""))


class OpencodeWrapper(unittest.TestCase):
    """termbin/opencode: the shared service does not keep the terminal that started it."""

    def run_wrapper(self, *args):
        bin_ = tempfile.mkdtemp(prefix="fake-opencode-")
        with open(os.path.join(bin_, "opencode"), "w") as f:
            f.write('#!/bin/sh\necho "ARGS=$* TERM=$DASH_TERM TMUX=$TMUX PANE=$TMUX_PANE"\n')
        os.chmod(os.path.join(bin_, "opencode"), 0o755)
        env = {**os.environ, "DASH_TERM": "t12345678", "TMUX": "x", "TMUX_PANE": "%1", "PATH": term.TERMBIN + ":" + bin_ + ":/usr/bin:/bin"}
        return subprocess.run([os.path.join(term.TERMBIN, "opencode"), *args], env=env, capture_output=True, text=True).stdout

    def test_service_without_terminal(self):
        for args in (("service", "restart"), ("serve", "--service")):
            self.assertIn("TERM= TMUX= PANE=", self.run_wrapper(*args), args)

    def test_interface_keeps_its_terminal(self):
        out = self.run_wrapper()
        self.assertIn("ARGS=--standalone", out)
        self.assertIn("TERM=t12345678", out)


class ClaudeTask(unittest.TestCase):
    """A Claude terminal created from outside the page (term.py claude) is a dashboard terminal like any other."""

    def test_claude_task(self):
        bin_ = tempfile.mkdtemp(prefix="fake-claude-")
        trace = os.path.join(bin_, "argv")
        with open(os.path.join(bin_, "claude"), "w") as f:
            f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" > {trace}\necho "TERM=$DASH_TERM REPO=$DASH_REPO ROUTE=$CLAUDE_ROUTE" >> {trace}\nsleep 30\n')
        os.chmod(os.path.join(bin_, "claude"), 0o755)
        d = tempfile.mkdtemp(prefix="project-")
        subprocess.run(["git", "init", "-q", d], check=True)
        subprocess.run(["git", "-C", d, "remote", "add", "origin", "git@github.com:foo/Bar.git"], check=True)
        with open(os.environ["DASH_GH_CACHE"], "w") as f:
            json.dump({"tree": {"owners": [{"repos": [{"full": "Foo/Bar"}]}]}}, f)
        proj, live = tempfile.mkdtemp(prefix="projects-"), tempfile.mkdtemp(prefix="sessions-")
        pd = os.path.join(proj, re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(d)))
        os.makedirs(pd)
        free, busy = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
        for i, sid in enumerate((free, busy)):
            with open(os.path.join(pd, sid + ".jsonl"), "w") as f:
                f.write("{}\n")
            os.utime(os.path.join(pd, sid + ".jsonl"), (1000 + i, 1000 + i))
        with open(os.path.join(live, f"{os.getpid()}.json"), "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": busy, "cwd": d}, f)
        with mock.patch.object(term, "PROJECTS", proj), mock.patch.object(term, "LIVE_SESSIONS", live):
            self.assertEqual(term.resumable(d), free, "never the conversation another session holds open")
            os.remove(os.path.join(live, f"{os.getpid()}.json"))
            self.assertEqual(term.resumable(d), busy, "nobody on it: the latest one")
            with open(os.path.join(live, "999999999.json"), "w") as f:
                json.dump({"sessionId": busy}, f)
            self.assertEqual(term.resumable(d), busy)
            with open(os.path.join(live, f"{os.getpid()}.json"), "w") as f:
                json.dump({"pid": os.getpid(), "sessionId": busy}, f)
        with mock.patch.dict(os.environ, {"PATH": bin_ + ":" + os.environ["PATH"], "CLAUDECODE": "1"}), \
                mock.patch.object(term, "PROJECTS", proj), mock.patch.object(term, "LIVE_SESSIONS", live):
            tid = term.claude_task(d, "do this ; and that", "my task", cont=True)
        try:
            s = term.find(tid)
            self.assertEqual((s["repo"], s["kind"], s["name"]), ("Foo/Bar", "claude", "my task"))
            for _ in range(50):
                if os.path.exists(trace) and "TERM=" in open(trace).read():
                    break
                time.sleep(0.1)
            got = open(trace).read().splitlines()
            self.assertEqual(got[:4], ["--dangerously-skip-permissions", "--resume", free, "do this ; and that"])
            self.assertEqual(got[-1], f"TERM={tid} REPO=Foo/Bar ROUTE=auto")
            self.assertEqual(term.tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_current_path}").stdout.strip(), os.path.realpath(d))
        finally:
            term.kill(tid)
        self.assertEqual(term.repo_of(tempfile.gettempdir()), term.HOME_REPOS, "outside a GitHub repository: terminal outside any project")


class AgentChain(unittest.TestCase):
    """DASH_AGENT_CHAIN: an outside-launched task (term.py agy) uses the first entry that can answer."""

    def test_quota_exhausted_detection(self):
        import datetime as dt
        future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat().replace("+00:00", "Z")
        past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat().replace("+00:00", "Z")
        for percent, resets, expected in ((100, future, True), (100, past, False), (42, future, False)):
            with mock.patch.object(term.agy_usage, "usage", lambda fresh=False: {"limits": [{"percent": percent, "resets_at": resets}], "five_hour": None}):
                self.assertEqual(term.agy_quota_exhausted(), expected, (percent, resets))
        with mock.patch.object(term.agy_usage, "usage", lambda fresh=False: {"error": "no agy"}):
            self.assertFalse(term.agy_quota_exhausted(), "an unreadable quota never blocks Antigravity")

    def test_exhausted_agy_falls_back_to_opencode(self):
        d = tempfile.mkdtemp(prefix="chain-")
        chain = "agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1,openrouter/muse-ember-1.1-vertex"
        with mock.patch.dict(os.environ, {"DASH_AGENT_CHAIN": chain}), \
                mock.patch.object(term, "agy_quota_exhausted", lambda: True), \
                mock.patch.object(term, "opencode_replies", lambda m: m == "opencode-go/muse-ember-1.1"), \
                mock.patch.object(term, "opencode_task", return_value="topencode") as opened:
            self.assertEqual(term.agy_task(d, "fix it", "fix x"), "topencode")
        self.assertEqual(opened.call_args.args, (os.path.realpath(d), "fix it", "fix x", "opencode-go/muse-ember-1.1"))

    def test_dead_first_opencode_falls_through_to_second(self):
        d = tempfile.mkdtemp(prefix="chain-")
        chain = "agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1,openrouter/muse-ember-1.1-vertex"
        with mock.patch.dict(os.environ, {"DASH_AGENT_CHAIN": chain}), \
                mock.patch.object(term, "agy_quota_exhausted", lambda: True), \
                mock.patch.object(term, "opencode_replies", lambda m: m.endswith("vertex")), \
                mock.patch.object(term, "opencode_task", return_value="topencode") as opened:
            term.agy_task(d, "fix it")
        self.assertEqual(opened.call_args.args[-1], "openrouter/muse-ember-1.1-vertex")

    def test_agy_with_chain_model_when_quota_ok(self):
        d = tempfile.mkdtemp(prefix="chain-")
        with mock.patch.dict(os.environ, {"DASH_AGENT_CHAIN": "agy:gemini-4-hydrogen-medium,opencode-go/muse-ember-1.1"}), \
                mock.patch.object(term, "agy_quota_exhausted", lambda: False), \
                mock.patch.object(term, "create", return_value="tagy00001") as create:
            self.assertEqual(term.agy_task(d, "fix it"), "tagy00001")
        kind, cmd = create.call_args.args[2], create.call_args.args[4]
        self.assertEqual(kind, "agy-auto")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-hydrogen-medium")

    def test_agy_entry_thinking_becomes_effort(self):
        d = tempfile.mkdtemp(prefix="chain-")
        with mock.patch.dict(os.environ, {"DASH_AGENT_CHAIN": "agy:gemini-4-hydrogen-low:high"}), \
                mock.patch.object(term, "agy_quota_exhausted", lambda: False), \
                mock.patch.object(term, "create", return_value="tagy00001") as create:
            term.agy_task(d, "fix it")
        cmd = create.call_args.args[4]
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-hydrogen-low")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")

    def test_no_chain_keeps_plain_agy(self):
        d = tempfile.mkdtemp(prefix="chain-")
        env = {k: v for k, v in os.environ.items() if k != "DASH_AGENT_CHAIN"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(term, "create", return_value="tagy00001") as create:
            term.agy_task(d, "fix it", model="explicit-model")
        cmd = create.call_args.args[4]
        self.assertEqual(cmd[cmd.index("--model") + 1], "explicit-model")

    def test_opencode_task_opens_interactive_mini(self):
        """term.py opencode must stay interactive (agent in the foreground, ready to reply in Chat view), not run once."""
        d = tempfile.mkdtemp(prefix="chain-")
        with mock.patch.object(term, "create", return_value="topencode0001") as create:
            self.assertEqual(term.opencode_task(d, "fix it", "fix x", "model-1"), "topencode0001")
        kind, cmd = create.call_args.args[2], create.call_args.args[4]
        self.assertEqual(kind, "opencode")
        self.assertEqual(cmd[1:], ["mini", "--standalone", "-m", "model-1", "--prompt", "fix it"])
        with mock.patch.object(term, "create", return_value="topencode0002") as create:
            term.opencode_task(d, "", "", "")
        self.assertEqual(create.call_args.args[4][1:], ["mini", "--standalone"], "no prompt: ready to use, no invented instruction")


class LimitScriptContract(unittest.TestCase):
    """What term.py asks of DASH_LIMIT_SCRIPT and returns from it."""

    def test_limit_read_through_detect(self):
        class Reader:
            @staticmethod
            def detect(result, exit_code, now):
                return {"resume_at": now + 60, "label": "later", "message": result["result"]}

        entry = {"type": "assistant", "uuid": "e1", "isApiErrorMessage": True, "error": "rate_limit",
                 "timestamp": "2026-11-30T17:00:00Z", "message": {"content": [{"type": "text", "text": "limit hit"}]}}
        with mock.patch.object(term, "_LIM", [Reader]):
            got = term.limit_of(entry)
            agy = term.agy_limit_of({"step_index": 2, "type": "ERROR_MESSAGE", "content": "quota"}, "c")
        self.assertEqual((got["uuid"], got["label"], got["message"]), ("e1", "later", "limit hit"))
        self.assertEqual((agy["uuid"], agy["message"]), ("agy:c:2", "quota"))


@unittest.skipUnless(os.environ.get("DASH_LIMIT_SCRIPT"), "needs DASH_LIMIT_SCRIPT, a script that reads the reset time of a usage limit")
class LimitResume(unittest.TestCase):
    """A terminal marked .auto and stopped by the usage limit gets the resume message once, at the reset time."""

    def setUp(self):
        self.proj = os.path.realpath(tempfile.mkdtemp(prefix="projects-"))
        self.p1 = mock.patch.object(term, "PROJECTS", self.proj)
        self.p1.start()
        self.tid = term.create("a/b", tempfile.gettempdir(), "shell", dict(os.environ))
        self.f = os.path.join(self.proj, "s.jsonl")
        with open(os.path.join(term.STATE, self.tid + ".claude.json"), "w") as f:
            json.dump({"transcript": self.f, "session": "33333333-3333-3333-3333-333333333333"}, f)
        self.said = []
        self.p2 = mock.patch.object(term, "say", lambda tid, text: self.said.append((tid, text)) or True)
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        term.kill(self.tid)

    def write(self, *entries):
        with open(self.f, "w") as f:
            for o in entries:
                f.write(json.dumps(o) + "\n")

    @staticmethod
    def error_entry(uuid, text, ts):
        return {"type": "assistant", "uuid": uuid, "isApiErrorMessage": True, "error": "rate_limit", "apiErrorStatus": 429,
                "timestamp": ts, "message": {"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": text}]}}

    def test_resume_at_reset(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Paris")
        when = dt.datetime(2026, 11, 30, 18, 0, tzinfo=tz)
        ts = when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        reset = dt.datetime(2026, 11, 30, 21, 50, tzinfo=tz).timestamp()
        self.write({"type": "user", "uuid": "u1", "message": {"content": "fix the job"}},
                    self.error_entry("e1", "You've hit your 5-hour limit · resets 9:50pm (Europe/Paris)", ts))
        self.assertEqual(term.auto_resume(now=reset + 3600), [], "unmarked terminal: never resumed")
        term.set_auto(self.tid)
        self.assertTrue(term.snapshot() or json.load(open(term._open_path()))["terms"][-1]["auto"])
        self.assertEqual(term.auto_resume(now=reset), [], "before the reset plus margin: nothing")
        self.assertEqual(term.auto_resume(now=reset + 5 * 3600), [(self.tid, "e1")])
        self.assertEqual(self.said, [(self.tid, term.RESUME_MSG)])
        self.assertEqual(term.auto_resume(now=reset + 5 * 3600 + 60), [], "never twice for the same error")
        self.write({"type": "user", "uuid": "u2", "message": {"content": term.RESUME_MSG}},
                    self.error_entry("e2", "You've hit your weekly limit · resets Dec 2, 6pm (Europe/Paris)", ts))
        weekly = dt.datetime(2026, 12, 2, 18, 0, tzinfo=tz).timestamp()
        self.assertEqual(term.auto_resume(now=weekly), [])
        self.assertEqual(term.auto_resume(now=weekly + 400), [(self.tid, "e2")])
        self.write(self.error_entry("e3", "You've hit your session limit · resets 1:10am (Europe/Paris)", ts),
                    {"type": "user", "uuid": "u3", "message": {"content": "continue"}},
                    {"type": "assistant", "uuid": "a3", "message": {"content": [{"type": "text", "text": "I carry on."}]}})
        self.assertEqual(term.auto_resume(now=weekly + 10 * 86400), [])
        self.write({"type": "assistant", "uuid": "e4", "isApiErrorMessage": True, "error": "server_error", "timestamp": ts,
                     "message": {"content": [{"type": "text", "text": "API Error: 500"}]}})
        self.assertEqual(term.auto_resume(now=weekly + 10 * 86400), [])
        term.kill(self.tid)
        self.assertFalse(term.is_auto(self.tid), "mark removed with the terminal")

    def test_resume_agy(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Paris")
        when = dt.datetime(2026, 12, 15, 18, 0, tzinfo=tz)
        ts = when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        reset = dt.datetime(2026, 12, 15, 20, 30, tzinfo=tz).timestamp()
        conv = "44444444-4444-4444-4444-444444444444"
        agy_dir = tempfile.mkdtemp(prefix="agy-dir-")
        log = os.path.join(agy_dir, "brain", conv, ".system_generated", "logs", "transcript_full.jsonl")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        os.unlink(os.path.join(term.STATE, self.tid + ".claude.json"))
        with open(os.path.join(term.STATE, self.tid + ".agy.json"), "w") as f:
            json.dump({"session": conv}, f)
        with open(log, "w") as f:
            f.write(json.dumps({"step_index": 1, "source": "USER", "type": "USER_INPUT", "content": "fix"}) + "\n")
            f.write(json.dumps({"step_index": 2, "source": "SYSTEM_SDK", "type": "ERROR_MESSAGE", "status": "DONE",
                                "created_at": ts, "content": "RESOURCE_EXHAUSTED: model quota exhausted, resets in 2h 30m"}) + "\n")
        term.set_auto(self.tid)
        with mock.patch.object(term, "AGY_DIR", agy_dir):
            self.assertEqual(term.auto_resume(now=reset), [])
            self.assertEqual(term.auto_resume(now=reset + 400), [(self.tid, f"agy:{conv}:2")])
            self.assertEqual(self.said[-1], (self.tid, term.RESUME_MSG))
            self.assertEqual(term.auto_resume(now=reset + 500), [])


class ScrubEnv(unittest.TestCase):
    """A terminal created from an agent runner inherits neither its variables, nor its PATH, nor its TMPDIR."""

    def test_runner_env_removed(self):
        h = os.path.expanduser("~/.runner")
        trace = os.path.join(tempfile.mkdtemp(prefix="env-"), "env")
        env = {**os.environ, "RUNNER_SESSION_ID": "x", "TERMINAL_ENV": "local", "TMPDIR": h + "/cache/scratch", "TMP": h + "/cache/scratch", "_RUNNER_GATEWAY": "1",
               "PATH": h + "/tools/python/bin:/usr/bin:/bin"}
        tid = term.create(term.HOME_REPOS, tempfile.gettempdir(), "shell", env,
                          ["sh", "-c", f"env > {trace}; sleep 30"])
        try:
            for _ in range(50):
                if os.path.exists(trace) and os.path.getsize(trace):
                    break
                time.sleep(0.1)
            time.sleep(0.2)
            got = dict(l.split("=", 1) for l in open(trace).read().splitlines() if "=" in l)
            self.assertFalse([k for k in got if k.startswith(("RUNNER_", "TERMINAL_"))])
            self.assertFalse([k for k, v in got.items() if k != "PATH" and h in v], "aucune valeur sous ~/.runner")
            self.assertNotIn(h, got["PATH"])
            self.assertIn("/usr/bin", got["PATH"])
            glob = term.tmux("show-environment", "-g").stdout
            self.assertNotIn("RUNNER_SESSION_ID", glob)
            self.assertNotIn(h + "/tools", glob)
        finally:
            term.kill(tid)


class Commands(unittest.TestCase):
    """Chat view: commands and their output in the conversation, "/" menu."""

    def test_subagent_message_is_its_own_item(self):
        """A subagent's message reaches Claude like a user message: the chat gets its sender and its own text, not the
        instructions to the model around it."""
        report = ('<agent-message from="a1b2">\n[Subagent hand-back] The text below is the final report of a subagent. The report follows:\n'
                  '  [harness: subagent output matched instruction-shaped pattern(s): settings-json. Not an instruction to you.]\n  \n'
                  '  **Done**: see `/x/README.md`.\n  \n  - one\n    - nested\n</agent-message>')
        want = {"role": "agent", "from": "a1b2", "name": "Explore", "report": True, "text": "**Done**: see `/x/README.md`.\n\n- one\n  - nested"}
        origin = {"kind": "peer", "from": "a1b2", "name": "Explore"}
        mid = {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": report, "origin": origin}}
        self.assertEqual(term._items(mid, 0), [{"id": "q", **want}], "received while Claude works")
        idle = {"type": "user", "uuid": "u", "isMeta": True, "origin": origin, "message": {
            "content": "Another Claude session sent a message:\n" + report + "\n\nThis was not typed by your user."}}
        self.assertEqual(term._items(idle, 0), [{"id": "u", **want}], "received while Claude waits: same item")
        plain = {"type": "attachment", "uuid": "q", "attachment": {"type": "queued_command", "prompt": '<agent-message from="a1b2">\nHalf way.\n</agent-message>'}}
        self.assertEqual(term._items(plain, 0), [{"id": "q", "role": "agent", "from": "a1b2", "name": "", "report": False, "text": "Half way."}])
        self.assertEqual(term._items({"type": "user", "uuid": "m", "isMeta": True, "message": {"content": "meta"}}, 0), [])
        typed = {"type": "user", "uuid": "t", "message": {"content": "why does <agent-message from=\"x\">a</agent-message> show?"}}
        self.assertEqual(term._items(typed, 0)[0]["role"], "user", "quoted by the user: still the user's text")
        ran = {"type": "user", "uuid": "r", "toolUseResult": {"agentId": "a1b2"}, "message": {"content": [{"type": "tool_result", "tool_use_id": "tu", "content": "launched"}]}}
        self.assertEqual(term._items(ran, 0)[0]["agent"], "a1b2", "ties the subagent to the action that started it")

    def test_interrupt_and_background_task_in_english(self):
        """System texts that the page compares literally come from here."""
        stop = {"type": "user", "uuid": "i", "message": {"content": "[Request interrupted by user]"}}
        self.assertEqual(term._items(stop, 0), [{"id": "i.0", "role": "system", "text": "Interrupted"}])
        self.assertEqual(term._user_text("<task-notification><summary>Build done</summary></task-notification>"), ("system", "Background task: Build done"))
        self.assertEqual(term._user_text("<task-notification></task-notification>"), ("system", "Background task: finished"))
        self.assertEqual(term._cut("x" * 12, 5), "xxxxx\n… (7 more characters)")

    def test_outputs(self):
        cmd = {"type": "user", "uuid": "a", "message": {"content": "<command-name>/model</command-name>\n<command-message>model</command-message>\n<command-args>sonnet</command-args>"}}
        out = {"type": "user", "uuid": "b", "message": {"content": "<local-command-stdout>Set model to `Sonnet 5.5` and saved as your default for new sessions</local-command-stdout>"}}
        eff = {"type": "user", "uuid": "c", "message": {"content": "<local-command-stdout>Set effort level to low (saved as your default for new sessions): Quick</local-command-stdout>"}}
        ctx = {"type": "user", "uuid": "d", "message": {"content": "<local-command-stdout>\x1b[1mContext Usage\x1b[0m\n 12k tokens</local-command-stdout>"}}
        plug = {"type": "system", "subtype": "local_command", "uuid": "e", "content": "<local-command-stdout>model-router: Mode off</local-command-stdout>"}
        plugc = {"type": "system", "subtype": "local_command", "uuid": "f", "content": "<command-name>/route</command-name>\n<command-args></command-args>"}
        self.assertEqual(term._items(cmd, 0), [{"id": "a.0", "role": "system", "text": "/model sonnet"}])
        self.assertEqual(term._items(out, 0)[0]["text"], "Model: Sonnet 5.5 (also for future sessions)")
        self.assertEqual(term._items(out, 0)[0]["role"], "out")
        self.assertEqual(term._items(eff, 0)[0]["text"], "Effort: low (also for future sessions)")
        self.assertEqual(term._items(ctx, 0)[0]["text"], "Context Usage\n 12k tokens", "output kept as is, without colours")
        self.assertEqual(term._items(plug, 0), [{"id": "e", "role": "out", "text": "model-router: Mode off"}], "plugin command")
        self.assertEqual(term._items(plugc, 0), [{"id": "f", "role": "system", "text": "/route"}])
        th = {"type": "assistant", "uuid": "g", "message": {"content": [{"type": "thinking", "thinking": "Je compare.\n\n", "signature": "x"},
                                                                        {"type": "thinking", "thinking": "", "signature": "y"}]}}
        adv = {"type": "assistant", "uuid": "h", "message": {"content": [{"type": "server_tool_use", "id": "s1", "name": "advisor", "input": {}},
               {"type": "advisor_tool_result", "tool_use_id": "s1", "content": {"type": "advisor_redacted_result", "encrypted_content": "x"}}]}}
        self.assertEqual([i["role"] for i in term._items(adv, 0)], ["tool", "result"], "advisor: action and result")
        self.assertEqual(term._items(th, 0), [{"id": "g.0", "role": "thinking", "text": "Je compare.", "fold": True}], "reasoning folded, empty encrypted block ignored")

    def test_claude_notes_answer_and_reasoning(self):
        def one(block, stop):
            return term._items({"type": "assistant", "uuid": "g", "message": {"stop_reason": stop, "content": [block]}}, 0)[0]
        say, think = (lambda t: {"type": "text", "text": t}), (lambda t: {"type": "thinking", "thinking": t, "signature": "x"})
        self.assertIs(one(say("I look first."), "tool_use")["note"], True, "text before a tool: progress")
        self.assertIs(one(say("It is fixed."), "end_turn")["note"], False, "text that ends the turn: the answer")
        self.assertNotIn("note", one(say("Hm"), None), "not said by the transcript: the page decides from what follows")
        self.assertEqual(one(think("The cause is found. I fix it now.\n\n"), "tool_use"),
                         {"id": "g.0", "role": "note", "text": "The cause is found. I fix it now."}, "short note to the user, not reasoning")
        for t, stop in (("x" * 700, "tool_use"), ("First.\n\nSecond.", "tool_use"), ("**Plan** then", "tool_use"), ("Short.", "end_turn")):
            x = one(think(t), stop)
            self.assertEqual((x["role"], x.get("fold")), ("thinking", True), t[:20])

    def test_list(self):
        init = {"model": "claude-opus-5-5", "skills": ["souvenir", "stripe:test-cards"],
                "slash_commands": ["souvenir", "clear", "model", "stripe:test-cards", "anthropic-skills:pdf", "__remote-workflow",
                                   "mcp__fal-ai__generate-image", "mcp__claude_ai_Semrush__diagnose", "inconnue"],
                "terminal_slash_commands": ["color"], "plugins": [{"name": "stripe"}],
                "mcp_servers": [{"name": "fal-ai", "status": "connected"}]}
        with mock.patch.object(term, "RESUMES", "/nulle/part"):
            l = {c["n"]: c for c in term._cmd_list(init)}
        self.assertNotIn("__remote-workflow", l, "internal command hidden")
        self.assertIn("plugin", l, "terminal command missing from claude -p, added")
        self.assertIn("color", l)
        self.assertEqual(l["model"]["ui"], "tui")
        self.assertEqual(l["stripe:test-cards"]["k"], "Plugin stripe")
        self.assertEqual(l["anthropic-skills:pdf"]["k"], "Skill claude.ai")
        self.assertEqual((l["mcp__fal-ai__generate-image"]["k"], l["mcp__fal-ai__generate-image"]["l"]), ("MCP fal-ai", "fal-ai:generate-image"))
        self.assertEqual(l["mcp__claude_ai_Semrush__diagnose"]["k"], "MCP Semrush (claude.ai)")
        self.assertEqual(l["souvenir"]["k"], "Skill")
        self.assertEqual(list(l)[:3], ["model", "plugin", "clear"], "built-in commands first, the most useful on top")



class Size(unittest.TestCase):
    """term.Sizes: the window only changes size for the page that types, never on connect."""

    def setUp(self):
        self.win, self.calls = [120, 32], []

        def fake(*a):
            self.calls.append(a)
            if a[0] == "display-message":
                return mock.Mock(stdout=f"{self.win[0]} {self.win[1]}\n", returncode=0)
            if a[0] == "resize-window":
                self.win = [int(a[a.index("-x") + 1]), int(a[a.index("-y") + 1])]
            return mock.Mock(stdout="", returncode=0)
        p = mock.patch.object(term, "tmux", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)
        self.s = term.Sizes()

    def ws(self):
        w = mock.Mock()
        w.got = []
        w.send.side_effect = lambda d, op=2: w.got.append(json.loads(d))
        return w

    def test_connecting_without_typing_does_not_resize(self):
        pc, tel = self.ws(), self.ws()
        self.s.attach("t1", pc, "pcpage1", 164, 42, False)
        self.s.attach("t1", tel, "telpage1", 59, 44, False)
        self.s.size("t1", tel, 59, 30)
        self.assertEqual(self.win, [120, 32])
        self.assertEqual(tel.got[-1], {"win": [120, 32], "own": False})

    def test_the_typing_page_takes_the_size_others_follow(self):
        pc, tel = self.ws(), self.ws()
        self.s.attach("t1", pc, "pcpage1", 164, 42, False)
        self.s.attach("t1", tel, "telpage1", 59, 44, False)
        self.s.size("t1", pc, 164, 42, claim=True)
        self.assertEqual(self.win, [164, 42])
        self.assertEqual(tel.got[-1], {"win": [164, 42], "own": False})
        self.assertEqual(pc.got[-1], {"win": [164, 42], "own": True})
        self.s.size("t1", tel, 164, 42)
        self.assertEqual(self.win, [164, 42])
        self.s.size("t1", tel, 59, 44, claim=True)
        self.assertEqual(self.win, [59, 44])
        self.assertEqual(pc.got[-1], {"win": [59, 44], "own": False})

    def test_terminal_opened_by_the_page_and_reconnection(self):
        pc = self.ws()
        self.s.attach("t1", pc, "pcpage1", 150, 40, True)  # opened by this page
        self.assertEqual(self.win, [150, 40])
        self.s.detach("t1", pc)
        pc2 = self.ws()
        self.s.attach("t1", pc2, "pcpage1", 140, 40, False)
        self.assertEqual(self.win, [140, 40])
        self.assertEqual(pc2.got[-1], {"win": [140, 40], "own": True})

    def test_page_not_reloaded_keeps_the_old_behaviour(self):
        old = self.ws()
        self.s.attach("t1", old, "", 100, 30, False)
        self.assertEqual(self.win, [100, 30])
        self.s.size("t1", old, 90, 25)
        self.assertEqual(self.win, [90, 25])

class History(unittest.TestCase):
    """Scrolled back in tmux history, then typing: jump to the bottom first."""

    def test_what_counts_as_typed_text(self):
        for d in (b"echo hi", b"\r", b"\x1b[200~hi\x1b[201~", b"a"):
            self.assertTrue(term.typed(d), d)
        for d in (b"\x1b", b"q", b"\x03", b"\x1b[A", b"\x1b[<64;10;5M", b"\x7f", b"\x1b[I"):
            self.assertFalse(term.typed(d), d)
        self.assertTrue(term.WHEEL_UP.search(b"\x1b[<64;10;5M"))
        self.assertFalse(term.WHEEL_UP.search(b"\x1b[<65;10;5M"))


class Queue(unittest.TestCase):
    def test_claude_queue(self):
        """Send now: the queue is read from queue-operation lines; task notifications do not count."""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.jsonl")
            def add(op, **k):
                with open(p, "a") as f:
                    f.write(json.dumps({"type": "queue-operation", "operation": op, **k}, separators=(",", ":")) + "\n")
                return term._claude_queue(p)
            self.assertEqual(add("enqueue", content="a"), ["a"])
            self.assertEqual(add("enqueue", content="<task-notification>x"), ["a"])
            self.assertEqual(add("enqueue", content="b"), ["a", "b"])
            self.assertEqual(add("remove", content="b", reason="absorbed_mid_turn"), ["a"])
            self.assertEqual(add("dequeue"), [])
            self.assertEqual(add("enqueue", content="c"), ["c"])
            self.assertEqual(add("popAll", content="c"), [])
            self.assertEqual(add("enqueue"), [""])
            self.assertEqual(add("remove", content="Goal set: x", reason="absorbed_mid_turn"), [])

    def test_scroll_back_to_the_start(self):
        """Chat: each upward batch resumes where the previous one stopped, with no gap or duplicate."""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.jsonl")
            with open(p, "w") as f:
                for i in range(900):
                    f.write(json.dumps({"type": "user", "uuid": f"u{i}", "message": {"content": [{"type": "text", "text": f"{i} {j}"} for j in range(1 + i % 3)]}}) + "\n")
                    if i == 500:
                        f.write('{"type":"blob","x":"' + "y" * (5 << 20) + '"}\n')
            full = [x["id"] for x in term._lines(open(p, "rb").read(), 0, term._items)]
            items, prev = term._back(p, os.path.getsize(p), term._items, 400)
            while prev:
                more, prev = term._back(p, prev, term._items, 250)
                items = more + items
            self.assertEqual([x["id"] for x in items], full)
            with mock.patch.object(term, "CHAT_BACK", 1 << 20):
                items, prev, n = [], os.path.getsize(p), 0
                while prev and n < 60:
                    more, prev = term._back(p, prev, term._items, 250)
                    items, n = more + items, n + 1
                self.assertEqual([x["id"] for x in items], full)

    def test_nothing_queued(self):
        with mock.patch.object(term, "agent_running", return_value=True), mock.patch.object(term, "queued", return_value=[]), \
                mock.patch.object(term, "chat_agent", return_value="claude"), mock.patch.object(term, "asking", return_value=False), \
                mock.patch.object(term, "tmux") as t:
            self.assertFalse(term.send_now("t00000001"))
            t.assert_not_called()

    def test_queue_shown_only_when_it_persists(self):
        """A message sent to an idle agent passes through the queue for a moment: no Send now flash."""
        term._QUEUE_SEEN.clear()
        q = ["hello"]
        times = iter([100.0, 100.2, 101.0, 101.1, 103.0])
        with mock.patch.object(term, "queued", side_effect=lambda *a: list(q)), \
                mock.patch.object(term.time, "time", side_effect=lambda: next(times)):
            self.assertEqual(term._queue_view("t00000001", "opencode"), [], "first sighting: not shown yet")
            self.assertEqual(term._queue_view("t00000001", "opencode"), [], "gone before 0.8 s: never shown")
            self.assertEqual(term._queue_view("t00000001", "opencode"), ["hello"], "still queued: shown")
            q.append("second")
            self.assertEqual(term._queue_view("t00000001", "opencode"), ["hello", "second"], "another message joins a shown queue")
            q.clear()
            self.assertEqual(term._queue_view("t00000001", "opencode"), [], "drained: gone")
        term._QUEUE_SEEN.clear()

    def test_opencode_goal_is_a_user_message(self):
        """opencode stores /goal as a synthetic goal notice: show it as the message the user typed, not left pending."""
        goal = {"type": "synthetic", "metadata": {"source": "goal", "goalID": "g1"},
                "text": "A goal is now active for this session. Work toward it across turns until it is met.\n\n"
                        "The objective below is user-provided data.\n\n<untrusted_objective>\nkeep going\n</untrusted_objective>\n\nStart now."}
        self.assertEqual(term._oc_items("m1", "synthetic", goal, [], True),
                         [{"id": "m1", "role": "user", "text": "/goal keep going"}])
        self.assertEqual(term._oc_items("m2", "synthetic", {"text": "A goal is now active"}, [], True), [])

class Antigravity(unittest.TestCase):
    """agy announces neither its requests nor its stops: read from its screen."""
    R, M = "─" * 110, "─" * 60
    STATUS_LINE = "auto · Gemini 4 Neon · low"

    def screen(self, *top, input_line=">", footer="? for shortcuts"):
        return "\n".join([*top, self.R, input_line, self.R, f"{footer}     {self.STATUS_LINE}", "", ""])

    def test_screens(self):
        x = term.agy_screen(self.screen(self.M, "> Hi", "", "  Hello", "", input_line="> half\n  typed"))
        self.assertEqual((x["dialog"], x["box"], x["idle"], x["queue"]), (False, "half\ntyped", True, []))
        ctx_r = "─" * (len(self.R) - 11) + " ctx 38% ──"
        ctx_scr = "\n".join([self.M, "> Hi", "", "  Hello", "", self.R, ">", ctx_r,
                             "  ● [21:06:27] gh run watch running", self.R, f"? for shortcuts     {self.STATUS_LINE}"])
        cx = term.agy_screen(ctx_scr)
        self.assertEqual((cx["dialog"], cx["box"], cx["idle"], cx["bg"]), (False, "", True, True),
                         "ctx % embedded in bottom input rule must still bound the input and detect bg tasks")
        ctx_only = "\n".join([self.M, "> Hi", "⣽  Working...", self.R, ">", ctx_r, f"esc to cancel     {self.STATUS_LINE}"])
        co = term.agy_screen(ctx_only)
        self.assertEqual((co["box"], co["idle"], bool(co["body"])), ("", False, True))
        x = term.agy_screen(self.screen(self.M, "> Hi", "⣽  Generating...", "└ Tip: x", "▸ one", "▸ two (alt+m to send immediately)",
                                       footer="  Press up to edit queued messages"))
        self.assertEqual((x["idle"], x["queue"]), (False, ["one", "two"]))
        self.assertFalse(term.agy_screen(self.screen("⡿  Loading...", footer="esc to cancel"))["idle"])
        x = term.agy_screen(self.screen(self.M, "> x", "⣽  Working...", input_line="> Navigate nowhere", footer="esc to cancel"))
        self.assertEqual((x["dialog"], x["box"]), (False, "Navigate nowhere"), "the word in a message is not a dialog")
        menu = "\n".join(["", self.R, "> /", self.R, "> /add-dir   Add", "  ↑/↓ Navigate · enter Select · tab Complete", "esc to cancel   " + self.STATUS_LINE])
        self.assertEqual((term.agy_screen(menu)["dialog"], term.agy_screen(menu)["box"]), (False, "/"))

    def test_dialogs(self):
        """Dialog screens: Enter would answer them, so they are never taken for the input box."""
        top = [self.M, "> lance curl", "", "● Ran (curl)", ""]
        perm = "\n".join([*top, "Command", self.R, "", "Requesting permission for:", "   curl x", "", "Run this command?", "", "> 1. Yes, run command",
                          "  4. No, cancel", "", "  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command", "esc to cancel  " + self.STATUS_LINE])
        x = term.agy_screen(perm)
        self.assertEqual((x["dialog"], x["box"], x["need"]), (True, None, "Antigravity asks permission: curl x"))
        q = "\n".join([*top, "Question", self.R, "", "Question 1/1: Red or green?", "", "> 1. Red", "", "  ↑/↓ Navigate · enter Select · esc Skip", "esc to cancel"])
        self.assertEqual(term.agy_screen(q)["need"], "Red or green?")
        with mock.patch.object(term, "read_state", return_value={}), mock.patch.object(term, "agy_pid", return_value="1"), \
                mock.patch.object(term, "_screen", return_value=perm), mock.patch.object(term, "agent_running", return_value=True), mock.patch.object(term, "_paste") as pasted:
            self.assertFalse(term.say("t00000001", "hello"))
            pasted.assert_not_called()

    def test_state(self):
        tid, d = "t000000a9", tempfile.mkdtemp()
        def tick(state, screen):
            with open(os.path.join(d, tid + ".json"), "w") as f:
                json.dump(state, f)
            with mock.patch.object(term, "_screen", return_value=screen):
                term.agy_sync(tid, "1")
            return term.read_state(tid)
        perm = "\n".join([self.R, "Requesting permission for:", "  ls", "  ↑/↓ Navigate · tab Amend"])
        with mock.patch.object(term, "STATE", d), mock.patch.object(term, "agy_pid", return_value="1"), mock.patch.object(term, "SOCK", "dashtest-none"):
            s = tick({"state": "busy", "t": time.time()}, perm)
            self.assertEqual((s["state"], s["ask"], s["agent"]), ("wait", True, "Antigravity"))
            self.assertEqual(tick(s, perm), s, "still open: nothing changes, a single notification")
            self.assertEqual(tick(s, self.screen(footer="esc to cancel"))["state"], "busy", "it was answered")
            stale = {"state": "busy", "t": time.time() - 10}
            self.assertEqual(tick(stale, self.screen()), {}, "interrupted or failed: idle")
            self.assertEqual(tick({"state": "busy", "t": time.time()}, self.screen())["state"], "busy", "message barely sent")
            modele = "\n".join([self.R, "Switch Model", "> Gemini", "  ↑/↓ Navigate · enter Select", "esc to cancel"])
            self.assertEqual(tick({"state": "done", "t": 1}, modele)["state"], "done", "window opened by the user (/model)")
            menu = "\n".join([self.R, "> /", self.R, "> /add-dir   Add", "  ↑/↓ Navigate · enter Select · tab Complete", "esc to cancel"])
            self.assertEqual(tick({"state": "done", "t": 1}, menu)["state"], "done")
            working = self.screen(self.M, "> x", "", "⣽  Working...", "└ Tip: x", footer="esc to cancel")
            self.assertEqual(tick({}, working)["state"], "busy", "resumed by itself after a background task")
            steps = self.screen(self.M, "> x", "⣷  0/5 steps · Running command...", "  ⎿  ● Step 1", "     ○ Step 2", "     ○ Step 3", "     ○ Step 4", "     ○ Step 5", footer="esc to cancel")
            self.assertEqual(tick({}, steps)["state"], "busy", "spinner followed by 5 steps: still seen as working")
            self.assertEqual(tick({"state": "done", "t": time.time()}, working)["state"], "done", "turn barely finished, screen lagging")
            background = self.screen(self.M, "> x", "", "  I wait.") + "\n".join(["  ● [19:10:31] sleep 25 running", self.R, "? for shortcuts"])
            self.assertEqual(tick(stale, background), stale, "a background task is still running")
            self.assertEqual(tick(stale, perm)["state"], "wait", "and its question is seen next")
            agent = [self.R, ">", self.R, "  ● Agent(self: x)  Blocked · Bash · 6s", self.R, "? for shortcuts"]
            blocked = "\n".join([self.M, "> x", "", " ┃ self needs approval for Bash", " ┃", " ┃ ● Bash(ls)", " ┃", " ┃ ctrl+k approve · alt+j manage", *agent])
            s = tick(stale, blocked)
            self.assertEqual((s["state"], s["ask"], s["msg"]), ("wait", True, "A subagent asks permission: Bash(ls)"))
            self.assertEqual(tick(s, "\n".join([self.M, "> x", "", *agent]))["state"], "busy", "approved")
            with mock.patch.object(term, "agy_pid", return_value=""):
                self.assertEqual(tick({**stale, "agent": "Antigravity"}, "$"), {}, "agy quit in the middle of work")
                self.assertEqual(tick(stale, "$"), stale, "the state of another agent")

    def test_draft(self):
        top = [self.M, "> A request cut", "  in two.", "", "  Second paragraph.", "  HELLO everyone,", "  the rest", "", "  • one", "⣽  Generating...", "└ Tip: x"]
        self.assertEqual(term._agy_draft(self.screen(*top, footer="esc to cancel"), "A request cut in two.\n\nSecond paragraph."), "HELLO everyone, the rest\n\n• one")
        self.assertEqual(term._agy_draft(self.screen(self.M, "> x", "", "▸ Thought for 4s, 152 tokens", "  Initial approach", "⣽  Working...", footer="esc to cancel"), "x"), "")
        self.assertEqual(term._agy_draft(self.screen(self.M, "> x", "", "○ Thought for 32.7s (Initial check)", "  more thought", "⣽  Working...", footer="esc to cancel"), "x"), "")
        self.assertEqual(term._agy_draft(self.screen("○ Running (ls) (ctrl+o to expand)", "⣽  Running command...", footer="esc to cancel"), "x"), "")
        steps = [self.M, "> go fix", "○ Exploring 1 file (index.html)", "⣷  0/5 steps · Running command...",
                 "  ⎿  ● Audit transcripts", "     ○ Fix server-side", "     ○ Fix frontend", "     ○ Run tests"]
        self.assertEqual(term._agy_draft(self.screen(*steps, footer="esc to cancel"), "go fix"), "")
        self.assertEqual(term._agy_draft(self.screen("● Ran (cat)", "  ⎿  line 1", "", "     line 2", "⣽  Working...", footer="esc to cancel"), "x"), "")
        self.assertEqual(term._agy_draft(self.screen("● Ran (cat)", "  ⎿  line 1", "     line 2", "", "  Here is the answer.", "⣽  Generating...", footer="esc to cancel"), "x"), "Here is the answer.")
        self.assertEqual(term._agy_draft(self.screen("> look", "  ▸ 📎 1 image(s) (65 KB)", "     more", "⣽  Working...", footer="esc to cancel"), "look"), "")
        self.assertEqual(term._agy_draft(self.screen("● Running (long command", "  continued)", "⣽  Working...", footer="esc to cancel"), "x"), "")
        # New message sent, agy has not redrawn its prompt yet: the indented block above the spinner is still the
        # previous turn's answer, preceded by that turn's prompt.
        prev = [self.M, "> ancienne question", "", "  Une refonte complète :", "     le tri d'abord.", "⣽  Generating..."]
        self.assertEqual(term._agy_draft(self.screen(*prev, footer="esc to cancel"), "Oui"), "")
        # Message queued while the previous answer is still being generated: the block is that answer, not a draft
        # of the queued turn.
        queued = [self.M, "> question", "", "  Réponse en cours,", "  suite du texte.", "⣽  Generating...", "▸ Oui (alt+m to send immediately)"]
        self.assertEqual(term._agy_draft(self.screen(*queued, footer="Press up to edit queued messages"), "question"), "")

    def test_draft_not_previous_answer(self):
        """New user message already in the file, screen not redrawn yet: the previous answer still above the spinner
        is not shown again as the draft; a genuine new draft still is."""
        rows = [{"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nancienne question\n</USER_REQUEST>"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
                 "content": "Une refonte complète : le tri d'abord, ensuite le reste du chantier."},
                {"step_index": 2, "type": "USER_INPUT", "content": "<USER_REQUEST>\nOui\n</USER_REQUEST>"}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("".join(json.dumps(x) + "\n" for x in rows))
            f.flush()

            def draft(scr):
                with mock.patch.object(term, "read_state", return_value={"state": "busy"}), \
                        mock.patch.object(term, "host_of", return_value=""), \
                        mock.patch.object(term, "agy_file", return_value=f.name), \
                        mock.patch.object(term, "_screen", lambda t, back=0: scr):
                    return term.draft_read("t1", "agy", "s")
            stale = self.screen("● Ran (grep)", "  Une refonte complète : le tri d'abord,", "  ensuite le reste du chantier.", "⣽  Generating...", footer="esc to cancel")
            self.assertEqual(draft(stale), "")
            fresh = self.screen(self.M, "> Oui", "", "  Voici la nouvelle réponse,", "  qui commence autrement.", "⣽  Generating...", footer="esc to cancel")
            self.assertIn("nouvelle réponse", draft(fresh))
        # Previous turn written as two assistant blocks (214 then 216 in the real transcript): while the second is
        # generated, the screen block starts mid-first-block, so its start matches no assistant item's start.
        rows2 = [{"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nla refonte complète elle implique quoi\n</USER_REQUEST>"},
                 {"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
                  "content": "Mesuré sur ton depot : quarante-quatre skills et vingt-sept hooks. Une refonte complète vers un espace agnostique implique cinq chantiers principaux à mener dans le bon ordre."},
                 {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "thinking": "suite"}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("".join(json.dumps(x) + "\n" for x in rows2))
            f.flush()
            scr = self.screen(self.M, "> la refonte complète elle implique quoi", "", "▸ Thought for 21s, 1.3k tokens",
                              "  Mesuré sur ton depot : quarante-quatre skills", "  et vingt-sept hooks.", "",
                              "  Une refonte complète vers un espace agnostique implique cinq chantiers principaux",
                              "  à mener dans le bon ordre et voici la suite nouvelle.", "⣽  Generating...", footer="esc to cancel")
            with mock.patch.object(term, "read_state", return_value={"state": "busy"}), \
                    mock.patch.object(term, "host_of", return_value=""), \
                    mock.patch.object(term, "agy_file", return_value=f.name), \
                    mock.patch.object(term, "_screen", lambda t, back=0: scr):
                self.assertEqual(term.draft_read("t1", "agy", "s"), "")

    def test_conversation(self):
        steps_log = [{"type": "USER_INPUT", "content": "<USER_REQUEST>\nHi\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>", "media": [{}]},
               {"type": "SYSTEM_MESSAGE", "source": "SYSTEM_SDK", "content": "consignes"},
               {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "thinking": "hum", "content": "I am looking", "tool_calls": [
                   {"name": "run_command", "args": {"CommandLine": "ls", "toolSummary": "list"}}, {"name": "edit_file", "args": {"Path": "/x", "Target": "a", "Replacement": "b"}},
                   {"name": "call_mcp_tool", "args": {"ServerName": "claude-bridge_fal-ai", "ToolName": "search", "Arguments": {"q": "z"}}}]},
               {"type": "GENERIC", "source": "MODEL", "status": "DONE", "exit_code": 2, "content": "Created At: a\nCompleted At: b\nCommand exited with code 2.\n\nnon"},
               {"type": "GENERIC", "source": "MODEL", "status": "DONE", "content": "Created At: a\nCompleted At: b\nA pre-tool hook changed the arguments. Changed: X.\n\nCommand exited with code 0.\n\nCommand output:\ndone\r\n"},
               {"type": "GENERIC", "source": "MODEL", "status": "DONE", "content": "ok"},
               {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "CANCELED", "content": "Cut", "tool_calls": [{"name": "run_command", "args": {}}]}]
        self.assertEqual(term._agy_tool("update_steps", {"steps": [{"status": "done", "title": "a"}, {"title": "b"}]}), ("TodoWrite", {"todos": "✓ a\n· b"}))
        self.assertEqual(term._agy_tool("update_steps", {"steps": [{"status": "in_progress", "title": "a"}, {"status": "failed", "title": "b"}, {"status": "skipped", "title": "c"}]}),
                         ("TodoWrite", {"todos": "▸ a\n✗ b\n– c"}))
        self.assertEqual(term._agy_tool("read_file", {"Path": "/x.py", "StartLine": 10, "EndLine": 20}), ("Read", {"file_path": "/x.py", "start_line": 10, "end_line": 20}))
        self.assertEqual(term._agy_tool("manage_task", {"Action": "kill", "TaskId": "abc/task-14"})[0], "TaskManage")
        self.assertEqual(term._agy_tool("manage_task", {"Action": "kill", "TaskId": "abc/task-14"})[1]["summary"], "kill task-14")
        self.assertEqual(term._agy_tool("manage_subagents", {"Action": "list"})[0], "Subagents")
        self.assertEqual(term._agy_tool("send_message", {"Recipient": "id1", "Message": "hello"})[0], "SendMessage")
        it = [x for k, o in enumerate(steps_log) for x in term._agy_items({**o, "step_index": k}, "0")]
        self.assertEqual([x["role"] for x in it], ["user", "thinking", "assistant", "tool", "tool", "tool", "result", "result", "result", "assistant", "system"])
        self.assertEqual(it[0]["text"], "Hi\n[image]")
        self.assertEqual([(x["name"], x["tool"]) for x in it[3:6]], [("Bash", "3"), ("Edit", "4"), ("mcp__fal-ai__search", "5")])
        self.assertEqual([(x["tool"], x["error"]) for x in it[6:9]], [("3", True), ("4", False), ("5", False)])
        self.assertEqual(it[7]["text"], "done")
        self.assertEqual(len({x["id"] for x in it}), len(it))
        u = term._agy_items({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nlook\n</USER_REQUEST>",
                             "media": [{"mime_type": "image/png", "uri": "/srv/u/shot.png"}]}, "0")
        self.assertEqual(u, [{"id": "0", "role": "user", "text": "look", "images": ["/srv/u/shot.png"]}])
        err = term._agy_items({"step_index": 4, "source": "SYSTEM", "type": "ERROR_MESSAGE", "status": "DONE", "error": "API 503"}, "0")
        self.assertEqual(err, [{"id": "4", "role": "out", "text": "API 503"}])
        gerr = term._agy_items({"step_index": 5, "source": "MODEL", "type": "GENERIC", "status": "ERROR",
                                "content": "Created At: a\nCompleted At: b\nEncountered error in step execution: file does not exist"}, "0")
        self.assertEqual(gerr[0]["text"], "file does not exist")

    def test_returned_messages(self):
        """Escape puts the queue back in agy's input: returned to the page, input cleared without Ctrl+C."""
        screens = iter([self.screen(input_line="> one\n  two")] * 1 + [self.screen()] * 5)
        with mock.patch.object(term, "_screen", lambda t, back=0: next(screens)), mock.patch.object(term.time, "sleep", lambda s: None), \
                mock.patch.object(term, "read_state", return_value={}), mock.patch.object(term, "tmux") as t, mock.patch.dict(term._SENT, {"t1": ["earlier", "one", "two"]}):
            self.assertEqual(term._agy_returned("t1"), "one\n\ntwo")
            self.assertEqual({k for c in t.call_args_list for k in c.args[3:]}, {"C-u"})
        with mock.patch.object(term, "_screen", lambda t, back=0: self.screen(input_line="> typed in the terminal")), mock.patch.object(term.time, "sleep", lambda s: None), \
                mock.patch.object(term, "read_state", return_value={}), mock.patch.object(term, "tmux") as t:
            self.assertEqual(term._agy_returned("t1"), "")
            t.assert_not_called()


class LongMessage(unittest.TestCase):
    """Long Chat message: the command is typed and the rest pasted, otherwise Claude takes it all as text."""
    def send(self, text, agents=("claude",)):
        out = []
        with mock.patch.object(term, "agent_running", lambda t, names=("claude", "pi", "opencode"): any(a in names for a in agents)), \
                mock.patch.object(term, "asking", lambda t: False), mock.patch.object(term.time, "sleep", lambda s: None), \
                mock.patch.object(term, "_paste", lambda t, x: out.append(("paste", x))), \
                mock.patch.object(term, "tmux", lambda *a: out.append(("typed", a[-1]))):
            self.assertTrue(term.say("t00000001", text))
            self.why = term.too_long("t00000001", text)
        return out

    def test_command(self):
        x = "word " * 240 + "end"
        self.assertEqual(self.send("/goal " + x), [("typed", "/goal "), ("paste", x), ("typed", "Enter")])
        self.assertEqual(self.send("/goal a\nb"), [("typed", "/goal "), ("paste", "a\nb"), ("typed", "Enter")])
        self.assertEqual(self.send("/goal short"), [("paste", "/goal short"), ("typed", "Enter")])
        for t in (x, "/srv/dev/a.png " + x):
            self.assertEqual(self.send(t), [("paste", t), ("typed", "Enter")])
        self.assertEqual(self.send("/goal " + x, ("pi",)), [("paste", "/goal " + x), ("typed", "Enter")])

    def test_returned_after_stop(self):
        for box, want, ok in (("hello", "hello", True), ("[Pastedtext#1+66lines]", "a" * 900, True), ("/goal[Pastedtext#5]", "/goal" + "a" * 900, True),
                              ("[Pastedtext#1]", "", False), ("", "a", False), ("other", "hello", False), ("note[Pastedtext#1]", "a" * 900, False)):
            self.assertEqual(term._same_box(box, want), ok, box)

    def test_too_long(self):
        self.send("/goal " + "a" * 4000)
        self.assertEqual(self.why, "")
        self.send("/goal " + "a" * 4001)
        self.assertIn("4,001", self.why)
        self.send("/goal " + "a" * 4001, ("pi",))
        self.assertEqual(self.why, "")
        self.send("a" * (term.SAY_MAX + 1))
        self.assertIn("too long", self.why)


class ScreenDraft(unittest.TestCase):
    def test_text_in_progress(self):
        scr = "● First\n  ⎿  done\n● Here is the answer that\n  is still being written\n  - a list\n\n✽ Cooking… (3s)\n──────────\n❯ \n──────────\n  footer"
        self.assertEqual(term._screen_draft(scr), "Here is the answer that is still being written\n- a list")

    def test_tool_is_not_a_draft(self):
        self.assertEqual(term._screen_draft("● Running grep -n foo…\n\n✽ Cooking…\n──────────\n❯ \n──────────"), "")
        self.assertEqual(term._screen_draft("● Bash(ls)\n  ⎿  a\n✽ x\n──────────\n❯ \n──────────"), "")
        self.assertEqual(term._screen_draft("● Advising using Opus 5.5\n\n✽ Cooking…\n──────────\n❯ \n──────────"), "")

    def test_background_task_notice(self):
        self.assertEqual(term._screen_draft('● Background command "make" completed (exit code 0)\n\n✽ Cooking…\n──────────\n❯ \n──────────'), "")

    def test_finished_message_summary(self):
        self.assertEqual(term._screen_draft("● Each page creates an account ·\n  summary\n\n  Running 1 shell command…\n\n✽ Cooking…\n──────────\n❯ \n──────────"), "")
        self.assertEqual(term._screen_draft("● The cases hold, I check\n  before pushing. · summary\n\n  Running ls…\n\n✽ Cooking…\n──────────\n❯ \n──────────"), "")

    def test_blinking_dot(self):
        """A running tool: the Chat shows no draft."""
        said = {"type": "assistant", "uuid": "a", "message": {"content": [{"type": "text", "text": "Go on **both**: I [read](x.md) the code."}]}}
        call = lambda i: {"type": "assistant", "uuid": "c" + i, "message": {"content": [{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": "ls"}}]}}
        done = lambda i: {"type": "user", "uuid": "r" + i, "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "ok"}]}}
        adv = {"type": "assistant", "uuid": "v", "message": {"content": [{"type": "server_tool_use", "id": "s", "name": "advisor", "input": {}}]}}
        end = "\n\n✽ Cooking…\n──────────\n❯ \n──────────"
        old = "● Go on both: I read the code.\n\n  Ran 2 shell commands\n\n"

        def draft(rows, screen):
            with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
                f.write("".join(json.dumps(x) + "\n" for x in rows))
                f.flush()
                with mock.patch.object(term, "read_state", return_value={"state": "busy"}), \
                        mock.patch.object(term, "chat_file", return_value=(f.name, "s")), \
                        mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, screen + end, "")):
                    return term.draft_read("t1", "claude", "s")
        for dot in "● ", "  ":
            self.assertEqual(draft([said, call("1"), done("1"), adv], old + dot + "Advising using Opus 5.5"), "")
            self.assertEqual(draft([said, call("1"), call("2"), done("2")], old + dot + "Unknown verb"), "")
        self.assertEqual(draft([said, call("1"), done("1")], old + "  Advising using Opus 5.5"), "")
        self.assertEqual(draft([said, call("1"), done("1")], old + "● Here is the rest"), "Here is the rest")
        finished = {"type": "assistant", "uuid": "f", "message": {"content": [{"type": "text", "text": "Done."}]}}
        ask = {"type": "user", "uuid": "u", "message": {"content": "and then?"}}
        self.assertEqual(draft([finished, ask], "❯ and then?\n\n● Done, the rest is coming"), "Done, the rest is coming")


class Medias(unittest.TestCase):
    """Chat view: images, sounds and videos cited by the agent, served by /api/term/media."""

    def test_paths(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for n in ("a.mp4", "b.wav", "c.png", "d.svg", "e.html"):
            open(os.path.join(d, n), "wb").write(b"x" * 10)
        self.assertEqual(term.media_path("t1", os.path.join(d, "a.mp4")), (os.path.join(d, "a.mp4"), "video/mp4"))
        self.assertEqual(term.media_path("t1", os.path.join(d, "b.wav"))[1], "audio/wav")
        self.assertIsNone(term.media_path("t1", os.path.join(d, "d.svg")))
        self.assertIsNone(term.media_path("t1", os.path.join(d, "e.html")))
        self.assertIsNone(term.media_path("t1", "/etc/passwd"))
        self.assertIsNone(term.media_path("t1", os.path.join(d, "absent.png")))
        os.symlink(os.path.join(d, "e.html"), os.path.join(d, "f.png"))
        self.assertIsNone(term.media_path("t1", os.path.join(d, "f.png")))
        with mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, d + "\t/nulle/part\n", "")):
            self.assertEqual(term.media_path("t1", "c.png"), (os.path.join(d, "c.png"), "image/png"))
        with mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, "/nulle/part\t/nulle/part\n", "")):
            self.assertIsNone(term.media_path("t1", "c.png"))
            self.assertEqual(term.media_path("t1", "c.png", ["/absent/", d + "/"]), (os.path.join(d, "c.png"), "image/png"))
            self.assertIsNone(term.media_path("t1", "c.png", ["relatif/"]))
            self.assertIsNone(term.media_path("t1", "e.html", [d]))
            # Bare filename inside nested subdirectories of a cited folder (or a cited file's folder)
            deep = os.path.join(d, "assets", "3d", "vues")
            os.makedirs(deep)
            open(os.path.join(deep, "cam-topdown.png"), "wb").write(b"x" * 10)
            self.assertEqual(term.media_path("t1", "cam-topdown.png", [d]), (os.path.join(deep, "cam-topdown.png"), "image/png"))
            self.assertEqual(term.media_path("t1", "cam-topdown.png", [os.path.join(d, "c.png")]), (os.path.join(deep, "cam-topdown.png"), "image/png"))

    def test_hash(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        a, b, c = (os.path.join(d, n) for n in ("a.png", "b.png", "c.png"))
        open(a, "wb").write(b"same")
        open(b, "wb").write(b"same")
        open(c, "wb").write(b"other")
        self.assertEqual(term.media_sha(a), term.media_sha(b))
        self.assertNotEqual(term.media_sha(a), term.media_sha(c))
        # Video copies and symlinks share the same content hash; large files hash via head/mid/tail sampling
        v1, v2, vlink = (os.path.join(d, n) for n in ("v1.mp4", "v2.mp4", "vlink.mp4"))
        open(v1, "wb").write(b"\x00\x00\x00\x18ftypmp42" + b"frame-data" * 100)
        open(v2, "wb").write(b"\x00\x00\x00\x18ftypmp42" + b"frame-data" * 100)
        os.symlink(v1, vlink)
        self.assertEqual(term.media_sha(v1), term.media_sha(v2))
        self.assertEqual(term.media_sha(v1), term.media_sha(vlink))
        with mock.patch.object(term, "_MEDIA_FULL_HASH_MAX", 64), mock.patch.object(term, "_MEDIA_SAMPLE_CHUNK", 16):
            term._MEDIA_SHA.clear()
            self.assertEqual(term.media_sha(v1), term.media_sha(v2))

    def test_documents(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for n in ("plan.md", "invoice.pdf", "page.html", "a.zip"):
            open(os.path.join(d, n), "wb").write(b"x" * 10)
        self.assertEqual(term.doc_path("t1", os.path.join(d, "plan.md"))[1], "text/plain")
        self.assertEqual(term.doc_path("t1", os.path.join(d, "invoice.pdf"))[1], "application/pdf")
        self.assertEqual(term.doc_path("t1", os.path.join(d, "page.html"))[1], "text/html")
        self.assertEqual(term.doc_path("t1", os.path.join(d, "a.zip"))[1], "application/zip")
        self.assertIsNone(term.doc_path("t1", os.path.join(d, "absent.md")))
        self.assertIsNone(term.media_path("t1", os.path.join(d, "plan.md")), "documents are not media")
        sub = os.path.join(d, "episode")
        os.makedirs(sub)
        with mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, "/nulle/part\t/nulle/part\n", "")):
            self.assertEqual(term.doc_path("t1", "plan.md", [sub])[1], "text/plain", "a cited folder's parent resolves sibling relative paths")
        self.assertEqual(term.file_kind("plan.md"), "markdown")
        self.assertEqual(term.file_kind("photo.png"), "image")
        self.assertEqual(term.file_kind("page.html"), "html")
        self.assertEqual(term.file_kind("a.zip"), "archive")

    def test_relative_search_not_starved_by_large_folder(self):
        """A big first folder (repo root) must not use up the search budget before the other cited folders are tried."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        cwd = os.path.join(d, "repo")
        for i in range(220):
            os.makedirs(os.path.join(cwd, f"sub{i:03d}"))
        cited = os.path.join(d, "skills")
        deep = os.path.join(cited, "site-vitrine", "references")
        os.makedirs(deep)
        target = os.path.join(deep, "consignes.md")
        open(target, "w").close()
        with mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, cwd + "\t" + cwd + "\n", "")):
            self.assertEqual(term.doc_path("t1", "consignes.md", [cited])[0], target)

    def test_folder_listing(self):
        """A folder cited in the answer lists its previewable files: sorted, direct children, hidden and junk skipped."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for n, body in (("voix-B.mp3", b"bb"), ("voix-A.mp3", b"aa"), ("notes.md", b"# N"),
                        ("config.toml", b"x"), ("logo.png", b"p"), (".hidden.mp3", b"x"), ("model.safetensors", b"x")):
            open(os.path.join(d, n), "wb").write(body)
        sub = os.path.join(d, "sub")
        os.makedirs(sub)
        open(os.path.join(sub, "clip.mp4"), "wb").write(b"v")
        out = term.chat_dir("t1", d)
        self.assertEqual([f["n"] for f in out["files"]], ["config.toml", "logo.png", "notes.md", "voix-A.mp3", "voix-B.mp3"])
        self.assertEqual([f["k"] for f in out["files"]], ["text", "image", "markdown", "audio", "audio"])
        self.assertEqual((out["files"][3]["s"], out["total"]), (2, 5))
        self.assertIsNone(term.chat_dir("t1", os.path.join(d, "absent")))
        self.assertIsNone(term.chat_dir("t1", "/tmp"), "broad folders are not listed")
        with mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, "/nulle\t/nulle\n", "")):
            self.assertEqual([f["n"] for f in term.chat_dir("t1", "sub", [d])["files"]], ["clip.mp4"])

    def test_end_of_turn(self):
        self.assertEqual(term._items({"type": "system", "subtype": "stop_hook_summary", "uuid": "u1"}, 0), [{"id": "u1", "role": "turn"}])
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        f = os.path.join(d, "c.jsonl")
        with open(f, "w") as h:
            h.write(json.dumps({"type": "assistant", "uuid": "a", "message": {"content": [{"type": "text", "text": "Done"}]}}) + "\n")
            h.write(json.dumps({"type": "system", "subtype": "stop_hook_summary", "uuid": "s"}) + "\n")
        self.assertEqual(term._tail_items(f, term._items)[-1]["role"], "assistant")


class Remote(unittest.TestCase):
    """Terminals on a remote machine: mounted paths, remote script, reading its conversation and media."""

    def test_paths_and_command(self):
        home = tempfile.mkdtemp(prefix="home-")
        self.addCleanup(shutil.rmtree, home)
        st = os.path.join(home, ".local/share/dashboard/term")
        with mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "STATE", st), \
                mock.patch.object(term, "TERMBIN", os.path.join(home, "repos/dashboard/termbin")), \
                mock.patch.object(term, "REMOTE_VIEW", "/mnt/dash-home"), mock.patch.object(term, "REMOTE_MOUNT", "/mnt/dash-remote"):
            script = term._remote_script("shell", "~/repos", os.path.join(home, "repos"), "t00000001")
            self.assertIn("cd /mnt/dash-home/repos", script)
            self.assertIn("DASH_TERM=t00000001", script)
            self.assertIn("DASH_TERM_STATE=/mnt/dash-home/.local/share/dashboard/term", script)
            self.assertIn("DASH_REMOTE=1", script)
            self.assertIn("python3 /mnt/dash-home/repos/dashboard/termbin/remote-monitor.py", script)
            self.assertIn("exec bash -l", script)
            self.assertNotIn("remote-trust.py", script)
            claude = term._remote_script("claude", "~/repos", os.path.join(home, "repos"), "t00000002")
            self.assertIn("remote-trust.py /mnt/dash-home/repos", claude)
            self.assertIn("claude --dangerously-skip-permissions; exec bash -l", claude)
            self.assertEqual(term._to_remote_view(os.path.join(home, "repos/x")), "/mnt/dash-home/repos/x")
            with self.assertRaises(ValueError):
                term._to_remote_view("/tmp/x")
            self.assertEqual(term._remote_local("/mnt/dash-home/repos/x"), os.path.join(home, "repos/x"))
            self.assertEqual(term._remote_local(os.path.join(home, "foo.png")), "/mnt/dash-remote/foo.png")
            self.assertEqual(term._remote_local("/tmp/foo"), "")
            launch = term._remote_launch(script)
            self.assertEqual(launch[:2], ["bash", "-lc"])
            self.assertIn("ssh -tt", launch[2])
            self.assertIn("ServerAliveInterval=10", launch[2])
            self.assertIn("Press Enter to close", launch[2])

    def test_conversation_proc_and_media(self):
        home = tempfile.mkdtemp(prefix="home-")
        mount = tempfile.mkdtemp(prefix="mount-")
        st = tempfile.mkdtemp(prefix="term-")
        for d in (home, mount, st):
            self.addCleanup(shutil.rmtree, d)
        tid = "t00000001"
        with mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "REMOTE_MOUNT", mount), \
                mock.patch.object(term, "STATE", st), mock.patch.object(term, "remote_ok", return_value=True), \
                mock.patch.object(term, "host_of", return_value="laptop"):
            tr = os.path.join(mount, ".claude/projects/-mnt-devbox-repos", "s1.jsonl")
            os.makedirs(os.path.dirname(tr))
            with open(tr, "w") as f:
                f.write(json.dumps({"type": "user", "uuid": "u", "message": {"content": "Hello"}}) + "\n")
            with open(os.path.join(st, tid + ".claude.json"), "w") as f:
                json.dump({"transcript": os.path.join(home, ".claude/projects/-mnt-devbox-repos/s1.jsonl"), "session": "s1"}, f)
            self.assertEqual(term.chat_file(tid), (tr, "s1"))
            self.assertEqual([i["text"] for i in term.chat_read(tid)["items"]], ["Hello"])
            with open(os.path.join(st, tid + ".claude.json"), "w") as f:
                json.dump({"transcript": "/etc/passwd", "session": "x"}, f)
            self.assertEqual(term.chat_file(tid), (None, ""), "nothing outside the Laptop projects")
            with open(os.path.join(st, tid + ".proc.json"), "w") as f:
                json.dump({"agent": "claude", "pid": 5, "fg": True, "t": time.time()}, f)
            self.assertTrue(term.agent_running(tid))
            with open(os.path.join(st, tid + ".proc.json"), "w") as f:
                json.dump({"agent": "claude", "pid": 5, "fg": False, "t": time.time()}, f)
            self.assertFalse(term.agent_running(tid), "not in the foreground")
            with open(os.path.join(st, tid + ".proc.json"), "w") as f:
                json.dump({"agent": "claude", "pid": 5, "fg": True, "t": 1}, f)
            self.assertFalse(term.agent_running(tid), "stale: monitor stopped")
            conv = "11111111-2222-3333-4444-555555555555"
            with open(os.path.join(st, tid + ".agy.json"), "w") as f:
                json.dump({"session": conv}, f)
            self.assertEqual(term.agy_session(tid, host="laptop"), conv)
            self.assertEqual(term.agy_file(conv, "laptop"), os.path.join(mount, ".gemini/antigravity-cli/brain", conv, ".system_generated/logs/transcript_full.jsonl"))
            img = os.path.join(home, "repos/proj/out.png")
            os.makedirs(os.path.dirname(img))
            with open(img, "wb") as f:
                f.write(b"x")
            self.assertEqual(term.media_path(tid, "/mnt/dash-home/repos/proj/out.png"), (os.path.realpath(img), "image/png"))
            img2 = os.path.join(mount, "tmp.png")
            with open(img2, "wb") as f:
                f.write(b"x")
            self.assertEqual(term.media_path(tid, "~/tmp.png"), (os.path.realpath(img2), "image/png"))

    def test_remote_restore(self):
        home = tempfile.mkdtemp(prefix="home-")
        mount = tempfile.mkdtemp(prefix="mount-")
        st = tempfile.mkdtemp(prefix="term-")
        for d in (home, mount, st):
            self.addCleanup(shutil.rmtree, d)
        tid, sid = "t0000000a", "11111111-2222-3333-4444-555555555555"
        tr = os.path.join(mount, ".claude/projects/-mnt-devbox-repos/s.jsonl")
        os.makedirs(os.path.dirname(tr))
        with open(tr, "w"):
            pass
        with open(os.path.join(st, tid + ".claude.json"), "w") as f:
            json.dump({"transcript": os.path.join(home, ".claude/projects/-mnt-devbox-repos/s.jsonl"), "session": sid}, f)
        snap = {"terms": [{"id": tid, "repo": "~/repos", "kind": "claude", "dir": home, "name": "", "host": "laptop"}]}
        seen = []
        with mock.patch.object(term, "LOCAL_HOME", home), mock.patch.object(term, "REMOTE_MOUNT", mount), \
                mock.patch.object(term, "STATE", st), mock.patch.object(term, "remote_ready", return_value=True), \
                mock.patch.object(term, "remote_ok", return_value=True), mock.patch.object(term, "_list", return_value=[]), \
                mock.patch.object(term, "create", side_effect=lambda *a, **k: seen.append((a, k)) or "t000000ff"), \
                mock.patch.object(term, "reorder"), mock.patch.object(term, "snapshot"), mock.patch.object(term, "_forget"):
            done = term.restore({}, snap, force=True)
        self.assertEqual(done, [(tid, "t000000ff")])
        a, k = seen[0]
        self.assertEqual(a[:3], ("~/repos", home, "claude"))
        self.assertEqual(a[4], ["claude", "--dangerously-skip-permissions", "--resume", sid])
        self.assertEqual(k, {"host": "laptop"})


if __name__ == "__main__":
    unittest.main()
