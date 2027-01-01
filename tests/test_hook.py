"""The shipped Claude Code hook writes the state files the server reads, and nothing outside a dashboard terminal."""
import json, os, subprocess, sys, tempfile, unittest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "claude-status.py")


class Hook(unittest.TestCase):
    def run_hook(self, folder, tid, **event):
        env = {"PATH": os.environ.get("PATH", ""), "DASH_TERM": tid, "DASH_TERM_STATE": folder}
        subprocess.run([sys.executable, HOOK], input=json.dumps(event), text=True, env=env, check=True, timeout=10)

    def read(self, folder, name):
        with open(os.path.join(folder, name)) as f:
            return json.load(f)

    def test_state_and_conversation(self):
        with tempfile.TemporaryDirectory() as d:
            self.run_hook(d, "t0000000a", hook_event_name="UserPromptSubmit", transcript_path="/x/a.jsonl", session_id="s1")
            self.assertEqual(self.read(d, "t0000000a.json")["state"], "busy")
            self.assertEqual(self.read(d, "t0000000a.claude.json")["session"], "s1")
            self.run_hook(d, "t0000000a", hook_event_name="PermissionRequest", message="Run a command?")
            self.assertTrue(self.read(d, "t0000000a.json")["ask"])
            self.run_hook(d, "t0000000a", hook_event_name="Stop")
            self.run_hook(d, "t0000000a", hook_event_name="Notification", notification_type="idle_prompt")
            self.assertEqual(self.read(d, "t0000000a.json")["state"], "done")
            self.run_hook(d, "t0000000a", hook_event_name="SessionEnd")
            self.assertFalse(os.path.exists(os.path.join(d, "t0000000a.json")))

    def test_end_with_commands_still_running(self):
        """The turn is over: "done" at once, with the number of commands left."""
        shell, agent = {"type": "shell", "status": "running", "command": "make"}, {"type": "subagent", "status": "running"}
        with tempfile.TemporaryDirectory() as d:
            for tasks, bg in (([shell, shell], 2), ([shell, {**shell, "status": "completed"}], 1), ([shell, agent], None), ([], None)):
                self.run_hook(d, "t0000000a", hook_event_name="Stop", background_tasks=tasks)
                s = self.read(d, "t0000000a.json")
                self.assertEqual((s["state"], s.get("bg")), ("done", bg))

    def test_outside_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            self.run_hook(d, "", hook_event_name="Stop")
            self.assertEqual(os.listdir(d), [])
