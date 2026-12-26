#!/usr/bin/env python3
"""Start the dashboard on synthetic data in a temporary folder: no GitHub token, no calendar, no network.

    python3 demo/run.py [port]
"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="agentdesk-demo-")
os.environ.update(DASH_CONFIG=os.devnull, DASH_HOME=TMP, DASH_NO_SYNC="1", DASH_TMUX=f"agentdesk-demo-{os.getpid()}",
                  DASH_LOCAL_TERMINALS="1", DASH_REPOS_DIR=os.path.join(TMP, "repos"), GITHUB_TOKEN="demo",
                  DASH_AGENTS=os.path.join(TMP, "agents.json"),
                  HOST="127.0.0.1", PORT=sys.argv[1] if len(sys.argv) > 1 else "8765")
sys.path.insert(0, ROOT)
import server  # noqa: E402


def day(n):
    return (dt.date.today() + dt.timedelta(days=n)).isoformat()


def stamp(n):
    return day(n) + "T09:00:00Z"


def issue(repo, n, title, labels=(), due=None, age=2):
    colors = {"status:in-progress": "fbca04", "status:to-review": "a371f7", "prio:high": "d73a4a", "ai-only": "2da44e", "bug": "d73a4a"}
    return {"n": n, "title": title, "body": f"**Due:** {day(due)}" if due is not None else "", "url": f"https://github.com/{repo}/issues/{n}",
            "created": stamp(-20), "updated": stamp(-age), "repo": repo, "author": "demo",
            "labels": [{"name": x, "color": colors.get(x, "8e8e93")} for x in labels]}


def repo(name, issues):
    full = "demo/" + name
    return {"full": full, "name": name, "desc": "Demo project", "url": "https://github.com/" + full, "private": False,
            "archived": False, "fork": False, "pushed": stamp(-1), "hasIssues": True, "canWrite": True, "open": len(issues),
            "issues": issues}


REPOS = [
    repo("web-shop", [issue("demo/web-shop", 12, "Checkout: card errors are not shown to the buyer", ["prio:high", "status:to-review", "bug"], 1),
                      issue("demo/web-shop", 11, "Add a delivery date estimate on the product page", ["status:in-progress", "ai-only"], 3),
                      issue("demo/web-shop", 9, "Compress product photos at upload", ["ai-only"])]),
    repo("mobile-app", [issue("demo/mobile-app", 31, "Keep the session after an app update", ["status:in-progress"], -1),
                        issue("demo/mobile-app", 28, "Dark mode for the settings screen")]),
    repo("infra", [issue("demo/infra", 7, "Restore test for the nightly database backup", ["prio:high"], 5),
                   issue("demo/infra", 4, "Renew the staging certificate automatically")]),
]
TREE = {"viewer": "demo", "owners": [{"login": "demo", "name": "demo", "me": True, "avatar": "", "canCreate": True, "repos": REPOS}],
        "prs": [], "at": int(time.time() * 1000)}
NOW = int(time.time())
DEMO_TERMS = [
    {"id": "tdemo0001", "repo": "demo/web-shop", "kind": "opencode", "agent": "opencode", "name": "web-shop #12",
     "created": NOW - 900, "state": "busy", "t": NOW - 30, "msg": "Running checkout tests", "unseen": False, "host": ""},
    {"id": "tdemo0002", "repo": "demo/mobile-app", "kind": "agy", "agent": "Antigravity", "name": "mobile-app #31",
     "created": NOW - 2400, "state": "wait", "t": NOW - 120, "msg": "Ready for review before push", "unseen": True, "host": ""},
]
DEMO_EVENTS = [
    {"uid": "demo-1", "title": "Release review: web-shop v2.4", "start": day(0) + "T10:00:00", "end": day(0) + "T10:45:00", "allDay": False, "cal": "Projects"},
    {"uid": "demo-2", "title": "Staging backup drill", "start": day(1) + "T14:00:00", "end": day(1) + "T15:00:00", "allDay": False, "cal": "Projects"},
    {"uid": "demo-3", "title": "Mobile QA checkpoint", "start": day(2) + "T11:00:00", "end": day(2) + "T11:30:00", "allDay": False, "cal": "Projects"},
]
server.GH.tree = lambda *a, **k: json.loads(json.dumps(TREE))
server.GH.closed_recent = lambda *a, **k: {"since": day(-7), "issues": []}
server.term.sessions = lambda *a, **k: json.loads(json.dumps(DEMO_TERMS))
server.SYNC.events = lambda a, b: {"enabled": True, "events": json.loads(json.dumps(DEMO_EVENTS)), "calendars": [{"id": "Projects", "name": "Projects", "color": "#0a84ff"}]}

if __name__ == "__main__":
    print(f"Demo: http://127.0.0.1:{os.environ['PORT']}  (Ctrl+C stops it)")
    try:
        server.ThreadingHTTPServer((server.HOST, server.PORT), server.Handler).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.term.tmux("kill-server")
        shutil.rmtree(TMP, ignore_errors=True)
