"""Files are previewed in the Chat view: agents no longer open them automatically on the Surface."""
import ctypes
import os
import shlex
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(ROOT, "termbin", "ouvre-dossier")
PR_SET_NAME = 15
PR_GET_NAME = 16


class NoAutoOpenSurface(unittest.TestCase):
    def setUp(self):
        self.assertTrue(os.path.isfile(WRAPPER), "termbin/ouvre-dossier wrapper is missing")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = os.path.join(self.tmp.name, "calls.log")
        real = os.path.join(self.tmp.name, "realbin")
        os.mkdir(real)
        exe = os.path.join(real, "ouvre-dossier")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(self.log) + "\n")
        os.chmod(exe, 0o755)
        self.path = os.pathsep.join([os.path.join(ROOT, "termbin"), real, os.environ.get("PATH", "/usr/bin:/bin")])

    def _comm(self, name=None):
        libc = ctypes.CDLL(None)
        buf = ctypes.create_string_buffer(16)
        libc.prctl(PR_GET_NAME, buf, 0, 0, 0)
        old = buf.value
        if name is not None:
            libc.prctl(PR_SET_NAME, ctypes.c_char_p(name), 0, 0, 0)
        return old

    def _run(self, *args, comm=b"claude"):
        old = self._comm(comm)
        try:
            return subprocess.run([WRAPPER, *args], env=dict(os.environ, PATH=self.path),
                                  capture_output=True, text=True, timeout=10)
        finally:
            self._comm(old)

    def _calls(self):
        if not os.path.exists(self.log):
            return ""
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def test_agent_call_does_not_open_file_automatically(self):
        for comm in (b"claude", b"opencode", b"agy", b"pi"):
            r = self._run("/home/dev/out/report.md", comm=comm)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("/home/dev/out/report.md", r.stdout, "the path stays visible in the terminal")
            self.assertEqual(self._calls(), "", f"{comm.decode()} call must not open the file on the Surface")

    def test_explicit_open_flag_still_opens(self):
        r = self._run("--ouvrir", "/home/dev/out/report.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--ouvrir /home/dev/out/report.md", self._calls())

    def test_call_typed_by_hand_still_opens(self):
        r = self._run("/home/dev/out/report.md", comm=b"bash")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/home/dev/out/report.md", self._calls())


if __name__ == "__main__":
    unittest.main()
