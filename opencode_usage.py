"""OpenCode Go subscription usage (rolling 5-hour, weekly and monthly limits) read from the OpenCode usage endpoint
with the Go credential stored by OpenCode (or OPENCODE_GO_API_KEY / OPENCODE_API_KEY). Cached 2 minutes because
several devices poll every minute."""
import datetime, json, os, sqlite3, threading, time, urllib.error, urllib.parse, urllib.request

TTL = 120
USAGE_URL = "https://opencode.ai/zen/go/v1/usage"
_LOCK = threading.Lock()
_CACHE = {"t": 0, "res": None}


def _db_path():
    return os.environ.get("DASH_OPENCODE_DB") or os.path.expanduser("~/.local/share/opencode/opencode.db")


def _db_key():
    """Active OpenCode credential from OpenCode's database: the Go key first, else the shared OpenCode login."""
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(_db_path()) + "?mode=ro", uri=True, timeout=3)
    except sqlite3.Error:
        return ""
    try:
        rows = db.execute(
            "select integration_id, value from credential where active=1 and integration_id in ('opencode-go','opencode') "
            "order by case when integration_id='opencode-go' then 0 else 1 end").fetchall()
    except sqlite3.Error:
        return ""
    finally:
        db.close()
    for _, raw in rows:
        try:
            v = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(v, dict):
            continue
        for k in ("key", "apiKey", "access"):
            if isinstance(v.get(k), str) and v[k].strip():
                return v[k].strip()
    return ""


def _key():
    for name in ("OPENCODE_GO_API_KEY", "OPENCODE_API_KEY"):
        v = (os.environ.get(name) or "").strip()
        if v:
            return v
    key = _db_key()
    if key:
        return key
    try:
        with open(os.path.expanduser("~/.local/share/opencode/auth.json")) as f:
            v = (json.load(f).get("opencode-go") or {}).get("key")
        return v.strip() if isinstance(v, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def _meter(m):
    if not isinstance(m, dict) or m.get("percent") is None:
        return None
    try:
        pct = round(float(m["percent"]), 1)
    except (TypeError, ValueError):
        return None
    return {"percent": pct, "resets_at": m.get("resetsAt") or ""}


def _parse(d):
    usage = d.get("usage") if isinstance(d, dict) else None
    if not isinstance(usage, dict):
        err = ((d.get("error") or {}).get("message") if isinstance(d, dict) and isinstance(d.get("error"), dict) else "")
        return {"error": str(err or "OpenCode usage returned an invalid response.")}
    rolling, weekly, monthly = _meter(usage.get("rolling")), _meter(usage.get("weekly")), _meter(usage.get("monthly"))
    if weekly is None:
        return {"error": "No weekly quota reported by OpenCode."}
    weekly = dict(weekly, kind="weekly_all", group="weekly", active=True)
    return {"limits": [weekly], "five_hour": rolling, "monthly": monthly, "plan": "OpenCode", "at": time.time()}


def _fetch():
    tok = _key()
    if not tok:
        return {"error": "OpenCode Go is not signed in on this PC."}
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": "Bearer " + tok,
        "Accept": "application/json",
        "User-Agent": "agentdesk",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {"error": "OpenCode Go key rejected: sign in again in OpenCode."}
        if e.code == 403:
            return {"error": "No OpenCode Go subscription on this account."}
        return {"error": "OpenCode usage failed (HTTP %d)." % e.code}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"error": "Could not read OpenCode usage."}
    try:
        return _parse(json.loads(body))
    except ValueError:
        return {"error": "OpenCode usage returned invalid JSON."}


def _reset_passed(res):
    """True if one of the cached windows has already reset: its percentage no longer holds."""
    cuts = [l.get("resets_at") for l in (res or {}).get("limits") or [] if isinstance(l, dict)]
    cuts.append(((res or {}).get("five_hour") or {}).get("resets_at"))
    cuts.append(((res or {}).get("monthly") or {}).get("resets_at"))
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
