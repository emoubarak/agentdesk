"""Text of a notification: subject of the conversation, result and what is asked of the user."""
import json, os, sys, tempfile, threading, time, unittest
from unittest import mock

os.environ.setdefault("DASH_CONFIG", os.devnull)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import term  # noqa: E402

TID = "t0000a0e1"


def user(t):
    return {"type": "user", "uuid": "u" + t[:5], "message": {"role": "user", "content": t}}


def said(t):
    return {"type": "assistant", "uuid": "a" + t[:5], "message": {"role": "assistant", "id": "m" + t[:5], "content": [{"type": "text", "text": t}]}}


class NoteText(unittest.TestCase):
    def test_result_and_decision(self):
        a = "**Report ready**: [read it](https://x.y/z).\n\n| a | b |\n|---|---|\n\nÀ toi :\n1. **Send it?** Yes, after reading.\n\nPour info : nothing."
        self.assertEqual(term.note_text(a), ("Report ready: read it.", "Send it? Yes, after reading."))
        self.assertEqual(term.note_text("Done.\n\nYour call: merge or wait"), ("Done.", "merge or wait"))

    def test_final_question(self):
        self.assertEqual(term.note_text("Two ways exist.\n\nThe first is simpler. Shall I do it?"), ("Two ways exist.", "Shall I do it?"))
        self.assertEqual(term.note_text("All tests pass."), ("All tests pass.", ""))
        self.assertEqual(term.note_text("```\ncode\n```"), ("", ""))

    def test_long_text_is_cut_cleanly(self):
        r, _ = term.note_text("First sentence that is long enough to stand on its own here, really. " + "word " * 80)
        self.assertEqual(r, "First sentence that is long enough to stand on its own here, really.")
        r, _ = term.note_text("word " * 80)
        self.assertTrue(r.endswith("word…") and len(r) <= 171)


class Note(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "projects", "p", "c.jsonl")
        os.makedirs(os.path.dirname(self.file))
        for k, v in (("STATE", self.tmp.name), ("PROJECTS", os.path.realpath(os.path.join(self.tmp.name, "projects"))), ("SOCK", "dashtest-note")):
            p = mock.patch.object(term, k, v)
            p.start()
            self.addCleanup(p.stop)
        with open(os.path.join(self.tmp.name, TID + ".claude.json"), "w") as f:
            json.dump({"transcript": self.file, "session": "c"}, f)

    def add(self, *rows):
        with open(self.file, "a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))

    def test_a_subagent_report_is_not_the_request(self):
        report = {"type": "user", "uuid": "g1", "isMeta": True, "origin": {"kind": "peer", "from": "a1", "name": "Explore"}, "message": {
            "content": 'Another Claude session sent a message:\n<agent-message from="a1">\nFound it.\n</agent-message>\n\nNot typed by your user.'}}
        self.add(user("Check the SEO of my repos"), said("I delegate."), report)
        self.assertEqual(term.note(TID, 0), {"subject": "Check the SEO of my repos", "result": "", "ask": ""}, "the answer to the report is not written yet")
        self.add(said("All good."))
        self.assertEqual(term.note(TID, 0)["result"], "All good.")

    def test_title_of_the_conversation_else_the_request(self):
        self.add(user("Check the SEO of my repos"), said("Done."))
        self.assertEqual(term.note(TID, 0), {"subject": "Check the SEO of my repos", "result": "Done.", "ask": ""})
        self.add({"type": "ai-title", "aiTitle": "SEO audit"})
        self.assertEqual(term.note(TID, 0)["subject"], "SEO audit")
        self.add({"type": "custom-title", "customTitle": "My audit"}, {"type": "ai-title", "aiTitle": "SEO audit"})
        self.assertEqual(term.note(TID, 0)["subject"], "My audit")

    def test_waits_for_an_answer_written_after_the_hook(self):
        self.add(user("Go"))
        threading.Timer(.4, lambda: self.add(said("Late answer."))).start()
        self.assertEqual(term.note(TID, 3)["result"], "Late answer.")

    def test_no_old_answer_for_a_turn_without_text(self):
        self.add(user("One"), said("Old answer."), user("Two"))
        t = time.time()
        self.assertEqual(term.note(TID, 0)["result"], "")
        self.assertLess(time.time() - t, 1.5)


if __name__ == "__main__":
    unittest.main()
