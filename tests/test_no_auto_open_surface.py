"""Files are previewed in the Chat view: agents no longer open them automatically on the Surface."""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(ROOT, "termbin", "ouvre-dossier")
sys.path.insert(0, ROOT)
import term  # noqa: E402


class NoAutoOpenSurface(unittest.TestCase):
    def setUp(self):
        self.assertTrue(os.path.isfile(WRAPPER), "termbin/ouvre-dossier wrapper is missing")
        self.assertTrue(os.access(WRAPPER, os.X_OK), "termbin/ouvre-dossier is not executable")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "calls.log")
        self.real = os.path.join(self.tmp.name, "realbin")
        os.mkdir(self.real)
        exe = os.path.join(self.real, "ouvre-dossier")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nprintf 'ARG:%s\\n' \"$@\" >> " + shlex.quote(self.log) + "\n")
        os.chmod(exe, 0o755)
        # The dashboard's termbin comes first in PATH, as in term.create and the remote script.
        self.path = os.pathsep.join([os.path.join(ROOT, "termbin"), self.real, os.environ.get("PATH", "/usr/bin:/bin")])
        self.chain = os.path.join(self.tmp.name, "chain.py")
        with open(self.chain, "w", encoding="utf-8") as f:
            f.write(
                "import ctypes, subprocess, sys\n"
                "libc = ctypes.CDLL(None)\n"
                "libc.prctl(15, sys.argv[1].encode(), 0, 0, 0)\n"
                "r = subprocess.run(sys.argv[2:])\n"
                "sys.exit(r.returncode)\n"
            )

    def _reset_log(self):
        if os.path.exists(self.log):
            os.unlink(self.log)

    def _calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return f.read().splitlines()

    def _run_chain(self, agent, helpers, *args, extra_env=None):
        cmd = [sys.executable, self.chain, agent]
        for name in helpers:
            cmd += [sys.executable, self.chain, name]
        cmd += ["ouvre-dossier", *args]
        env = dict(os.environ, PATH=self.path)
        env.pop("DASH_AGENT_PROGS", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)

    def test_agent_auto_open_is_suppressed_through_shells_and_helpers(self):
        for agent in ("claude", "opencode", "agy", "pi"):
            for helpers in ((), ("sh",), ("opencode-pty", "sh")):
                self._reset_log()
                path = "/home/dev/out/report v2.md"
                r = self._run_chain(agent, helpers, path)
                self.assertEqual(r.returncode, 0, (agent, helpers, r.stderr))
                self.assertIn(path, r.stdout, "the path stays visible in the terminal")
                self.assertEqual(self._calls(), [], f"{agent} via {helpers}: file must not open automatically")

    def test_explicit_ouvrir_from_agent_still_opens_and_is_stripped(self):
        for agent in ("claude", "opencode", "agy", "pi"):
            self._reset_log()
            path = "/home/dev/out/report v2.md"
            r = self._run_chain(agent, ("opencode-pty", "sh"), "--ouvrir", path)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self._calls(), ["ARG:" + path],
                             "--ouvrir is a wrapper-owned flag, never forwarded to the real tool")

    def test_call_typed_by_hand_still_opens(self):
        self._reset_log()
        path = "/home/dev/out/report v2.md"
        r = self._run_chain("tmux", (), path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), ["ARG:" + path])

    def test_configured_agent_program_names_are_matched(self):
        custom = "my-custom-agent-verylong other-agent"
        self._reset_log()
        path = "/home/dev/out/report v2.md"
        r = self._run_chain("my-custom-agent-verylong", ("sh",), path, extra_env={"DASH_AGENT_PROGS": custom})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(path, r.stdout)
        self.assertEqual(self._calls(), [], "a renamed agent from DASH_PROGRAMS is still suppressed")
        self._reset_log()
        r = self._run_chain("claude", ("sh",), path, extra_env={"DASH_AGENT_PROGS": custom})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), ["ARG:" + path], "names not configured are not treated as agents")

    def test_wrapper_is_first_on_local_and_remote_dashboard_paths(self):
        class R:
            returncode = 0
            stdout = ""
            stderr = ""

        calls = []

        def fake_run(cmd, **kw):
            calls.append(list(cmd))
            return R()

        env = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
        with mock.patch.dict(os.environ, {"DASH_SCOPE": "0"}), \
                mock.patch.object(term.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(term, "snapshot", lambda: None):
            term.create("a/b", self.tmp.name, "shell", env)
        new_session = next(c for c in calls if "new-session" in c)
        local_path = next(a[len("PATH="):] for a in new_session if a.startswith("PATH="))
        self.assertEqual(local_path.split(os.pathsep)[0], term.TERMBIN)
        self.assertTrue(os.path.isfile(os.path.join(local_path.split(os.pathsep)[0], "ouvre-dossier")))
        self.assertIn("DASH_AGENT_PROGS=" + term._agent_progs(), new_session)

        old_home, old_view, old_state = term.LOCAL_HOME, term.REMOTE_VIEW, term.STATE
        try:
            term.LOCAL_HOME = os.path.realpath(ROOT)
            term.REMOTE_VIEW = "/mnt/dash-home"
            term.STATE = os.path.join(term.LOCAL_HOME, ".term-state")
            script = term._remote_script("shell", "a/b", ROOT, "t00000001")
            rbin = term._to_remote_view(term.TERMBIN)
        finally:
            term.LOCAL_HOME, term.REMOTE_VIEW, term.STATE = old_home, old_view, old_state
        self.assertIn("PATH=" + shlex.quote(rbin) + ":", script)
        self.assertTrue(rbin.endswith("/termbin"))
        self.assertIn("BROWSER=" + shlex.quote(rbin + "/xdg-open"), script)
        self.assertIn("DASH_AGENT_PROGS=" + shlex.quote(term._agent_progs()), script)

    def test_configured_programs_reach_terminals(self):
        custom = {**term.PROGRAMS, "claude": "my-claude --ask", "claude-ask": "my-claude"}
        with mock.patch.object(term, "PROGRAMS", custom):
            names = term._agent_progs().split()
            self.assertIn("my-claude", names)
            self.assertNotIn("claude", names)

            class R:
                returncode = 0
                stdout = ""
                stderr = ""

            calls = []

            def fake_run(cmd, **kw):
                calls.append(list(cmd))
                return R()

            with mock.patch.dict(os.environ, {"DASH_SCOPE": "0"}), \
                    mock.patch.object(term.subprocess, "run", side_effect=fake_run), \
                    mock.patch.object(term, "snapshot", lambda: None):
                term.create("a/b", self.tmp.name, "shell", {"PATH": "/usr/bin:/bin"})
            new_session = next(c for c in calls if "new-session" in c)
            self.assertIn("DASH_AGENT_PROGS=" + term._agent_progs(), new_session)

            old_home, old_view, old_state = term.LOCAL_HOME, term.REMOTE_VIEW, term.STATE
            try:
                term.LOCAL_HOME = os.path.realpath(ROOT)
                term.REMOTE_VIEW = "/mnt/dash-home"
                term.STATE = os.path.join(term.LOCAL_HOME, ".term-state")
                script = term._remote_script("shell", "a/b", ROOT, "t00000001")
            finally:
                term.LOCAL_HOME, term.REMOTE_VIEW, term.STATE = old_home, old_view, old_state
            self.assertIn("DASH_AGENT_PROGS=" + shlex.quote(term._agent_progs()), script)


if __name__ == "__main__":
    unittest.main()
