"""Antigravity plan usage (weekly and 5 hour limits) read with `agy usage --json`. Cached 2 minutes because several
devices poll every minute."""
import datetime, json, os, shutil, subprocess, threading, time

TTL = 120
_LOCK = threading.Lock()
_CACHE = {"t": 0, "res": None}


def _agy_bin():
    return os.environ.get("DASH_AGY_BIN") or shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")


def _parse_agy(d):
    if not isinstance(d, dict) or d.get("status") != "SUCCESS":
        err = (d.get("error") if isinstance(d, dict) else "") or "Could not read Antigravity usage."
        return {"error": str(err)}
    groups = ((d.get("command") or {}).get("data") or {}).get("groups") or []
    limits, five_hour = [], None
    for g in groups:
        gname = g.get("name") or ""
        for b in g.get("buckets") or []:
            rem = b.get("remaining_fraction")
            if rem is None:
                continue
            try:
                used = round(max(0.0, min(1.0, 1.0 - float(rem))) * 100, 1)
            except (TypeError, ValueError):
                continue
            bid, win, reset = str(b.get("id") or ""), b.get("window"), b.get("reset_time") or ""
            if win == "weekly":
                kind = "weekly_all" if bid == "gemini-weekly" else (bid or "weekly")
                limits.append({"kind": kind, "group": "weekly", "percent": used, "resets_at": reset,
                               "model": gname, "active": bid == "gemini-weekly" or bool(reset)})
            elif win == "5h" and (bid == "gemini-5h" or five_hour is None):
                five_hour = {"percent": used, "resets_at": reset}
    if not limits:
        return {"error": "No weekly quota reported by Antigravity."}
    return {"limits": limits, "five_hour": five_hour, "plan": "Antigravity", "at": time.time()}


def _fetch():
    cmd = _agy_bin()
    if not cmd or not os.path.isfile(cmd):
        return {"error": "Antigravity CLI (`agy`) not found on this PC."}
    try:
        r = subprocess.run([cmd, "usage", "--json"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"error": "Antigravity usage timed out."}
    except OSError:
        return {"error": "Could not run `agy usage --json`."}
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        return {"error": (msg[-1] if msg else "Antigravity usage failed (exit %d)." % r.returncode)}
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return {"error": "Antigravity usage returned invalid JSON."}
    return _parse_agy(d)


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
