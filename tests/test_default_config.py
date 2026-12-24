"""With no settings at all, nothing skips the agents' permission prompts and no optional part is on."""
import json, os, re, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = """
import json, re, server, term
page = server.page().decode()
print(json.dumps({"programs": term.PROGRAMS, "bypass": term.bypass_args(), "remote": term.remote_config(),
                  "claude": server.claude_cmd({"repo": "a/b", "n": 1, "title": "t"}),
                  "agy": server.agy_cmd({"repo": "a/b", "n": 1, "title": "t"}, "/tmp"),
                  "cfg": json.loads(re.search(r"Object\\.assign\\(\\{labels.*?\\},(\\{.*?\\})\\);", page).group(1))}))
"""


class Defaults(unittest.TestCase):
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "DASH_CONFIG": os.devnull}
            out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        r = json.loads(out.stdout)
        self.assertEqual(r["bypass"], [])
        flags = " ".join([*r["programs"].values(), *r["claude"], *r["agy"]])
        self.assertNotIn("--dangerously-skip-permissions", flags)
        self.assertNotIn("--auto", flags)
        self.assertIsNone(r["remote"])
        cfg = r["cfg"]
        self.assertEqual((cfg["agent"], cfg["bypass"], cfg["loop"], cfg["usage"], cfg["hub"]), ("claude-ask", False, False, False, ""))

    def test_runs_isolated(self):
        """`python -I term.py` (schedulers, alert scripts) drops the script folder from sys.path."""
        with tempfile.TemporaryDirectory() as d:
            env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "DASH_CONFIG": os.devnull}
            out = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "term.py")], cwd=d, env=env,
                                 capture_output=True, text=True, timeout=30)
        self.assertIn("usage: term.py", out.stderr)

    def test_name(self):
        probe = "import server; print(server.page().decode()); print(server.manifest().decode())"
        with tempfile.TemporaryDirectory() as d:
            env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "DASH_CONFIG": os.devnull, "DASH_NAME": "Board"}
            out = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        for part in ("<title>Board</title>", 'class="bname">Board<', '+"Board"};', '"short_name": "Board"'):
            self.assertIn(part, out.stdout)
        self.assertNotIn("<title>agentdesk</title>", out.stdout)
