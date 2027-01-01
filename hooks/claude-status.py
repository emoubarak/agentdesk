#!/usr/bin/env python3
"""Claude Code hook: tells the dashboard what the session in one of its terminals is doing.

Writes <state>/<id>.json (state: busy, wait or done) and <state>/<id>.claude.json (conversation file, for the Chat view).
Does nothing outside a dashboard terminal (no DASH_TERM). Register it for the events listed in docs/instance.md.
"""
import json
import os
import re
import sys
import time

STATES = {"UserPromptSubmit": "busy", "PostToolUse": "busy", "PostToolUseFailure": "busy",
          "PermissionRequest": "wait", "Notification": "wait", "Stop": "done"}


def write(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def main():
    tid = os.environ.get("DASH_TERM", "")
    if not re.fullmatch(r"t[0-9a-f]{8}", tid):
        return
    folder = os.environ.get("DASH_TERM_STATE") or os.path.expanduser("~/.local/share/agentdesk/term")
    event = json.load(sys.stdin)
    name = event.get("hook_event_name", "")
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, tid)
    if event.get("transcript_path"):
        write(base + ".claude.json", {"transcript": event["transcript_path"], "session": event.get("session_id", ""), "t": time.time()})
    if name == "SessionEnd":
        try:
            os.remove(base + ".json")
        except OSError:
            pass
    elif name in STATES:
        # an idle reminder is not a question: the session stays "done"
        if name == "Notification" and event.get("notification_type") == "idle_prompt":
            return
        # the turn is over but commands it started still run: shown at once, notified later
        bg = [t for t in event.get("background_tasks") or [] if t.get("status", "running") == "running"] if name == "Stop" else []
        alone = bg and all(t.get("type") in ("shell", "monitor") for t in bg)
        write(base + ".json", {**({"bg": len(bg)} if alone else {}), "state": STATES[name], "t": time.time(), "agent": "Claude",
                               "msg": str(event.get("message") or "")[:300], "ask": STATES[name] == "wait"})


if __name__ == "__main__":
    main()
