"""Interrupting a running turn clears the busy state for every harness (Chat view stops showing "is working…")."""
import datetime, json, os, sqlite3, subprocess, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP = tempfile.mkdtemp(prefix="dashboard-interrupt-")
os.environ["DASH_CONFIG"] = os.devnull
for _k, _v in (("DASH_HOME", _TMP), ("DASH_DATA", os.path.join(_TMP, "data.json")), ("DASH_NO_SYNC", "1")):
    os.environ.setdefault(_k, _v)
sys.path.insert(0, ROOT)
import term  # noqa: E402


class InterruptState(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="interrupt-")
        self.old = term.STATE, term.PROJECTS, term.OC_DB
        term.STATE = os.path.join(self.dir, "state")
        term.PROJECTS = os.path.join(self.dir, "projects")
        os.makedirs(term.STATE, exist_ok=True)
        os.makedirs(term.PROJECTS, exist_ok=True)
        term._STOPPED.clear()
        term._SAID.clear()
        term._SENT.clear()

    def tearDown(self):
        term.STATE, term.PROJECTS, term.OC_DB = self.old
        term._STOPPED.clear()

    def busy(self, tid, agent):
        with open(os.path.join(term.STATE, tid + ".json"), "w") as f:
            json.dump({"state": "busy", "t": time.time() - 5, "msg": "", "ask": False, "agent": agent}, f)

    def state(self, tid):
        return term.read_state(tid).get("state", "")

    def test_interrupt_endpoint_clears_busy_for_every_harness(self):
        """POST /api/term/interrupt (or Esc in Chat) must not leave the state busy while the harness reports its own
        completion later (or never, for a queued/aborted turn)."""
        for i, who in enumerate(("claude", "opencode", "pi", "agy")):
            tid = "t000000%02x" % (0x10 + i)
            with self.subTest(who=who):
                self.busy(tid, who)
                with mock.patch.object(term, "agent_running", return_value=True), \
                        mock.patch.object(term, "chat_agent", return_value=who), \
                        mock.patch.object(term, "tmux", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                        mock.patch.object(term, "_screen", return_value=""), \
                        mock.patch.object(term.time, "sleep", lambda s: None):
                    self.assertTrue(term.interrupt(tid))
                self.assertNotEqual(self.state(tid), "busy", f"{who}: interrupted turn stays busy")

    def test_watcher_clears_busy_from_interrupted_conversation_for_every_harness(self):
        """Escape pressed in the terminal itself (no POST): the state watcher reads the interrupted last turn."""
        now = time.time()
        for i, who in enumerate(("claude", "pi", "agy", "opencode")):
            tid = "t000000%02x" % (0x20 + i)
            with self.subTest(who=who):
                self.busy(tid, who)
                dbf = os.path.join(self.dir, f"oc{i}.db")
                if who == "claude":
                    p = os.path.join(term.PROJECTS, f"s{i}.jsonl")
                    with open(p, "w") as f:
                        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]},
                                            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")}) + "\n")
                    with open(os.path.join(term.STATE, tid + ".claude.json"), "w") as f:
                        json.dump({"transcript": p, "session": f"s{i}"}, f)
                elif who == "pi":
                    p = os.path.join(self.dir, f"pi{i}.jsonl")
                    with open(p, "w") as f:
                        f.write(json.dumps({"type": "message", "id": "a", "message": {"role": "assistant", "content": [{"type": "text", "text": "partial"}], "stopReason": "aborted"}}) + "\n")
                    with open(os.path.join(term.STATE, tid + ".pi.json"), "w") as f:
                        json.dump({"session": p}, f)
                elif who == "agy":
                    conv = "11111111-1111-1111-1111-11111111%04d" % i
                    p = os.path.join(self.dir, "agy", "brain", conv, ".system_generated", "logs", "transcript_full.jsonl")
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p, "w") as f:
                        f.write(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "CANCELED", "content": "cut"}) + "\n")
                    with open(os.path.join(term.STATE, tid + ".agy.json"), "w") as f:
                        json.dump({"session": conv, "t": now}, f)
                else:
                    sid = "ses_interrupt%d" % i
                    db = sqlite3.connect(dbf)
                    db.execute("create table session_message(id text, session_id text, type text, seq integer, data text)")
                    db.execute("insert into session_message values('m1',?,'user',1,?)", (sid, json.dumps({"text": "do it"})))
                    db.execute("insert into session_message values('m2',?,'idle',2,?)", (sid, json.dumps({"outcome": "interrupted"})))
                    db.commit()
                    db.close()
                    with open(os.path.join(term.STATE, tid + ".opencode.json"), "w") as f:
                        json.dump({"session": sid, "t": now}, f)
                with mock.patch.object(term, "chat_agent", return_value=who), \
                        mock.patch.object(term, "host_of", return_value=""), \
                        mock.patch.object(term, "agy_pid", return_value=""), \
                        mock.patch.object(term, "agy_file", side_effect=lambda conv, host="": os.path.join(self.dir, "agy", "brain", conv, ".system_generated", "logs", "transcript_full.jsonl")), \
                        mock.patch.object(term, "OC_DB", dbf), \
                        mock.patch.object(term, "_list", return_value=[{"id": tid, "repo": "a/b", "kind": "shell", "pid": "", "host": "", "created": 1}]), \
                        mock.patch.object(term, "tabs", return_value={"order": [], "names": {}}):
                    row = term.find(tid)
                self.assertNotEqual(row["state"], "busy", f"{who}: interrupted conversation still busy")


if __name__ == "__main__":
    unittest.main()
