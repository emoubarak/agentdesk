"""talk.py: voice control relay between the page and the realtime voice model (both faked)."""
import base64, json, os, queue, sys, tempfile, threading, time, unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="dashboard-talk-")
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in (("DASH_HOME", _TMP), ("DASH_DATA", os.path.join(_TMP, "data.json")), ("DASH_NO_SYNC", "1")):
    os.environ.setdefault(_k, _v)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    import talk  # noqa: E402
except ImportError:
    raise unittest.SkipTest("copy without voice control")


class FakeWS:
    def __init__(self, incoming=()):
        self.q, self.sent, self.closed, self.heard = queue.Queue(), [], False, time.time()
        for m in incoming:
            self.q.put(m)

    def recv(self):
        m = self.q.get(timeout=5)
        if m is None:
            raise EOFError
        return m

    def send(self, data, op=2):
        if not self.closed:
            self.sent.append((op, data if isinstance(data, bytes) else data.encode()))

    def close(self):
        self.closed = True

    def cut(self):
        self.q.put(None)


class FakeUp(FakeWS):
    """Fake realtime model: replies session.updated to session.update and runs scripts on later events."""

    def __init__(self, incoming=(), on=None):
        super().__init__(incoming)
        self.on = on or {}

    def send(self, data, op=2):
        super().send(data, op)
        if op != 1:
            return
        try:
            ev = json.loads(data)
        except ValueError:
            return
        for item in self.on.get(ev.get("type"), []):
            self.q.put((1, json.dumps(item).encode()))


def msgs(ws):
    return [json.loads(d) for op, d in ws.sent if op == 1]


def wait_for(cond, timeout=3):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Relay(unittest.TestCase):
    def run_bridge(self, up, page):
        with mock.patch.object(talk, "connect", return_value=up), mock.patch.object(talk, "URL", "wss://example.test/rt?model=x"):
            t = threading.Thread(target=talk.bridge, args=(page,))
            t.start()
            return t

    def finish(self, t, page):
        page.q.put(None)
        t.join(5)
        self.assertFalse(t.is_alive(), "the relay did not end")

    def test_audio_forwarded_and_reply_played(self):
        script = {"session.update": [
            {"type": "session.updated"},
            {"type": "response.audio.delta", "delta": base64.b64encode(b"\x01\x02\x03\x04").decode()},
            {"type": "response.done"},
        ]}
        page, up = FakeWS(), None
        up = FakeUp([(1, b'{"type":"session.created"}')], script)
        t = self.run_bridge(up, page)
        self.assertTrue(wait_for(lambda: any(op == 1 and json.loads(d).get("type") == "ready" for op, d in page.sent)))
        page.q.put((2, b"\x10\x00" * 1600))
        self.assertTrue(wait_for(lambda: any(op == 2 and d == b"\x01\x02\x03\x04" for op, d in page.sent)))
        self.finish(t, page)
        sent = msgs(up)
        self.assertEqual(sent[0]["type"], "session.update")
        self.assertIn("open_terminal", [x["function"]["name"] for x in sent[0]["session"]["tools"]])
        self.assertEqual(sent[0]["session"]["turn_detection"]["type"], "server_vad")
        app = [x for x in sent if x["type"] == "input_audio_buffer.append"]
        self.assertEqual(base64.b64decode(app[0]["audio"]), b"\x10\x00" * 1600)
        done = [json.loads(d) for op, d in page.sent if op == 1 and json.loads(d).get("type") == "done"]
        self.assertTrue(done)

    def test_tool_call_returns_result_and_focus(self):
        tid = "t00000001"
        rows = [{"id": tid, "repo": "x", "agent": "opencode", "kind": "opencode", "state": "busy", "name": "agent", "ask": False, "msg": "", "queue": []}]
        script = {"session.update": [
            {"type": "session.updated"},
            {"type": "response.function_call_arguments.done", "name": "focus_terminal", "arguments": json.dumps({"terminal": tid}), "call_id": "call_1"},
            {"type": "response.done"},
        ], "response.create": [
            {"type": "response.audio_transcript.delta", "delta": "C'est affiché."},
            {"type": "response.audio_transcript.done", "transcript": "C'est affiché."},
            {"type": "response.done"},
        ]}
        page = FakeWS()
        up = FakeUp([(1, b'{"type":"session.created"}')], script)
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=lambda x: next((r for r in rows if r["id"] == x), None)):
            t = self.run_bridge(up, page)
            self.assertTrue(wait_for(lambda: any(op == 1 and json.loads(d).get("type") == "focus" for op, d in page.sent)))
            self.assertTrue(wait_for(lambda: any(op == 1 and json.loads(d).get("type") == "assistant_done" for op, d in page.sent)))
            self.finish(t, page)
        sent = msgs(up)
        out = [x for x in sent if x.get("item", {}).get("type") == "function_call_output"]
        self.assertEqual(len(out), 1)
        self.assertEqual(json.loads(out[0]["item"]["output"])["ok"], True)
        self.assertTrue(any(x["type"] == "response.create" for x in sent))
        types = [json.loads(d)["type"] for op, d in page.sent if op == 1]
        self.assertIn("tool_start", types)
        self.assertIn("tool_result", types)
        self.assertIn("focus", types)

    def test_missing_settings_reports_error(self):
        page = FakeWS()
        with mock.patch.object(talk, "URL", ""):
            talk.bridge(page)
        self.assertEqual(json.loads(page.sent[0][1])["type"], "error")
        self.assertTrue(page.closed)


class Tools(unittest.TestCase):
    def test_resolve_folder_absolute_and_ambiguous(self):
        with tempfile.TemporaryDirectory() as d:
            got, err = talk._resolve_folder(d)
            self.assertEqual((got, err), (os.path.realpath(d), ""))

    def test_resolve_folder_from_spoken_project_name(self):
        with tempfile.TemporaryDirectory() as home:
            widgets = os.path.join(home, "acme", "widgets")
            site = os.path.join(home, "acme", "widgets-site")
            os.makedirs(widgets)
            os.makedirs(site)
            self.assertEqual(talk._resolve_folder("le projet Widgets", home=home), (os.path.realpath(widgets), ""))
            self.assertEqual(talk._resolve_folder("dans le dossier acme/widgets", home=home), (os.path.realpath(widgets), ""))
            self.assertEqual(talk._resolve_folder("widgts", home=home), (os.path.realpath(widgets), ""))
            self.assertEqual(talk._resolve_folder("widgets-site", home=home), (os.path.realpath(site), ""))
            self.assertEqual(talk._resolve_folder("mes repos", home=home), (home, ""))
            got, err = talk._resolve_folder("projet totalement inconnu", home=home)
            self.assertEqual(got, "")
            self.assertIn("introuvable", err)

    def test_terminal_management_tools(self):
        rows = [{"id": "t00000001", "name": "widgets", "repo": "acme/widgets", "agent": "opencode", "kind": "opencode", "state": "busy"},
                {"id": "t00000002", "name": "other", "repo": "acme/other", "agent": "opencode", "kind": "opencode", "state": "busy"}]
        find = lambda x: next((r for r in rows if r["id"] == x), None)
        order = []
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=find), \
             mock.patch.object(talk.term, "kill") as kill, mock.patch.object(talk.term, "rename", side_effect=lambda tid, n: n) as ren, \
             mock.patch.object(talk.term, "send_now", return_value=True) as send_now, mock.patch.object(talk.term, "agent_running", return_value=True), \
             mock.patch.object(talk.term, "asking", return_value=False), mock.patch.object(talk.term, "reorder", side_effect=lambda ids: order.extend(ids)), \
             mock.patch.object(talk.term, "WATCH", mock.Mock()):
            r = json.loads(talk.run_tool("close_terminal", {"terminal": "widgets"}, None))
            self.assertTrue(r["ok"]); kill.assert_called_with("t00000001")
            r = json.loads(talk.run_tool("rename_terminal", {"terminal": "widgets", "name": "new name"}, None))
            self.assertTrue(r["ok"]); ren.assert_called_with("t00000001", "new name")
            r = json.loads(talk.run_tool("send_now_terminal", {"terminal": "widgets"}, None))
            self.assertTrue(r["ok"]); send_now.assert_called_with("t00000001")
            r = json.loads(talk.run_tool("move_terminal", {"terminal": "t00000001", "to": "last"}, None))
            self.assertTrue(r["ok"]); self.assertEqual(order, ["t00000002", "t00000001"])
            self.assertEqual(talk._normal_harness("shell"), "shell")
            self.assertEqual(talk._normal_harness("terminal"), "shell")

    def test_answer_press_key_and_chat_tools(self):
        rows = [{"id": "t00000001", "name": "widgets", "repo": "acme/widgets", "agent": "claude", "kind": "claude-ask", "state": "wait", "ask": True}]
        find = lambda x: next((r for r in rows if r["id"] == x), None)
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=find), \
             mock.patch.object(talk.term, "asking", return_value=True), mock.patch.object(talk.term, "agent_running", return_value=True), \
             mock.patch.object(talk.term, "tmux") as tmux, mock.patch.object(talk.term, "_paste") as paste, \
             mock.patch.object(talk.term, "WATCH", mock.Mock()):
            r = json.loads(talk.run_tool("press_key", {"terminal": "widgets", "key": "enter"}, None))
            self.assertTrue(r["ok"]); tmux.assert_called_with("send-keys", "-t", "=t00000001:", "Enter")
            r = json.loads(talk.run_tool("answer_terminal", {"terminal": "widgets", "answer": "oui"}, None))
            self.assertEqual(r["answered"], "yes")
            r = json.loads(talk.run_tool("answer_terminal", {"terminal": "widgets", "answer": "non"}, None))
            self.assertEqual(r["answered"], "no"); tmux.assert_called_with("send-keys", "-t", "=t00000001:", "Escape")
            r = json.loads(talk.run_tool("answer_terminal", {"terminal": "widgets", "answer": "option 2"}, None))
            self.assertEqual(r["answered"], "text"); paste.assert_called_with("t00000001", "option 2")
        with mock.patch.object(talk.term, "find", side_effect=find), \
             mock.patch.object(talk.term, "chat_read", return_value={"agent": "claude", "items": [
                 {"role": "user", "text": "fais X"}, {"role": "assistant", "text": "X fait"}, {"role": "tool", "summary": "ls"}]}):
            r = json.loads(talk.run_tool("read_chat", {"terminal": "t00000001", "limit": 5}, None))
            self.assertEqual(r["count"], 3); self.assertEqual(r["messages"][1]["text"], "X fait")

    def test_navigation_find_issues_and_close_done(self):
        class C:
            def __init__(self): self.events = []
            def send_json(self, o): self.events.append(o)
        ctx = C()
        issues = [{"repo": "acme/widgets", "n": 4, "title": "Wrong logos", "url": "", "labels": ["bug"]},
                  {"repo": "acme/widgets", "n": 8, "title": "Other bug", "url": "", "labels": []}]
        with mock.patch.object(talk, "_issues", return_value=issues), mock.patch.object(talk, "_resolve_folder", return_value=("/x/acme/widgets", "")), \
             mock.patch.object(talk.term, "repo_of", return_value="acme/widgets"):
            r = json.loads(talk.run_tool("find_issues", {"query": "logos"}, None))
            self.assertEqual(r["count"], 1); self.assertEqual(r["issues"][0]["n"], 4)
            r = json.loads(talk.run_tool("navigate", {"view": "issue", "project": "widgets", "issue": 4}, ctx))
            self.assertTrue(r["ok"]); self.assertEqual(ctx.events[-1], {"type": "navigate", "view": "issue", "repo": "acme/widgets", "n": 4})
            r = json.loads(talk.run_tool("navigate", {"view": "calendar"}, ctx))
            self.assertEqual(ctx.events[-1], {"type": "navigate", "view": "calendar"})
            missing = json.loads(talk.run_tool("navigate", {"view": "issue", "project": "widgets", "issue": 99}, ctx))
            self.assertFalse(missing["ok"])
        rows = [{"id": "t00000001", "name": "a", "repo": "acme/widgets", "state": "done"},
                {"id": "t00000002", "name": "b", "repo": "acme/widgets", "state": "busy"},
                {"id": "t00000003", "name": "c", "repo": "acme/widgets", "state": "done", "ask": True}]
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "kill") as kill, \
             mock.patch.object(talk.term, "WATCH", mock.Mock()), mock.patch.object(talk, "_resolve_folder", return_value=("/x/acme/widgets", "")), \
             mock.patch.object(talk.term, "repo_of", return_value="acme/widgets"):
            r = json.loads(talk.run_tool("close_done", {"project": "widgets"}, None))
            self.assertEqual(r["count"], 1); kill.assert_called_once_with("t00000001")

    def test_persistent_rules_remember_forget_and_instructions(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(talk, "MEMORY_FILE", os.path.join(d, "talk-memory.md")):
                r = json.loads(talk.run_tool("remember_rule", {"rule": "Toujours répondre en une phrase."}, None))
                self.assertTrue(r["ok"])
                self.assertEqual(r["count"], 1)
                dup = json.loads(talk.run_tool("remember_rule", {"rule": "toujours répondre en une phrase."}, None))
                self.assertTrue(dup.get("duplicate"))
                talk.run_tool("remember_rule", {"rule": "Par défaut opencode avec deepseek-v4.1-flash."}, None)
                listed = json.loads(talk.run_tool("list_rules", {}, None))
                self.assertEqual(listed["count"], 2)
                self.assertIn("Toujours répondre en une phrase.", talk._instructions())
                bad = json.loads(talk.run_tool("forget_rule", {"rule": "deepseek"}, None))
                self.assertTrue(bad["ok"])
                self.assertNotIn("deepseek", talk._instructions())
                missing = json.loads(talk.run_tool("forget_rule", {"rule": "deepseek"}, None))
                self.assertFalse(missing["ok"])
                with mock.patch.object(talk, "MAX_RULES", 1):
                    talk.run_tool("remember_rule", {"rule": "Deuxième règle."}, None)
                    full = json.loads(talk.run_tool("remember_rule", {"rule": "Troisième règle."}, None))
                    self.assertFalse(full["ok"])
                    self.assertIn("limite", full["error"])

    def test_reset_phrases(self):
        for phrase in ("Nouvelle conversation.", "nouvelle conversation", "Oublie tout", "on repart de zéro", "recommence à zéro", "reset", "efface le contexte", "oublie ce qu'on a dit"):
            self.assertTrue(talk._reset_phrase(phrase), phrase)
        for phrase in ("ouvre un terminal", "liste mes terminaux", "recommence l'ouverture du terminal"):
            self.assertFalse(talk._reset_phrase(phrase), phrase)

    def test_numbered_terminals_and_list_numbers(self):
        rows = [{"id": "t00000001", "name": "", "repo": "~/repos", "agent": "opencode", "kind": "opencode", "state": "busy"},
                {"id": "t00000002", "name": "ba", "repo": "~/repos", "agent": "Antigravity", "kind": "agy-auto", "state": "busy"},
                {"id": "t00000003", "name": "repair 42", "repo": "acme/x", "agent": "Claude", "kind": "claude", "state": "busy"}]
        find = lambda x: next((r for r in rows if r["id"] == x), None)
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=find):
            self.assertEqual(talk._resolve("2"), ("t00000002", ""))
            self.assertEqual(talk._resolve("terminal 2"), ("t00000002", ""))
            self.assertEqual(talk._resolve("le numéro deux"), ("t00000002", ""))
            self.assertEqual(talk._resolve("terminal 1"), ("t00000001", ""))
            got, err = talk._resolve("terminal 3")
            self.assertEqual(got, ""); self.assertIn("n'existe pas", err)
            listed = json.loads(talk.run_tool("list_terminals", {}, None))
            self.assertEqual([(t["number"], t["name"]) for t in listed["terminals"]], [(1, "repos"), (2, "ba")])

    def test_set_terminal_view(self):
        rows = [{"id": "t00000001", "name": "widgets", "repo": "acme/widgets", "kind": "opencode", "state": "busy"}]
        find = lambda x: next((r for r in rows if r["id"] == x), None)
        ctx = mock.Mock()
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=find):
            r = json.loads(talk.run_tool("set_terminal_view", {"terminal": "widgets", "view": "chat"}, ctx))
            self.assertTrue(r["ok"]); ctx.send_json.assert_called_with({"type": "view", "id": "t00000001", "view": "chat"})
            r = json.loads(talk.run_tool("set_terminal_view", {"terminal": "t00000001", "view": "terminal"}, ctx))
            self.assertEqual(r["view"], "term")
            bad = json.loads(talk.run_tool("set_terminal_view", {"terminal": "t00000001", "view": "bogus"}, ctx))
            self.assertFalse(bad["ok"])

    def test_agy_model_names_default_folder_and_model_in_folder(self):
        with mock.patch.object(talk, "_agy_models", return_value=[{"id": "gemini-4-hydrogen-medium", "label": "Gemini Hydrogen (Medium)"},
                                                                 {"id": "gemini-4-carbon-high", "label": "Gemini Carbon (High)"}]):
            self.assertEqual(talk._pick_model("agy", "Gemini Hydrogen Medium"), ("gemini-4-hydrogen-medium", ""))
            self.assertEqual(talk._pick_model("agy", "gemini hydrogen medium"), ("gemini-4-hydrogen-medium", ""))
            self.assertEqual(talk._pick_model("agy", "Gemini Carbon High"), ("gemini-4-carbon-high", ""))
            self.assertTrue(talk._looks_like_model("agy", "gemini-hydrogen-medium"))
            self.assertFalse(talk._looks_like_model("agy", "agentdesk"))
            self.assertEqual(talk._resolve_folder("Ripoll"), (os.path.expanduser("~/repos"), ""))
            ctx = mock.Mock()
            with mock.patch.object(talk, "_resolve_folder", return_value=(os.path.expanduser("~/repos"), "")), \
                 mock.patch.object(talk, "_open_agy_direct", return_value="t00000001") as op, \
                 mock.patch.object(talk.term, "WATCH", mock.Mock()):
                r = json.loads(talk.run_tool("open_terminal", {"harness": "agy", "folder": "Gemini Hydrogen Medium"}, ctx))
                self.assertTrue(r["ok"])
                self.assertEqual(op.call_args[0][0], os.path.expanduser("~/repos"))
                self.assertEqual(op.call_args[0][3], "gemini-4-hydrogen-medium")
                ctx.focus.assert_called_with("t00000001")

    def test_opencode_interactive_command(self):
        with mock.patch.object(talk.shutil, "which", return_value="/bin/opencode"):
            cmd = talk._opencode_interactive_cmd("", "opencode-go/deepseek-v4.1-flash")
            self.assertEqual(cmd, ["/bin/opencode", "mini", "--standalone", "-m", "opencode-go/deepseek-v4.1-flash"])
            cmd = talk._opencode_interactive_cmd("corrige les tests", "opencode-go/deepseek-v4.1-flash")
            self.assertIn("--prompt", cmd)
            self.assertEqual(cmd[-1], "corrige les tests")

    def test_pick_model_requires_exact_or_unique(self):
        with mock.patch.object(talk, "_opencode_models", return_value=["opencode-go/deepseek-v4.1-flash", "opencode-go/deepseek-v4.1-flash-fast", "other"]):
            self.assertEqual(talk._pick_model("opencode", "opencode-go/deepseek-v4.1-flash"), ("opencode-go/deepseek-v4.1-flash", ""))
            self.assertEqual(talk._pick_model("opencode", "other"), ("other", ""))
            m, err = talk._pick_model("opencode", "deepseek")
            self.assertEqual(m, "")
            self.assertIn("ambigu", err)
            m, err = talk._pick_model("opencode", "nope")
            self.assertEqual(m, "")
            self.assertIn("inconnu", err)
            self.assertEqual(talk._pick_model("opencode", "")[0], talk.DEFAULT_MODEL["opencode"])

    def test_resolve_terminal_by_name_or_candidates(self):
        rows = [{"id": "t00000001", "name": "widgets", "repo": "acme/widgets", "agent": "opencode", "kind": "opencode-auto", "state": "busy"}]
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=lambda x: rows[0] if x == "t00000001" else None):
            self.assertEqual(talk._resolve("widgets"), ("t00000001", ""))
            self.assertEqual(talk._resolve("t00000001"), ("t00000001", ""))
            self.assertEqual(talk._resolve("tffffffff")[0], "")
        rows = [{"id": "t79e3608b", "name": "ba", "repo": "~/repos", "agent": "Antigravity", "kind": "agy-auto", "state": "busy"}]
        with mock.patch.object(talk.term, "sessions", return_value=rows), mock.patch.object(talk.term, "find", side_effect=lambda x: rows[0] if x == "t79e3608b" else None):
            self.assertEqual(talk._resolve("T79 3608B"), ("t79e3608b", ""))


if __name__ == "__main__":
    unittest.main()
