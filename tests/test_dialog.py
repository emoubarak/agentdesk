"""Windows of the agents read from their real screens (tests/screens: tmux capture-pane -e), and answered from the Chat view."""
import os
import pty
import sys
import termios
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import dialog  # noqa: E402
import term  # noqa: E402

WHO = {"oc": "opencode"}


def raw(name):
    with open(os.path.join(ROOT, "tests", "screens", name + ".ansi"), encoding="utf-8") as f:
        return f.read()


def read(name):
    who = name.split("-")[0]
    return dialog.read(WHO.get(who, who), raw(name))


def labels(d):
    return [o["label"] for o in d["options"]]


def cur(d):
    return next((o["label"] for o in d["options"] if o["cur"]), None)


class Read(unittest.TestCase):
    def test_no_window(self):
        """A message box, a "/" list under it, or a working agent: nothing to answer."""
        for name in ("claude-slash", "agy-after", "agy-amend-esc", "oc-slash", "pi-slash"):
            self.assertIsNone(read(name), name)
        self.assertIsNone(dialog.read("claude", ""))
        self.assertIsNone(dialog.read("", raw("claude-free0")))

    def test_pi_working_in_its_border(self):
        """Pi writes its status in the top border of its message box: the box is there, no screen to show."""
        end = "\n\n" + "─" * 60 + "\n~/repos\n45 tok/s\n"
        for top in ("── ⠧ Working " + "─" * 47, "── ⠧ Working ─────── ↑ 3 more " + "─" * 30, "───⠧" + "─" * 8, "─" * 60):
            scr = " $ ls\n\n Took 0.8s\n\n" + top + end
            self.assertIsNone(dialog.read("pi", scr), top)
            self.assertTrue(term._box_shown("pi", scr), top)
        self.assertFalse(term._box_shown("pi", " ── a ───\n\n some output\n"))

    def test_question(self):
        d = read("claude-free0")
        self.assertEqual((d["title"], d["body"][-1]["text"], labels(d), cur(d)),
                         ("Shop name", "What name for the shop?", ["Alpha", "Beta", "Type something else"], "Alpha"))
        self.assertEqual(d["options"][0]["desc"], "Use Alpha as the shop name in notes.txt.")
        self.assertTrue(d["options"][2]["free"])
        self.assertFalse(d["input"])
        self.assertEqual([k["k"] for k in d["keys"]], ["Escape"])
        d = read("agy-q1")
        self.assertEqual((d["step"], d["body"][-1]["text"], labels(d)),
                         ("1/2", "Which color should the button have?", ["Blue", "Green", "Red", "Write-in..."]))
        d = read("pi-select")
        self.assertEqual((d["body"][-1]["text"], labels(d), cur(d)), ("Which color should the button have?", ["Blue", "Green", "Red"], "Blue"))
        d = read("pi-confirm")
        self.assertEqual((d["title"], d["body"][-1]["text"], labels(d)), ("Publish", "Publish the button on the site?", ["Yes", "No"]))

    def test_free_answer_field(self):
        """The cursor is on the line that takes text: what is pasted goes there. Same question whatever is typed."""
        for name in ("claude-free3", "agy-free2", "oc-free", "pi-input", "claude-multifree"):
            self.assertTrue(read(name)["input"], name)
        self.assertEqual(read("claude-free3")["sig"], read("claude-free0")["sig"])

    def test_several_choices(self):
        d = read("claude-multifree")
        self.assertEqual([o["check"] for o in d["options"]], [False, False, True, None])
        self.assertEqual(d["go"], {"pick": 3, "label": "Submit"})
        d = read("agy-q2b")
        self.assertEqual([o["check"] for o in d["options"]], [True, False, False, None])
        self.assertEqual((d["toggle"], d["go"], d["back"]), ("Space", {"k": "Enter", "label": "Submit"}, "Left"))

    def test_form_steps(self):
        d = read("claude-tabs")
        self.assertEqual([(t["label"], t["done"], t["on"]) for t in d["tabs"]], [("Color", True, False), ("Pages", False, True), ("Submit", False, False)])
        self.assertEqual((d["go"], d["back"]), ({"pick": 3, "label": "Next"}, "Left"))
        d = read("claude-submit")
        self.assertEqual((labels(d), [t["on"] for t in d["tabs"]]), (["Submit answers", "Cancel"], [False, False, True]))
        d = read("oc-tabs")
        self.assertEqual([t["on"] for t in d["tabs"]], [False, True, False])
        self.assertEqual((d["go"], d["back"]), ({"k": "Tab", "label": "Next"}, "BTab"))
        d = read("oc-submit")
        self.assertEqual((d["options"], d["go"]), ([], {"k": "Enter", "label": "Submit"}))

    def test_permission(self):
        d = read("claude-perm-bash")
        self.assertEqual((d["title"], d["amend"], cur(d)), ("Bash command", True, "Yes"))
        self.assertTrue(labels(d)[1].startswith("Yes, and don't ask again for"))
        self.assertEqual(labels(d)[-1], "No")
        self.assertEqual([b["text"] for b in d["body"] if b["code"]], ["touch /tmp/agentdesk-test-claude && rtk curl -s https://example.com -o /dev/null"])
        d = read("agy-perm")
        self.assertEqual([b["text"] for b in d["body"] if b["code"]], ["rtk curl -s https://example.com -o /tmp/agentdesk-test-agy; echo exit=$?"])
        self.assertEqual((len(d["options"]), d["amend"], labels(d)[-1]), (4, True, "No, cancel"))
        for name, sel in (("oc-perm", "Allow once"), ("oc-perm2", "Always allow"), ("oc-perm-edit", "Allow once")):
            d = read(name)
            self.assertEqual((d["title"], labels(d), cur(d), d["across"]), ("Permission required", ["Allow once", "Always allow", "Reject"], sel, True), name)
        for name in ("claude-amend", "agy-amend"):
            self.assertTrue(read(name)["input"], name + ": refused with an instruction to type")

    def test_plan(self):
        d = read("claude-plan")
        self.assertEqual((d["title"], d["body"][-1]["text"]), ("Ready to code?", "Would you like to proceed?"))
        self.assertTrue(d["options"][2]["free"], "what to change is typed")
        self.assertTrue(d["file"].endswith(".md"))

    def test_menus(self):
        d = read("claude-model")
        self.assertEqual((d["title"], cur(d), d["hold"], d["adjust"]), ("Select model", "Haiku 5.5", "Save", True))
        self.assertEqual([(k["k"], k["label"]) for k in d["keys"]], [("s", "Use this session only"), ("Escape", "Cancel")])
        d = read("claude-effort")
        self.assertEqual((d["options"], d["adjust"], d["go"]), ([], True, {"k": "Enter", "label": "Save"}))
        d = read("claude-mcp")
        self.assertGreater(len(d["options"]), 8, "every group of the list")
        self.assertEqual(d["options"][2]["group"], "claude.ai")
        d = read("claude-permissions")
        self.assertTrue(d["turn"] and d["away"])
        self.assertEqual([t["label"] for t in d["tabs"] if t["on"]], ["Allow"])
        d = read("claude-memory")
        self.assertEqual((cur(d), len(d["options"])), ("User instructions", 4))
        d = read("oc-models")
        self.assertEqual((d["title"], d["filter"], cur(d)), ("Search models", True, "DeepSeek Flash Latest (Crusoe fp8)"))
        self.assertEqual(d["options"][0]["desc"], "OpenRouter")
        d = read("pi-settings")
        self.assertEqual((cur(d), d["options"][0]["desc"], d["more"]), ("Auto-compact", "true", True))
        self.assertIsNotNone(read("claude-resume"))
        self.assertIsNotNone(read("pi-resume"))

    def test_window_longer_than_the_screen(self):
        """Said, with its first line never taken for a title, and no list buttons for it."""
        d = read("claude-long")
        self.assertEqual((d["cut"], d["title"], d["more"], d["amend"]), (55, "Permission", False, True))
        self.assertTrue(d["body"][0]["code"] and d["body"][0]["text"].startswith("51 print(51)"))
        self.assertEqual(d["body"][1]["text"], "Do you want to create count.py?")
        d = read("oc-long")
        self.assertEqual((d["cut"], d["grow"]), (-1, "C-f"))
        self.assertTrue(d["body"][1]["text"].startswith("1 + print(1)\n2 + print(2)"), "scroll bar removed")
        self.assertEqual((read("oc-perm-edit")["cut"], read("claude-perm-write")["cut"]), (0, 0))
        self.assertIsNone(read("claude-scrolled"))
        self.assertTrue(dialog.scrolled(raw("claude-scrolled")))

    def test_countdown(self):
        """Claude's "will automatically block this request in 1:29" runs, shows up late and wraps: still the same question."""
        s = raw("claude-countdown")
        line = next(x for x in s.split("\n") if "automatically" in x)
        d = read("claude-countdown")
        self.assertEqual((d["title"], labels(d), d["body"][-1]["text"]), ("Bash command", ["Yes", "No"], "Do you want to proceed?"))
        self.assertIn("in 1:29, to avoid", d["body"][-2]["text"], "still said")
        for other in (line.replace("1:29", "1:28"), line.replace("1:29", "0:05"), line.replace("1:29", "45s"), line.replace("1:29", "1m 5s"), line.replace("holding up", "holding\n up"), None):
            n = dialog.read("claude", s.replace(line, other) if other else s.replace(line + "\n", ""))
            self.assertEqual(n["sig"], d["sig"], other)
        self.assertNotEqual(dialog.read("claude", s.replace("row(7)", "row(8)"))["sig"], d["sig"])
        self.assertNotEqual(dialog.read("claude", s.replace("can't rule out", "can rule out"))["sig"], d["sig"])

    def test_opencode_last_line(self):
        """"Reject" under the cursor is a button; "Type your own answer" is a field, also among boxes ("enter done")."""
        for name in ("oc-perm", "oc-perm2", "oc-perm-edit"):
            self.assertFalse(any(o.get("free") for o in read(name)["options"]), name)
        rej = raw("oc-perm").split("\n")
        i = next(i for i, l in enumerate(rej) if "Allow once" in l)
        here, other = "48;2;250;178;131", "48;2;32;32;32"
        rej[i] = f"\x1b[{other}m  ┃   Allow once   Always allow  \x1b[{here}m Reject \x1b[{other}m        ⇆ select  enter confirm"
        d = dialog.read("opencode", "\n".join(rej))
        self.assertEqual((cur(d), d["input"], any(o.get("free") for o in d["options"])), ("Reject", False, False))
        self.assertTrue(read("oc-multifree")["input"])

    def test_sessions(self):
        d = read("claude-sessions")
        self.assertEqual(labels(d), ["Test de questions AskUserQuestion", "Commande touch et curl vers example.com"], "their folder is not a choice")
        self.assertIn("Rename", [k["label"] for k in d["keys"]], "keys wrapped over two lines")

    def test_antigravity_state(self):
        """Its dialogs changed case ("navigate"): they are seen again, and never taken for the message box."""
        for name in ("agy-q1", "agy-q2b", "agy-perm", "agy-amend"):
            text = "\n".join(l.text for l in dialog.lines(raw(name)))
            self.assertTrue(term.agy_screen(text)["dialog"], name)
        text = "\n".join(l.text for l in dialog.lines(raw("agy-after")))
        self.assertFalse(term.agy_screen(text)["dialog"])


class Fake:
    """Claude question on a fake screen: keys move its cursor, type, check and confirm."""

    def __init__(self, options, multi=False, amend=False):
        self.o, self.multi, self.amend = options, multi, amend
        self.cur, self.typed, self.on, self.out, self.keys, self.field = 0, "", set(), None, [], False
        self.late = 0  # reads before a move shows
        self.dead = False

    def screen(self, tid=""):
        if self.late and self.keys:
            self.late -= 1
            return self.seen
        self.seen = self.draw()
        return self.seen

    def draw(self):
        if self.out is not None:
            return "─" * 40 + "\n❯ \n" + "─" * 40
        rows = []
        for i, l in enumerate(self.o):
            l = self.typed if self.typed and self._free(i) else "No, and tell Claude what to do differently" if self.field and l == "No" else l
            box = f"[{'✔' if i in self.on else ' '}] " if self.multi else ""
            rows.append(f" {'❯' if i == self.cur else ' '} {i + 1}. {box}{l}")
        if self.multi:
            rows += ["", f" {'❯' if self.cur == len(self.o) else ' '}    Submit"]
        foot = "enter to confirm" if self.multi or not self.amend else "tab to amend"
        return "\n".join(["─" * 40, " Bash command", "", " Which one?", "", *rows, "", f" {'' if self.field else foot + ' · '}esc to cancel"])

    def _free(self, i):
        return i < len(self.o) and self.o[i].startswith("Type something")

    def tmux(self, *a, **k):
        r = mock.Mock(returncode=0, stdout="")
        if a[0] != "send-keys":
            return r
        for key in a[3:]:
            self.keys.append(key)
            if self.dead and key == "Enter":
                continue
            n = len(self.o) + (1 if self.multi else 0)
            if key in ("Up", "Down"):
                self.cur = (self.cur + (1 if key == "Down" else -1)) % n
            elif key == "Tab" and self.amend:
                self.field = True
            elif key == "Escape":
                self.out = ("esc",)
            elif key == "Enter":
                if self.multi and self.cur < len(self.o):
                    self.on ^= {self.cur}
                elif self.multi:
                    self.out = ("submit", sorted(self.on), self.typed)
                else:
                    self.out = ("pick", self.o[self.cur], self.typed)
        return r

    def paste(self, tid, text):
        self.typed += text


class Answer(unittest.TestCase):
    def run_on(self, fake, **body):
        t = [1000.0]

        def sleep(s):
            t[0] += s
        clock = mock.Mock(wraps=term.time, sleep=sleep, time=lambda: t[0])
        with mock.patch.object(term, "_live", return_value="claude"), mock.patch.object(term, "_styled", fake.screen), mock.patch.object(term, "time", clock), \
                mock.patch.object(term, "tmux", fake.tmux), mock.patch.object(term, "_paste", fake.paste), mock.patch.object(term, "read_state", return_value={}):
            sig = body.pop("sig", None)
            return term.answer("t0000000a", sig if sig is not None else term.window("t0000000a")["sig"], **body)

    def test_pick(self):
        f = Fake(["Yes", "Yes, always", "No"])
        r = self.run_on(f, pick=2)
        self.assertEqual((f.out, r), (("pick", "No", ""), {"dlg": None}))

    def test_cursor_moved_only_for_a_menu(self):
        f = Fake(["Opus", "Sonnet", "Haiku"])
        r = self.run_on(f, pick=1, hold=True)
        self.assertIsNone(f.out)
        self.assertEqual(cur(r["dlg"]), "Sonnet")

    def test_nothing_sent_when_the_question_changed(self):
        f = Fake(["Yes", "No"])
        r = self.run_on(f, sig="0123456789abcdef", pick=0)
        self.assertEqual((f.keys, r["stale"], labels(r["dlg"])), ([], True, ["Yes", "No"]))
        f.out = ("esc",)
        self.assertEqual(self.run_on(f, sig="0123456789abcdef", text="hello"), {"dlg": None, "stale": True})
        self.assertEqual((f.keys, f.typed), ([], ""))

    def test_answered_while_a_countdown_runs(self):
        f, n = Fake(["Yes", "No"]), [90]
        draw = f.draw

        def tick():
            n[0] -= 1
            return draw().replace(" Which one?", f" ⚠ Claude Code will automatically block this request in {n[0] // 60}:{n[0] % 60:02d}, to avoid holding up an unattended session\n\n Which one?")
        f.draw = tick
        self.assertEqual((self.run_on(f, pick=1), f.out), ({"dlg": None}, ("pick", "No", "")))
        f.out, f.keys, f.dead = None, [], True
        self.assertIn("did not react", self.run_on(f, pick=1)["error"], "the time that runs is not a reaction")

    def test_check_then_submit(self):
        f = Fake(["Home", "Cart"], multi=True)
        r = self.run_on(f, pick=1)
        self.assertEqual([o["check"] for o in r["dlg"]["options"]], [False, True, None])
        self.run_on(f, pick=r["dlg"]["go"]["pick"])
        self.assertEqual(f.out, ("submit", [1], ""))

    def test_own_answer(self):
        f = Fake(["Alpha", "Beta", "Type something else"])
        self.run_on(f, text="Gamma\nshop")
        self.assertEqual(f.out, ("pick", "Type something else", "Gamma shop"), "one line: a line break would send it early")

    def test_refused_with_an_instruction(self):
        f = Fake(["Yes", "No"], amend=True)
        self.run_on(f, text="use another folder")
        self.assertEqual((f.field, f.out), (True, ("pick", "No", "use another folder")))

    def test_text_refused_where_nothing_takes_it(self):
        f = Fake(["Trust", "Exit"])
        r = self.run_on(f, text="hello")
        self.assertIn("choose an option", r["error"])
        self.assertEqual((f.keys, f.typed, f.out), ([], "", None))

    def test_slow_screen(self):
        """The cursor is confirmed on the chosen line before Enter, however late it is drawn."""
        f = Fake(["Yes", "Yes, always", "No"])
        f.late = 9
        self.run_on(f, pick=2)
        self.assertEqual((f.out, f.keys), (("pick", "No", ""), ["Down", "Down", "Enter"]))

    def test_no_reaction_is_said(self):
        f = Fake(["Yes", "No"])
        f.dead = True
        self.assertIn("did not react", self.run_on(f, pick=0)["error"])

    def test_unreadable_screen_became_a_question(self):
        """Keys meant for a raw screen do not answer the window that replaced it."""
        f = Fake(["Yes", "No"])
        r = self.run_on(f, sig="raw", key="Enter")
        self.assertEqual((f.keys, r["stale"], labels(r["dlg"])), ([], True, ["Yes", "No"]))

    def test_same_name_in_a_list_that_scrolled(self):
        was = [("Fix", "1 day"), ("Login", "2 days"), ("Fix", "3 days"), ("Cart", "4 days")]
        self.assertEqual(term._moved(was, [("Login", "2 days"), ("Fix", "3 days"), ("Cart", "4 days"), ("Fix", "9 days")], 2), 1)
        self.assertEqual(term._moved(was, [("Cart", "4 days"), ("Fix", "9 days"), ("Fix", "10 days")], 3), 0)
        self.assertIsNone(term._moved([("Fix", "")], [("Fix", ""), ("Fix", "")], 0), "two candidates: nothing chosen")

    def test_keys(self):
        f = Fake(["Yes", "No"])
        for bad in ("rm -rf", "Enter; ls", "C-", "F1", "", 3):
            self.assertIn("error", self.run_on(f, key=bad), bad)
        self.assertEqual(f.keys, [])
        self.run_on(f, key="Escape")
        self.assertEqual(f.out, ("esc",))
        self.assertIn("error", self.run_on(Fake(["Yes", "No"]), pick=7))


class Around(unittest.TestCase):
    def test_refused_turn_can_be_seen_as_stopped(self):
        """After an answer the state is busy with its old time (an interruption comes later than it), and stays Claude's."""
        s = {"state": "wait", "t": 50.0, "ask": True, "msg": "x"}
        with mock.patch.object(term, "read_state", return_value=s), mock.patch.object(term, "_agy_write") as w:
            self.assertEqual(term._answered("t0000000a", "claude", {"sig": "a"}, None), {"dlg": None})
        self.assertEqual(w.call_args[0][2], {"state": "busy", "t": 50.0, "ask": False, "msg": "", "agent": "Claude"})

    def whole(self, screens, alone=True, size=(120, 48)):
        """Runs _whole on a terminal whose screen depends on its height: {minimum rows: screen}."""
        win, keys = list(size), []
        shown = lambda tid="": raw(screens[max(h for h in screens if h <= win[1])])
        fake = mock.Mock(_win=lambda tid: list(win), _resize=lambda tid, c, r, most=500: win.__setitem__(slice(None), [c, min(r, most)]))
        with mock.patch.object(term, "SIZES", fake), mock.patch.object(term, "_alone", return_value=alone), mock.patch.object(term, "_styled", shown), \
                mock.patch.object(term, "press", lambda tid, k: keys.append(k)), mock.patch.object(term.time, "sleep"):
            who = "opencode" if any(n.startswith("oc") for n in screens.values()) else "claude"
            _, d = term._whole("t0000000b", who, shown(), dialog.read(who, shown()))
            tall = list(win)
            term._whole("t0000000b", who, "", None)
        return d, tall, win, keys

    def test_window_gets_the_height_it_lacks(self):
        d, tall, after, _ = self.whole({0: "claude-long", 107: "claude-perm-write"})
        self.assertEqual((d["cut"], tall, after), (0, [120, 107], [120, 48]), "and the terminal its usual one afterwards")
        d, tall, _, keys = self.whole({0: "oc-long", 400: "oc-perm-edit"})
        self.assertEqual((d["cut"], tall, keys), (0, [120, 432], ["C-f", "C-f"]))
        d, _, _, _ = self.whole({0: "claude-scrolled", 100: "claude-perm-write"})
        self.assertEqual(d["title"], "Create file")

    def test_size_of_a_terminal_someone_looks_at_is_left_alone(self):
        d, tall, after, keys = self.whole({0: "claude-long"}, alone=False)
        self.assertEqual((d["cut"], tall, after, keys), (55, [120, 48], [120, 48], []))

    def test_password_prompt(self):
        a, b = pty.openpty()
        try:
            tty = os.ttyname(b)
            self.assertFalse(term._secret(tty))
            m = termios.tcgetattr(b)
            m[3] &= ~termios.ECHO
            termios.tcsetattr(b, termios.TCSANOW, m)
            self.assertTrue(term._secret(tty), "sudo, ssh, getpass: no echo")
            m[3] &= ~termios.ICANON
            termios.tcsetattr(b, termios.TCSANOW, m)
            self.assertFalse(term._secret(tty), "an editor or a shell prompt draws what is typed itself")
            self.assertFalse(term._secret("/dev/nonexistent"))
        finally:
            os.close(a)
            os.close(b)


if __name__ == "__main__":
    unittest.main()
