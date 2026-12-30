"""The terminal switches to Chat only after a first non-command message, not a slash command."""
import json
import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _function(src, name):
    """Return the source of `function name(...) { ... }` (optionally async) from index.html."""
    marker = f"function {name}("
    i = src.find(marker)
    if i < 0:
        raise AssertionError(f"function {name} not found in index.html")
    if src[max(0, i - 6):i] == "async ":
        i -= 6
    depth, j = 0, src.find("{", i)
    start = j
    while j < len(src):
        ch = src[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    raise AssertionError(f"unclosed function {name}")


class ChatFirstCommand(unittest.TestCase):
    def _run(self, driver):
        with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
            html = f.read()
        funcs = "\n".join(_function(html, n) for n in (
            "tcompSend", "tcompFlush", "tchatFirst", "ttyped",
        ))
        js = funcs + "\n" + r"""
const tView = {};
const TS = [
  { id: "t1", kind: "claude-ask", chat: true },
  { id: "t2", kind: "shell", chat: false },
];
const AGENTN = { "claude-ask": "Claude" };
const TM = new Map([
  ["t1", { id: "t1", ws: { readyState: 1 }, term: { paste() {} } }],
  ["t2", { id: "t2", ws: { readyState: 1 }, term: { paste() {} } }],
]);
const tViewSave = () => {};
const paintTerm = () => {};
const matchMedia = () => ({ matches: false });
const CM = new Map();
const tDraft = {};
const sessionStorage = {};
const saveDraft = () => {};
const tcompFit = () => {};
const tclaim = () => {};
const toast = () => {};
const tkeyBytes = () => {};
const setTimeout = fn => fn();
let taVal = "";
let curId = "t1";
const tcompTa = () => ({ value: taVal, dataset: { id: curId } });
const curTid = () => curId;
const reset = () => { for (const k of Object.keys(tView)) delete tView[k]; };
const out = {};
// Composer (phone/desktop band): slash command first does not open Chat, then a normal message does.
reset();
taVal = "/model sonnet"; curId = "t1";
tcompSend();
out.composerSlash = tView.t1 || "";
taVal = "Hello"; curId = "t1";
tcompSend();
out.composerNormal = tView.t1 || "";
// Terminal typing: same rule for a slash command typed directly, including leading spaces.
reset();
const ty1 = TM.get("t1");
for (const ch of "  /compact\r") ttyped(ty1, ch);
out.typedSlash = tView.t1 || "";
for (const ch of "Claude, help me\r") ttyped(ty1, ch);
out.typedNormal = tView.t1 || "";
// A shell terminal never opens Chat.
reset();
taVal = "ls"; curId = "t2";
tcompSend();
out.shellUnchanged = tView.t2 || "";
console.log(JSON.stringify(out));
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip())

    def test_slash_command_does_not_switch_to_chat_but_next_message_does(self):
        got = self._run("")
        self.assertEqual(got["composerSlash"], "", "a slash command from the composer keeps the terminal view")
        self.assertEqual(got["composerNormal"], "chat", "the first normal message opens the Chat view")
        self.assertEqual(got["typedSlash"], "", "a slash command typed in the terminal keeps the terminal view")
        self.assertEqual(got["typedNormal"], "chat", "the first normal message typed in the terminal opens the Chat view")
        self.assertEqual(got["shellUnchanged"], "", "a shell terminal stays in the terminal view")


if __name__ == "__main__":
    unittest.main()
