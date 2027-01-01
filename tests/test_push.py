"""Phone notifications with the page closed: encryption, who gets them, what is sent."""
import http.server, json, os, sys, re, tempfile, threading, time, unittest
from unittest import mock

os.environ.setdefault("DASH_CONFIG", os.devnull)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import push, term  # noqa: E402

UA_PUB = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


def row(tid="t00000001", state="done", t=100, **k):
    return {"id": tid, "repo": "o/tool", "name": "", "agent": "Claude", "state": state, "t": t, "msg": "", "unseen": state == "done", **k}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pages = term.Pages()
        for o, k, v in ((push, "FILE", os.path.join(self.tmp.name, "push.json")), (term, "STATE", self.tmp.name), (term, "PAGES", self.pages)):
            p = mock.patch.object(o, k, v)
            p.start()
            self.addCleanup(p.stop)


@unittest.skipUnless(push.ec, "cryptography is not installed")
class Crypto(Base):
    def test_rfc_8291_example(self):
        body = push.encrypt(b"When I grow up, I want to be a watermelon", UA_PUB, AUTH,
                            push._private("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), push.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(push.b64(body), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                         "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_key_is_kept_and_private(self):
        k = push.public_key()
        self.assertEqual((k, len(push.unb64(k))), (push.public_key(), 65))
        self.assertEqual(os.stat(push.FILE).st_mode & 0o777, 0o600)

    def test_only_push_services_are_accepted(self):
        keys = {"p256dh": UA_PUB, "auth": AUTH}
        for url in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.evil.io/x", "https://evil.io/fcm.googleapis.com/"):
            with self.assertRaises(ValueError):
                push.subscribe({"endpoint": url, "keys": keys})
        for bad in (None, {}, {"endpoint": "https://fcm.googleapis.com/x", "keys": {"p256dh": "AAAA", "auth": AUTH}}):
            with self.assertRaises(ValueError):
                push.subscribe(bad)
        a = push.subscribe({"endpoint": "https://fcm.googleapis.com/x", "keys": keys})
        self.assertEqual(a, push.subscribe({"endpoint": "https://fcm.googleapis.com/x", "keys": keys}))
        self.assertEqual([x["id"] for x in push.subs()], [a])
        push.unsubscribe(a)
        self.assertEqual(push.subs(), [])

    def test_sent_to_the_service_and_forgotten_when_gone(self):
        got, code = [], [201]

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(code[0]); self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        with mock.patch.object(push, "SERVICES", re.compile("http://127")):
            push.subscribe({"endpoint": f"http://127.0.0.1:{srv.server_port}/x", "keys": {"p256dh": UA_PUB, "auth": AUTH}})
        sub = push.subs()[0]
        self.assertEqual(push.send(sub, {"title": "x", "tag": "t00000001"}), "")
        h = got[0][0]
        self.assertEqual((h["Content-Encoding"], h["Topic"], h["Urgency"]), ("aes128gcm", "t00000001", "high"))
        claims = json.loads(push.unb64(h["Authorization"].split("t=")[1].split(".")[1]))
        self.assertEqual(claims["aud"], f"http://127.0.0.1:{srv.server_port}")
        code[0] = 410
        self.assertIn("no longer", push.send(sub, {"title": "x", "tag": "t00000001"}))
        self.assertEqual(push.subs(), [])


class Who(Base):
    def page(self, pid, act, push_="", notif=True):
        self.pages.connect(pid, notif)
        self.pages.here(pid, notif, True, push_)
        self.pages.d[pid]["act"] = time.time() - act
        if push_:
            self.pages.used[push_] = time.time() - act

    def test_no_page_open_goes_to_the_phone(self):
        self.assertEqual(self.pages.phones(["ph"]), ["ph"])

    def test_computer_in_use_keeps_it(self):
        self.page("desktop1", 10)
        self.assertEqual(self.pages.phones(["ph"]), [])
        self.assertTrue(self.pages.lead("desktop1"))
        self.pages.disconnect("desktop1")
        self.assertEqual(self.pages.phones(["ph"]), ["ph"], "page closed on the computer")

    def test_computer_left_for_a_while(self):
        self.page("desktop1", 700)
        self.assertEqual(self.pages.phones(["ph"]), ["ph"])

    def test_phone_used_last_then_closed(self):
        self.page("desktop1", 60)
        self.page("phonepage", 5, "ph")
        self.assertEqual(self.pages.phones(["ph", "other"]), ["ph"])
        self.pages.disconnect("phonepage")
        self.assertEqual(self.pages.phones(["ph", "other"]), ["ph"])
        self.assertFalse(self.pages.lead("desktop1"), "not twice")
        self.pages.forget("ph")
        self.assertTrue(self.pages.lead("desktop1"), "phone no longer subscribed: back to the computer")
        self.assertEqual(self.pages.phones(["other"]), [])


class Loop(Base):
    def test_changes(self):
        prev = {"t00000001": ("busy", 1, False), "t00000002": ("done", 2, False)}
        rows = [row(t=5), row("t00000002", t=2), row("t00000003", "busy"), row("t00000004", "wait")]
        self.assertEqual([s["id"] for s in push.changed(prev, rows)], ["t00000001", "t00000004"])

    def test_commands_still_running(self):
        """The turn is over but a command runs: said once, when the hold ends and only if it was not read."""
        held = row(hold=True, bg=1)
        a = push.known(None, [row(state="busy", t=50)])
        self.assertEqual(push.changed(a, [held]), [])
        b = push.known(a, [held])
        self.assertEqual([s["id"] for s in push.changed(b, [row(hold=False, bg=1)])], ["t00000001"])
        self.assertEqual(push.changed(push.known(b, [row(hold=False, bg=1)]), [row(hold=False, bg=1)]), [], "not twice")
        self.assertEqual(self.tell(held), [])

    def test_machine_away_then_back(self):
        a = push.known(None, [row(), row("t00000002", "", 0, offline=True)])
        b = push.known(a, [row(state="", t=0, offline=True), row("t00000002", "", 0, offline=True)])
        self.assertEqual(push.changed(b, [row(), row("t00000002")]), [], "nothing new")
        self.assertEqual([s["id"] for s in push.changed(b, [row(t=200)])], ["t00000001"], "finished while away")

    def tell(self, now, s=None):
        sent = []
        with mock.patch.object(push, "SEEN", 0), mock.patch.object(push, "subs", lambda: [{"id": "ph"}]), mock.patch.object(push, "send", lambda sub, m: sent.append((sub["id"], m))), \
                mock.patch.object(term, "note", lambda tid, w: {"subject": "SEO audit", "result": "Ready.", "ask": "Send it?"}), \
                mock.patch.object(term, "sessions", lambda: [now, row("t00000009", "wait")]):
            push._tell(s or now)
        return sent

    def test_message(self):
        (sid, m), = self.tell(row())
        self.assertEqual((sid, m["title"], m["body"], m["url"]), ("ph", "Your call: SEO audit", "Send it?\nReady.\nClaude · tool", "/#o/tool/terminal/t00000001"))
        self.assertEqual(m["pending"], ["t00000001", "t00000009"])
        (_, m), = self.tell(row(state="wait", msg="Run Bash?"))
        self.assertEqual((m["title"], m["body"], m["wait"]), ("Needs you: SEO audit", "Run Bash?\nClaude · tool", True))

    def test_nothing_once_read_or_resumed(self):
        self.assertEqual(self.tell(row(unseen=False), row()), [])
        self.assertEqual(self.tell(row(state="busy", t=101), row()), [])


if __name__ == "__main__":
    unittest.main()
