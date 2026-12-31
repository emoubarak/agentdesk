"""Codex (ChatGPT plan) usage read with `codex app-server`, method account/rateLimits/read: the CLI keeps its own login
fresh. The windows depend on the plan: 5 hours and week on the larger ones, a single month on Go."""
import json, os, shutil, subprocess, threading, time
import plan_usage

TIMEOUT = 20
DAY = 1440  # minutes


def _codex_bin():
    return os.environ.get("DASH_CODEX_BIN") or shutil.which("codex") or os.path.expanduser("~/.local/bin/codex")


def _parse(d):
    if not isinstance(d, dict):
        return {"error": "Codex usage returned an invalid response."}
    by_id = d.get("rateLimitsByLimitId")
    rl = (by_id.get("codex") if isinstance(by_id, dict) else None) or d.get("rateLimits")
    if not isinstance(rl, dict):
        return {"error": "Codex usage returned an invalid response."}
    five = week = month = None
    for w in (rl.get("primary"), rl.get("secondary")):
        if not isinstance(w, dict):
            continue
        try:
            m = {"percent": round(float(w["usedPercent"]), 1), "resets_at": plan_usage.iso(w.get("resetsAt"))}
            mins = float(w["windowDurationMins"])
        except (KeyError, TypeError, ValueError):
            continue
        if mins < DAY:
            five = m
        elif mins <= 14 * DAY:
            week = dict(m, kind="weekly_all", group="weekly", active=True)
        else:
            month = dict(m, days=round(mins / DAY))
    if week is None and month is None:
        return {"error": "No weekly or monthly quota reported by Codex."}
    if week is None:
        return {"limits": [dict(month, kind="monthly", group="monthly", active=True)], "five_hour": five,
                "plan": "Codex", "at": time.time()}
    return {"limits": [week], "five_hour": five, "monthly": month, "plan": "Codex", "at": time.time()}


def _error(err):
    msg = str((err.get("message") if isinstance(err, dict) else err) or "")
    if "authentication required" in msg:
        return {"error": "Codex is not signed in with a ChatGPT plan on this PC: run `codex login`."}
    return {"error": "Codex usage failed: " + (msg[:200] or "unknown error") + "."}


def _fetch():
    cmd = _codex_bin()
    if not os.path.isfile(cmd):
        return {"error": "Codex CLI (`codex`) not found on this PC."}
    try:
        p = subprocess.Popen([cmd, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", cwd=os.path.expanduser("~"))
    except OSError:
        return {"error": "Could not run `codex app-server`."}
    late = threading.Event()
    timer = threading.Timer(TIMEOUT, lambda: (late.set(), p.kill()))
    timer.start()

    def send(o):
        p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()
    try:
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "agentdesk", "version": "1"}}})
        for line in p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("id") not in (1, 2) or "method" in d:
                continue
            if d.get("error"):
                return _error(d["error"])
            if d["id"] == 2:
                return _parse(d.get("result"))
            send({"method": "initialized"})
            send({"id": 2, "method": "account/rateLimits/read"})
    except OSError:
        pass
    finally:
        timer.cancel()
        p.kill()
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass
        p.wait()
    return {"error": "Codex usage timed out." if late.is_set() else "Codex stopped before giving its usage."}


usage = plan_usage.Reader(lambda: _fetch())
