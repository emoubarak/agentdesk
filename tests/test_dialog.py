"""Windows of the agents read from their real screens (tests/screens: tmux capture-pane -e), and answered from the Chat view."""
import os
import sys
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
        self.drift = None

    def screen(self, tid=""):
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

    def test_keys(self):
        f = Fake(["Yes", "No"])
        for bad in ("rm -rf", "Enter; ls", "C-", "F1", "", 3):
            self.assertIn("error", self.run_on(f, key=bad), bad)
        self.assertEqual(f.keys, [])
        self.run_on(f, key="Escape")
        self.assertEqual(f.out, ("esc",))
        self.assertIn("error", self.run_on(Fake(["Yes", "No"]), pick=7))


if __name__ == "__main__":
    unittest.main()
