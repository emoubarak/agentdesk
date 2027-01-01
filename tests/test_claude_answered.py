"""A Claude permission prompt answered in the terminal stops being "waiting" on the next refresh."""
import datetime, json, os, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP = tempfile.mkdtemp(prefix="dashboard-answered-")
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in (("DASH_HOME", _TMP), ("DASH_DATA", os.path.join(_TMP, "data.json")), ("DASH_NO_SYNC", "1")):
    os.environ.setdefault(_k, _v)
sys.path.insert(0, ROOT)
import term  # noqa: E402

TID = "t00000077"
RULE = "─" * 60
PROMPT = "\n".join(["❯ fix the file", "", "● Bash(sed -i s/a/b/ f)", RULE, " Bash command", "", "   sed -i s/a/b/ f", "",
                    " Do you want to proceed?", " ❯ 1. Yes", "   2. No", ""])
ANSWERED = "\n".join(["❯ fix the file", "", "● Bash(sed -i s/a/b/ f)", "  ⎿  Running…", "", "✽ Cooking…",
                      RULE, "❯\u00a0", RULE, "  footer", ""])


class ClaudeAnswered(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="answered-")
        self.old = term.STATE, term.PROJECTS
        term.STATE = os.path.join(self.dir, "state")
        term.PROJECTS = os.path.join(os.path.realpath(self.dir), "projects")
        os.makedirs(term.STATE)
        os.makedirs(term.PROJECTS)
        term._STOPPED.clear()

    def tearDown(self):
        term.STATE, term.PROJECTS = self.old
        term._STOPPED.clear()

    def wait(self, age=10):
        with open(os.path.join(term.STATE, TID + ".json"), "w") as f:
            json.dump({"state": "wait", "t": time.time() - age, "msg": "Claude needs your permission", "ask": True,
                       "agent": "Claude"}, f)

    def refresh(self, screen):
        with mock.patch.object(term, "_screen", return_value=screen), \
                mock.patch.object(term, "chat_agent", return_value="claude"), \
                mock.patch.object(term, "host_of", return_value=""), \
                mock.patch.object(term, "agy_pid", return_value=""), \
                mock.patch.object(term, "_list", return_value=[{"id": TID, "repo": "a/b", "kind": "claude-ask", "pid": "", "host": "", "created": 1}]), \
                mock.patch.object(term, "tabs", return_value={"order": [], "names": {}}):
            row = term.find(TID)
            return row["state"], row["ask"], row["msg"], term.asking(TID)

    def test_unanswered_prompt_stays(self):
        self.wait()
        self.assertEqual(self.refresh(PROMPT), ("wait", True, "Claude needs your permission", True))

    def test_answered_prompt_clears(self):
        self.wait()
        self.assertEqual(self.refresh(ANSWERED), ("busy", False, "", False))

    def test_state_without_agent_name(self):
        """A hook of the owner's own may not write it: same rule, and the terminal stays Claude's."""
        self.wait()
        p = os.path.join(term.STATE, TID + ".json")
        with open(p) as f:
            d = json.load(f)
        del d["agent"]
        with open(p, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.refresh(ANSWERED), ("busy", False, "", False))
        self.assertEqual(term.read_state(TID)["agent"], "Claude")

    def test_answered_while_the_page_is_open(self):
        self.wait()
        self.assertEqual(self.refresh(PROMPT)[:2], ("wait", True))
        self.assertEqual(self.refresh(ANSWERED)[:2], ("busy", False))

    def test_prompt_not_drawn_yet(self):
        self.wait(age=0)
        self.assertEqual(self.refresh(ANSWERED)[:2], ("wait", True))

    def test_refused_prompt_is_not_left_busy(self):
        self.wait()
        p = os.path.join(term.PROJECTS, "s.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]},
                                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")}) + "\n")
        with open(os.path.join(term.STATE, TID + ".claude.json"), "w") as f:
            json.dump({"transcript": p, "session": "s"}, f)
        self.assertEqual(self.refresh(ANSWERED)[:2], ("", False))


if __name__ == "__main__":
    unittest.main()
