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

    def test_live_model_version_from_settings(self):
        with mock.patch.object(talk, "LIVE_MODEL", "alpha"):
            self.assertEqual(talk.Live().setup("x")["session"]["model"], "alpha")
        self.assertIn("en toutes lettres", talk.INSTRUCTIONS, "digits are read in English by the model")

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

    LIVE = "wss://example.test/api-ws/v1/live?model=x"
    VOICE = (b"\x00\x20" * 2400)

    def live(self, script, rows=(), url=None, items=()):
        page, up = FakeWS(), FakeUp([(1, b'{"type":"session.created"}')], script)
        rows = list(rows)
        for target, kw in (("connect", {"return_value": up}), ("URL", {"new": url or self.LIVE})):
            p = mock.patch.object(talk, target, **kw); p.start(); self.addCleanup(p.stop)
        for target, kw in (("sessions", {"side_effect": lambda: [dict(r) for r in rows]}),
                           ("find", {"side_effect": lambda x: next((r for r in rows if r["id"] == x), None)}),
                           ("chat_read", {"side_effect": lambda *a, **k: {"items": list(items)}})):
            p = mock.patch.object(talk.term, target, **kw); p.start(); self.addCleanup(p.stop)
        t = threading.Thread(target=talk.bridge, args=(page,)); t.start()
        self.assertTrue(wait_for(lambda: any(m["type"] == "ready" for m in msgs(page))))
        return page, up, t, rows

    def test_live_setup_audio_silence_and_tool(self):
        call = {"type": "function_call", "name": "list_terminals", "arguments": "{}", "call_id": "c1"}
        loud, quiet = base64.b64encode(self.VOICE).decode(), base64.b64encode(bytes(4800)).decode()
        page, up, t, _ = self.live({"session.update": [
            {"type": "session.updated"},
            {"type": "session.output_audio.delta", "delta": quiet},
            {"type": "session.output_transcript.delta", "delta": "Bonjour"},
            {"type": "session.output_audio.delta", "delta": loud},
            {"type": "session.event", "event": {"type": "response.output_item.added", "item": call}},
            {"type": "session.event", "event": {"type": "response.output_item.done", "item": call}},
            {"type": "session.event", "event": {"type": "response.output_item.done", "item": call}}],
            "session.close": [{"type": "session.closed", "reason": "close_requested", "usage": {"seconds": 4}}]})
        page.q.put((2, b"\x10\x00" * 1600))
        self.assertTrue(wait_for(lambda: any(m["type"] == "assistant_done" for m in msgs(page)), 5))
        self.finish(t, page)
        sent = msgs(up)
        conf = sent[0]["session"]
        self.assertEqual(conf["delegation"], {"type": "none"})
        self.assertIn("say_to_terminal", [x["name"] for x in conf["tools"]])
        self.assertIn(base64.b64encode(b"\x10\x00" * 1600).decode(), [x.get("audio") for x in sent])
        self.assertEqual([d for op, d in page.sent if op == 2], [self.VOICE], "a leading silence is not played")
        self.assertEqual(len([x for x in sent if (x.get("item") or {}).get("type") == "function_call_output"]), 1, "one result per call")
        self.assertFalse([x for x in sent if x["type"] == "response.create"])
        self.assertEqual(sent[-1]["type"], "session.close", "billing stops with the call")

    def test_live_announces_the_answer_with_the_microphone_open(self):
        row = {"id": "t00000001", "name": "widgets", "repo": "acme/widgets", "agent": "claude", "kind": "claude", "state": "busy", "t": 1}
        page, up, t, rows = self.live({"session.update": [{"type": "session.updated"}]}, [row],
                                      items=[{"role": "user", "text": "compte"}, {"role": "assistant", "text": "Il y a 12 tickets."}])
        end = threading.Event()
        def mic():
            while not end.is_set():
                page.q.put((2, bytes(5120))); time.sleep(.1)
        threading.Thread(target=mic, daemon=True).start()
        time.sleep(2.2)
        rows[0].update(state="done", t=2)
        said = lambda: [x for x in msgs(up) if x["type"] == "session.item.create"]
        self.assertTrue(wait_for(said, 6), "the end of the agent is announced while the microphone streams")
        end.set()
        self.assertIn("Il y a 12 tickets.", said()[0]["item"]["content"][0]["text"])
        self.finish(t, page)

    def test_action_refused_once_while_the_user_still_talks(self):
        ctx = talk.Context(FakeWS())
        ctx.mic.feed(b"\x00\x20" * 1600)
        fn = mock.Mock(return_value=talk._ok())
        with mock.patch.dict(talk.TOOL_FUNCS, {"say_to_terminal": fn, "read_terminal": fn}):
            args = {"terminal": "x", "message": "x"}
            self.assertTrue(json.loads(talk.run_tool("say_to_terminal", args, ctx))["not_done"])
            fn.assert_not_called()
            self.assertTrue(json.loads(talk.run_tool("read_terminal", {"terminal": "x"}, ctx))["ok"])
            self.assertTrue(json.loads(talk.run_tool("say_to_terminal", args, ctx))["ok"], "the same request again is a confirmation")
            got = []
            for n in range(3):
                ctx.mic.last = time.time()
                got.append(json.loads(talk.run_tool("say_to_terminal", {"terminal": "x", "message": str(n)}, ctx))["ok"])
            self.assertEqual(got, [False, False, True], "noise does not block an action for ever")

    def test_numbers_keep_their_meaning_during_a_request(self):
        rows = [{"id": f"t0000000{n}", "name": f"n{n}", "state": ""} for n in range(1, 6)]
        kill = lambda tid: rows.remove(next(r for r in rows if r["id"] == tid))
        ctx = talk.Context(FakeWS())
        with mock.patch.object(talk.term, "sessions", side_effect=lambda: list(rows)), mock.patch.object(talk.term, "kill", side_effect=kill), \
             mock.patch.object(talk.term, "find", side_effect=lambda x: next((r for r in rows if r["id"] == x), None)), \
             mock.patch.object(talk.term, "WATCH", mock.Mock()), mock.patch.object(talk, "_still_talking", return_value=False):
            for n in ("2", "3"):
                talk.run_tool("close_terminal", {"terminal": n}, ctx)
            self.assertEqual([r["name"] for r in rows], ["n1", "n4", "n5"])
            ctx.mic.last = time.time() + .01  # a new request: the numbers on screen now
            talk.run_tool("close_terminal", {"terminal": "2"}, ctx)
            self.assertEqual([r["name"] for r in rows], ["n1", "n5"])

    OMNI = "wss://example.test/rt?model=x"

    @staticmethod
    def heard(text):
        return [{"type": "input_audio_buffer.speech_started"}, {"type": "input_audio_buffer.speech_stopped"},
                {"type": "conversation.item.input_audio_transcription.completed", "transcript": text}]

    @staticmethod
    def said(text, status="completed"):
        return [{"type": "response.created"}, {"type": "response.audio_transcript.done", "transcript": text},
                {"type": "response.done", "response": {"status": status}}]

    @staticmethod
    def called(name, **args):
        return [{"type": "response.created"}, {"type": "response.function_call_arguments.done", "name": name, "arguments": json.dumps(args), "call_id": "c1"},
                {"type": "response.done"}]

    def checks(self, up):
        return [x["item"]["content"][0]["text"] for x in msgs(up) if (x.get("item") or {}).get("type") == "message"
                and x["item"]["content"][0]["text"].startswith("[Contrôle AgentDesk]")]

    def test_message_announced_but_not_sent_is_really_sent(self):
        row = {"id": "t00000001", "name": "browsie", "repo": "acme/browsie", "agent": "claude", "kind": "claude", "state": "done", "t": 1}
        sent = []
        def say(tid, m, *_):
            sent.append((tid, m))
            up.on["response.create"] = self.said("C'est envoyé.")
            return True
        with mock.patch.object(talk.term, "agent_running", return_value=True), mock.patch.object(talk.term, "asking", return_value=False), \
             mock.patch.object(talk.term, "say", side_effect=say), mock.patch.object(talk, "_still_talking", return_value=False):
            page, up, t, _ = self.live({"session.update": [{"type": "session.updated"}]}, [row], url=self.OMNI)
            page.q.put((1, b'{"type":"screen","id":"t00000001"}'))
            time.sleep(.1)
            up.on["response.create"] = self.called("say_to_terminal", terminal="écran", message="Le hero est mal disposé, l'animation est coupée.")
            for e in (*self.heard("dis au terminal que j'aime pas la disposition du hero"), *self.heard("et l'animation elle est coupée"), *self.said("C'est envoyé au terminal deux.")):
                up.q.put((1, json.dumps(e).encode()))
            self.assertTrue(wait_for(lambda: sent))
            time.sleep(.3)
            self.finish(t, page)
        self.assertEqual(sent, [("t00000001", "Le hero est mal disposé, l'animation est coupée.")], "sent once, to the terminal on screen")
        got = self.checks(up)
        self.assertEqual(len(got), 1)
        self.assertIn("la disposition du hero", got[0], "the first half of the request is not lost")
        self.assertIn("elle est coupée", got[0])

    def test_unkept_promise_ends_with_the_truth(self):
        page, up, t, _ = self.live({"session.update": [{"type": "session.updated"}], "response.create": self.said("C'est envoyé.")}, url=self.OMNI)
        for e in (*self.heard("dis-lui de continuer"), *self.said("C'est envoyé.")):
            up.q.put((1, json.dumps(e).encode()))
        self.assertTrue(wait_for(lambda: any(m["type"] == "error" for m in msgs(page))))
        time.sleep(.3)
        self.finish(t, page)
        self.assertEqual(len(self.checks(up)), 2, "no endless loop")
        self.assertIn("Nothing was sent", next(m["message"] for m in msgs(page) if m["type"] == "error"))

    def test_kept_promise_and_cut_sentence_are_left_alone(self):
        row = {"id": "t00000001", "name": "a", "repo": "x/a", "agent": "claude", "kind": "claude", "state": "busy", "t": 1}
        page, up, t, _ = self.live({"session.update": [{"type": "session.updated"}]}, [row], url=self.OMNI)
        up.on["response.create"] = self.said("C'est affiché.")
        for e in (*self.heard("affiche le terminal un"), *self.called("focus_terminal", terminal="1")):
            up.q.put((1, json.dumps(e).encode()))
        self.assertTrue(wait_for(lambda: any(m["type"] == "assistant_done" for m in msgs(page))))
        for e in (*self.heard("euh"), *self.said("C'est fait."), *self.heard("et dis-lui"), *self.said("C'est envoyé.", "cancelled")):
            up.q.put((1, json.dumps(e).encode()))
        time.sleep(.4)
        self.finish(t, page)
        self.assertEqual(self.checks(up), [])

    def test_claims(self):
        for text, names, heard, want in (
                ("C’est envoyé au terminal deux.", [], "", "sent"), ("C'est envoyé.", ["read_terminal"], "", "sent"),
                ("C'est envoyé.", ["set_terminal_view"], "", "sent"), ("C'est envoyé.", ["say_to_terminal"], "", ""),
                ("Je transmets ta remarque au terminal deux.", [], "", "sent"), ("Je lui ai dit de continuer.", [], "", "sent"),
                ("Je l'envoie au terminal deux ?", [], "", ""), ("Le message n'a pas été envoyé.", [], "", ""),
                ("C'est noté, je n'envoie rien pour l'instant.", ["read_terminal"], "", ""), ("C'est fait.", [], "", "done"),
                ("C'est fait.", [], "Dis-moi juste c'est fait.", ""), ("Je ferme le terminal trois.", [], "", "done"),
                ("Le terminal est déjà ouvert avec ce modèle.", [], "", ""), ("Le terminal deux a terminé, le site est en ligne.", ["read_terminal"], "", ""),
                ("Je te préviens dès qu'un agent a fini.", [], "", "")):
            self.assertEqual(talk._claim(text, names, heard), want, text)

    def test_terminal_on_screen(self):
        ctx = talk.Context(FakeWS())
        with mock.patch.object(talk.term, "find", side_effect=lambda x: {"id": x} if x == "t00000001" else None):
            self.assertIn("aucun terminal", talk._screen_ref({"terminal": "écran"}, ctx)[1])
            ctx.screen = "t00000001"
            for ref in ("écran", "l'écran", "le terminal affiché", "ce terminal", "terminal", "celui-là", "ici", "terminal actuel"):
                self.assertEqual(talk._screen_ref({"terminal": ref}, ctx), ({"terminal": "t00000001"}, ""), ref)
            for ref in ("2", "terminal 2", "browsie", "t00000002", ""):
                self.assertEqual(talk._screen_ref({"terminal": ref}, ctx), ({"terminal": ref}, ""), ref)

    def test_live_refused_settings_end_the_call(self):
        page, up = FakeWS(), FakeUp([(1, b'{"type":"session.created"}')], {"session.update": [{"type": "error", "error": {"message": "bad voice"}}]})
        with mock.patch.object(talk, "connect", return_value=up), mock.patch.object(talk, "URL", self.LIVE), mock.patch.object(talk.term, "sessions", return_value=[]):
            t = threading.Thread(target=talk.bridge, args=(page,)); t.start(); t.join(4)
            self.assertFalse(t.is_alive(), "no line left open")
        self.assertIn("bad voice", [m.get("message") for m in msgs(page)])

    def test_live_reconnections_are_bounded(self):
        made = []
        def connect():
            up = FakeUp([(1, b'{"type":"session.created"}')], {"session.update": [{"type": "session.updated"}, {"type": "session.closed", "reason": "connection_lost"}]})
            made.append(up)
            return up
        page = FakeWS()
        with mock.patch.object(talk, "connect", side_effect=connect), mock.patch.object(talk, "URL", self.LIVE), mock.patch.object(talk.term, "sessions", return_value=[]):
            t = threading.Thread(target=talk.bridge, args=(page,)); t.start(); t.join(12)
            self.assertFalse(t.is_alive())
        self.assertEqual(len(made), 4)

    def test_live_tools_run_in_order(self):
        keys = ["down", "tab", "enter", "up", "left"]
        calls = [{"type": "session.event", "event": {"type": "response.output_item.done", "item": {
            "type": "function_call", "name": "press_key", "arguments": json.dumps({"key": k}), "call_id": k}}} for k in keys]
        got = []
        def press(args, ctx):
            time.sleep(.02 if args["key"] != "down" else .2)
            got.append(args["key"])
            return talk._ok()
        with mock.patch.dict(talk.TOOL_FUNCS, {"press_key": press}), mock.patch.object(talk, "_still_talking", return_value=False):
            page, up, t, _ = self.live({"session.update": [{"type": "session.updated"}, *calls]})
            self.assertTrue(wait_for(lambda: len(got) == 5))
            self.finish(t, page)
        self.assertEqual(got, keys)

    def test_microphone_level_ignores_room_noise(self):
        m = talk.Mic()
        for _ in range(50):
            m.feed(b"\x40\x00" * 2560)
        self.assertTrue(m.quiet(1))
        m.feed(b"\x00\x20" * 2560)
        self.assertFalse(m.quiet(1))
        for _ in range(100):  # 16 s of speech with its short gaps: still heard as speech
            m.last = 0
            m.feed(b"\x00\x20" * 2200 + b"\x10\x00" * 360)
            self.assertFalse(m.quiet(1))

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
            os.makedirs(os.path.join(home, "acme", "quixotech"))
            self.assertEqual(talk._resolve_folder("Kiksotek", home=home)[0], os.path.realpath(os.path.join(home, "acme", "quixotech")), "same sound")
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
            self.assertTrue(r["needs_confirmation"]); kill.assert_not_called()
            ctx = talk.Context(FakeWS())
            r = json.loads(talk.run_tool("confirm_close", {"terminal": "widgets"}, ctx))
            self.assertFalse(r["ok"], "nothing was asked"); kill.assert_not_called()
            r = json.loads(talk.run_tool("close_terminal", {"terminal": "widgets"}, ctx))
            self.assertTrue(r["needs_confirmation"])
            r = json.loads(talk.run_tool("confirm_close", {"terminal": "widgets"}, ctx))
            self.assertFalse(r["ok"], "the user has not answered yet"); kill.assert_not_called()
            ctx.heard = (time.time(), "non, laisse")
            r = json.loads(talk.run_tool("confirm_close", {"terminal": "widgets"}, ctx))
            self.assertFalse(r["closed"]); kill.assert_not_called()
            talk.run_tool("close_terminal", {"terminal": "widgets"}, ctx)
            ctx.heard = (time.time(), "oui vas-y")
            r = json.loads(talk.run_tool("confirm_close", {"terminal": "1"}, ctx))
            self.assertTrue(r["closed"]); kill.assert_called_with("t00000001")
            r = json.loads(talk.run_tool("rename_terminal", {"terminal": "widgets", "name": "new name"}, None))
            self.assertTrue(r["ok"]); ren.assert_called_with("t00000001", "new name")
            r = json.loads(talk.run_tool("send_now_terminal", {"terminal": "widgets"}, None))
            self.assertTrue(r["ok"]); send_now.assert_called_with("t00000001")
            r = json.loads(talk.run_tool("move_terminal", {"terminal": "t00000001", "to": "last"}, None))
            self.assertTrue(r["ok"]); self.assertEqual(order, ["t00000002", "t00000001"])
            self.assertEqual(talk._normal_harness("shell"), "shell")
            self.assertEqual(talk._normal_harness("terminal"), "shell")

    def test_set_model_is_confirmed_by_claude(self):
        self.assertEqual(talk._claude_model("Claude Sonnet 5.6 max"), ("claude-sonnet-5-6", "max"))
        self.assertEqual(talk._claude_model("sonnet cinq"), ("sonnet", ""))
        self.assertEqual(talk._claude_model("opus 5 point 5"), ("claude-opus-5-5", ""))
        row = {"id": "t00000001", "name": "w", "agent": "claude", "state": "done"}
        items, said = [], []
        def say(tid, text):
            said.append(text)
            if answer:
                items.append({"id": len(items), "role": "system", "text": answer.pop(0)})
            return True
        answer = ["Model: Sonnet 5.6", "Effort: max"]
        with mock.patch.object(talk.term, "sessions", return_value=[row]), mock.patch.object(talk.term, "find", return_value=row), \
             mock.patch.object(talk.term, "asking", return_value=False), mock.patch.object(talk.term, "agent_running", return_value=True) as run, \
             mock.patch.object(talk.term, "say", side_effect=say), mock.patch.object(talk.term, "chat_read", side_effect=lambda *a: {"items": list(items)}), \
             mock.patch.object(talk.time, "sleep"):
            r = json.loads(talk.run_tool("set_model", {"terminal": "w", "model": "Claude Sonnet 5.6 max"}, None))
            self.assertEqual(r["applied"], {"model": "Sonnet 5.6", "effort": "max"})
            self.assertEqual(said, ["/model claude-sonnet-5-6", "/effort max"])
            r = json.loads(talk.run_tool("set_model", {"terminal": "w", "model": "opus"}, None))
            self.assertFalse(r["ok"]); self.assertIn("aucune confirmation", r["error"])
            run.return_value = False
            self.assertFalse(json.loads(talk.run_tool("set_model", {"terminal": "w", "model": "opus"}, None))["ok"])

    def test_set_model_confirmed_on_the_screen_of_a_new_session(self):
        row = {"id": "t00000001", "name": "w", "agent": "claude", "state": ""}
        screen = ["❯ /model opus\n  ⎿  Set model to Opus 5.6\n"]
        def say(tid, text):
            screen[0] += f"❯ {text}\n" + shown
            return True
        with mock.patch.object(talk.term, "sessions", return_value=[row]), mock.patch.object(talk.term, "find", return_value=row), \
             mock.patch.object(talk.term, "asking", return_value=False), mock.patch.object(talk.term, "agent_running", return_value=True), \
             mock.patch.object(talk.term, "say", side_effect=say), mock.patch.object(talk.term, "chat_read", return_value={"items": []}), \
             mock.patch.object(talk.term, "_screen", side_effect=lambda *a: screen[0]), mock.patch.object(talk.time, "sleep"):
            shown = "  ⎿  Set model to Sonnet 5.6 and saved as your default for new sessions\n"
            r = json.loads(talk.run_tool("set_model", {"terminal": "w", "model": "sonnet"}, None))
            self.assertEqual(r["applied"], {"model": "Sonnet 5.6"})
            self.assertIn("par défaut", r["note"])
            shown = ""
            self.assertFalse(json.loads(talk.run_tool("set_model", {"terminal": "w", "model": "opus"}, None))["ok"], "an older answer does not count")

    def test_default_model_does_not_block_the_remote_machine(self):
        ctx = talk.Context(FakeWS())
        with mock.patch.object(talk.term, "GHOSTS", {"desk": "Desk"}), mock.patch.object(talk.term, "REMOTE_LABEL", "Desk"), \
             mock.patch.object(talk.term, "remote_ready", return_value=True), mock.patch.object(talk.term, "remote_kinds", return_value=["opencode"]), \
             mock.patch.object(talk, "_resolve_folder", return_value=("/tmp", "")), mock.patch.object(talk, "_opencode_models", return_value=["x/y"]), \
             mock.patch.object(talk.term, "repo_of", return_value="~"), mock.patch.object(talk.term, "create", return_value="t00000001") as create:
            self.assertTrue(json.loads(talk._tool_open({"harness": "opencode", "host": "desk"}, ctx))["ok"])
            self.assertFalse(json.loads(talk._tool_open({"harness": "opencode", "host": "desk", "model": "y"}, ctx))["ok"])
            create.assert_called_once()

    def test_memory_gives_recent_sessions_and_only_extracts_on_topic(self):
        hits = ("1. sim 0.81 2026-03-02 ~/code/acme/widgets · Logo (msg, pc/aaaa1111 #3)\n   Just before: bonjour User: le logo en bleu, écris à bob@example.com\n\n"
                "2. sim 0.74 2026-03-03 ~/code/acme/widgets · Secret (msg, pc/bbbb2222 #1)\n   User: hors sujet\n\n"
                "3. sim 0.90 2026-03-04 ~/code/acme/widgets ·  (msg, pc/cccc3333 #1)\n   User: essai sans titre\n\n")
        card = "Logo - ~/code/acme/widgets\n#0 U 2026-03-02T10:00  le logo en bleu\n#1 A   C'est fait.\nDeuxième ligne.\n#2 T   Bash:gitx1\n"
        calls = []
        def recall(*a):
            calls.append(a)
            return card if a[0] == "--session" else hits
        with mock.patch.object(talk, "_recall_cmd", return_value="/bin/true"), mock.patch.object(talk, "_recall", side_effect=recall), \
             mock.patch.object(talk, "_resolve_folder", return_value=("/x/widgets", "")):
            r = json.loads(talk.run_tool("search_memory", {"query": "logo bleu"}, None))
            self.assertEqual([x["title"] for x in r["results"]], ["Logo"])
            self.assertNotIn("bob@", r["results"][0]["text"]); self.assertNotIn("bonjour", r["results"][0]["text"])
            r = json.loads(talk.run_tool("search_memory", {"project": "widget"}, None))
            self.assertEqual((r["results"][1]["last_request"], r["results"][1]["last_answer"]), ("le logo en bleu", "C'est fait. Deuxième ligne."))
            calls.clear()
            for q in ("où on en était la dernière fois", "dernière session widgets", "avancement du projet"):
                self.assertIn("last_request", json.loads(talk.run_tool("search_memory", {"query": q, "project": "widgets"}, None))["results"][0], q)
            self.assertIn("last_request", json.loads(talk.run_tool("search_memory", {"query": "widgetz dernière fois où on en était"}, None))["results"][0])
            self.assertNotIn("last_request", json.loads(talk.run_tool("search_memory", {"query": "couleur du logo", "project": "widgets"}, None))["results"][0])
            card = "Logo - x\n#0 U 2026-03-02T10:00  le logo en bleu\n"
            x = json.loads(talk.run_tool("search_memory", {"project": "widget"}, None))["results"][0]
            self.assertNotIn("last_answer", x); self.assertIn("INCONNU", x["outcome"])
            self.assertEqual(json.loads(talk.run_tool("search_memory", {"query": "logo", "days": 1}, None))["count"], 0)
            self.assertFalse(json.loads(talk.run_tool("search_memory", {}, None))["ok"])
            self.assertTrue(any(t["name"] == "search_memory" for t in talk.Live().setup("x")["session"]["tools"]))
        self.assertTrue(all("--no-update" in a for a in calls if a[0] != "--session"), "a refresh takes half a minute")
        with mock.patch.object(talk, "_recall_cmd", return_value=None):
            self.assertFalse(any(t["name"] == "search_memory" for t in talk.Live().setup("x")["session"]["tools"]))

    def test_start_agent_only_in_a_free_shell(self):
        row = {"id": "t00000001", "name": "w", "kind": "shell", "state": ""}
        ctx = talk.Context(FakeWS())
        with mock.patch.object(talk.term, "sessions", return_value=[row]), mock.patch.object(talk.term, "find", return_value=row), \
             mock.patch.object(talk.term, "agent_running", side_effect=[False, False, True]), mock.patch.object(talk.term, "_paste") as paste, \
             mock.patch.object(talk.term, "tmux") as tmux, mock.patch.object(talk.time, "sleep"):
            tmux.return_value.stdout = "vim\n"
            self.assertFalse(json.loads(talk._tool_start_agent({"terminal": "w", "harness": "claude"}, ctx))["ok"])
            paste.assert_not_called()
            tmux.return_value.stdout = "bash\n"
            r = json.loads(talk._tool_start_agent({"terminal": "w", "harness": "claude", "model": "Sonnet 5.6", "prompt": "l'état ?"}, ctx))
            self.assertTrue(r["ok"], r)
            self.assertIn("--model claude-sonnet-5-6", paste.call_args[0][1])
            self.assertIn("t00000001", ctx.tasked)

    def test_late_prompt_failure_is_announced(self):
        ctx, got = talk.Context(FakeWS()), []
        ctx.notify = got.append
        with mock.patch.object(talk.term, "find", return_value={"id": "t1", "name": "pc"}), mock.patch.object(talk.term, "asking", return_value=False), \
             mock.patch.object(talk.term, "agent_running", return_value=False), mock.patch.object(talk.time, "sleep"):
            talk._say_when_ready("t1", "x", tries=2, ctx=ctx)
            self.assertTrue(wait_for(lambda: got))
        self.assertIn("pc", got[0])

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
                {"id": "t00000004", "name": "d", "repo": "acme/widgets", "state": "done", "bg": 1},   # a command still runs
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

    def test_call_context_holds_requests_and_real_actions_only(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "j.jsonl")
            with open(j, "w") as f:
                f.write(json.dumps({"start": time.time() - 60, "events": [
                    {"type": "user", "text": "Ferme le terminal 2."}, {"type": "assistant", "text": "Il y a eu une erreur."},
                    {"type": "tool", "name": "close_terminal", "args": {"terminal": "2"}, "ok": True},
                    {"type": "tool", "name": "close_terminal", "args": {"terminal": "9"}, "ok": False}]}) + "\n")
                f.write(json.dumps({"start": time.time() - 3 * 86400, "events": [{"type": "user", "text": "vieux"}]}) + "\n")
            row = {"id": "t00000001", "name": "widgets", "agent": "claude", "state": "busy"}
            with mock.patch.object(talk.config, "path", return_value=j), mock.patch.object(talk.term, "sessions", return_value=[row]), \
                 mock.patch.object(talk.term, "chat_read", return_value={"items": [{"role": "user", "text": "corrige le logo"}]}):
                txt = talk._full_instructions()
                self.assertIn("1. widgets (claude, busy) : dernière demande « corrige le logo »", txt)
                self.assertIn("Demande : Ferme le terminal 2.", txt)
                self.assertIn('Action faite : close_terminal {"terminal": "2"}', txt)
                for no in ("une erreur.\n", "Il y a eu une erreur", '"9"', "vieux"):
                    self.assertNotIn(no, txt.split("Terminaux au début")[1])
                self.assertNotIn("Ferme le terminal 2.", talk._full_instructions(fresh=True))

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
