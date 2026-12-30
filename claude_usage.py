"""Claude subscription usage (weekly and 5-hour limits) read from the Anthropic usage API with the Claude Code OAuth
token (~/.claude/.credentials.json), relu à chaque lecture et jamais rafraîchi ici. Cached 2 minutes because several
devices poll every minute."""
import datetime, json, os, threading, time, urllib.error, urllib.request

TTL = 120
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
_LOCK = threading.Lock()
_CACHE = {"t": 0, "res": None}


def _creds_file():
    return os.environ.get("DASH_CLAUDE_CREDENTIALS") or os.path.expanduser("~/.claude/.credentials.json")


def _parse(d):
    if not isinstance(d, dict):
        return {"error": "Claude usage returned an invalid response."}
    five, week = None, None
    for l in d.get("limits") or []:
        if not isinstance(l, dict):
            continue
        kind, group = l.get("kind"), l.get("group")
        pct, reset = l.get("percent"), l.get("resets_at") or ""
        if pct is None:
            continue
        try:
            pct = round(float(pct), 1)
        except (TypeError, ValueError):
            continue
        if kind == "session" or group == "session":
            if five is None:
                five = {"percent": pct, "resets_at": reset}
        elif kind == "weekly_all" or group == "weekly":
            if week is None:
                week = {"kind": "weekly_all", "group": "weekly", "percent": pct, "resets_at": reset, "active": True}
    if week is None and isinstance(d.get("seven_day"), dict):
        s = d["seven_day"]
        if s.get("utilization") is not None:
            week = {"kind": "weekly_all", "group": "weekly", "percent": round(float(s["utilization"]), 1),
                    "resets_at": s.get("resets_at") or "", "active": True}
    if five is None and isinstance(d.get("five_hour"), dict):
        f = d["five_hour"]
        if f.get("utilization") is not None:
            five = {"percent": round(float(f["utilization"]), 1), "resets_at": f.get("resets_at") or ""}
    if week is None:
        return {"error": "No weekly quota reported by Claude."}
    return {"limits": [week], "five_hour": five, "plan": "Claude", "at": time.time()}


def _fetch():
    try:
        with open(_creds_file()) as f:
            d = json.load(f)
        o = d.get("claudeAiOauth") or {}
        tok = o.get("accessToken")
        exp = o.get("expiresAt")
    except (OSError, ValueError, AttributeError):
        return {"error": "Claude Code is not signed in on this PC."}
    if not tok:
        return {"error": "Claude Code is not signed in on this PC."}
    try:
        if exp and float(exp) / 1000 <= time.time():
            return {"error": "Claude Code token expired: run `claude` on minisforum."}
    except (TypeError, ValueError):
        pass
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": "Bearer " + str(tok),
        "anthropic-beta": "oauth-2025-04-20",
        "Accept": "application/json",
        "User-Agent": "claude-code/2.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"error": "Claude token rejected or expired: run `claude` on minisforum."}
        return {"error": "Claude usage failed (HTTP %d)." % e.code}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"error": "Could not read Claude usage."}
    try:
        return _parse(json.loads(body))
    except ValueError:
        return {"error": "Claude usage returned invalid JSON."}


def _reset_passed(res):
    """True if a limit or the 5-hour window of the cached reading has already reset: its percentage no longer holds."""
    cuts = [l.get("resets_at") for l in (res or {}).get("limits") or [] if isinstance(l, dict)]
    cuts.append(((res or {}).get("five_hour") or {}).get("resets_at"))
    for cut in cuts:
        try:
            if cut and datetime.datetime.fromisoformat(cut.replace("Z", "+00:00")).timestamp() <= time.time():
                return True
        except (AttributeError, TypeError, ValueError):
            pass
    return False


def usage(fresh=False):
    with _LOCK:
        if fresh or not _CACHE["res"] or time.time() - _CACHE["t"] > TTL or _reset_passed(_CACHE["res"]):
            res = _fetch()
            if "error" in res and _CACHE["res"] and "error" not in _CACHE["res"] and not _reset_passed(_CACHE["res"]):
                res = dict(_CACHE["res"], stale=res["error"])
            _CACHE.update(t=time.time(), res=res)
        return _CACHE["res"]
