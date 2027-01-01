"""Grok plan usage (one pool shared by Grok and Grok Build, weekly on current plans) read from the billing endpoint of
the Grok CLI with its own login ($GROK_HOME/auth.json, default ~/.grok). The login lasts 6 hours: once it has expired,
`grok models` has the CLI renew it (no quota used)."""
import datetime, json, os, shutil, subprocess, time, urllib.error, urllib.request
import plan_usage

USAGE_URL = "https://cli-chat-proxy.grok.com/v1/billing?format=credits"


def _auth_file():
    return os.path.join(os.path.expanduser(os.environ.get("GROK_HOME") or "~/.grok"), "auth.json")


def _time(v):
    try:
        t = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def _login():
    """(token, expiry) of the CLI login: the file maps a login scope to its token, the current sign-in scope comes first."""
    try:
        with open(_auth_file()) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "", None
    rows = [(not k.startswith("https://auth.x.ai::"), k, v) for k, v in (d.items() if isinstance(d, dict) else ())
            if isinstance(v, dict) and isinstance(v.get("key"), str) and v["key"].strip()]
    if not rows:
        return "", None
    best = min(rows, key=lambda r: r[:2])[2]
    return best["key"].strip(), _time(best.get("expires_at"))


def _renew():
    """Any signed-in command renews an expired login; listing the models is the lightest one."""
    cmd = os.environ.get("DASH_GROK_BIN") or shutil.which("grok") or os.path.expanduser("~/.local/bin/grok")
    try:
        subprocess.run([cmd, "models"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL, cwd=os.path.expanduser("~"))
    except (OSError, subprocess.TimeoutExpired):
        pass


def _expired(exp):
    return bool(exp) and exp.timestamp() <= time.time()


def _parse(d):
    c = d.get("config") if isinstance(d, dict) else None
    if not isinstance(c, dict):
        return {"error": "Grok usage returned an invalid response."}
    period = c.get("currentPeriod") if isinstance(c.get("currentPeriod"), dict) else {}
    start, end = _time(period.get("start") or c.get("billingPeriodStart")), _time(period.get("end") or c.get("billingPeriodEnd"))
    pct = c.get("creditUsagePercent")
    if pct is None and end:
        pct = 0  # the API leaves a zero out
    try:
        pct = round(max(0.0, min(100.0, float(pct))), 1)
    except (TypeError, ValueError):
        return {"error": "No quota reported by Grok."}
    kind = str(period.get("type") or "")
    monthly = kind.endswith("MONTHLY") or (not kind.endswith("WEEKLY") and bool(start and end) and (end - start).days > 14)
    lim = {"kind": "monthly", "group": "monthly"} if monthly else {"kind": "weekly_all", "group": "weekly"}
    if start and end and (end - start).days > 0:
        lim["days"] = (end - start).days
    return {"limits": [dict(lim, percent=pct, resets_at=end.isoformat() if end else "", active=True)], "five_hour": None,
            "plan": "Grok", "at": time.time()}


def _fetch():
    tok, exp = _login()
    if not tok:
        return {"error": "Grok CLI is not signed in on this PC: run `grok login`."}
    if _expired(exp):
        _renew()
        tok, exp = _login()
        if not tok or _expired(exp):
            return {"error": "Grok login expired: run `grok login` on this PC."}
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": "Bearer " + tok,
        "x-xai-token-auth": "xai-grok-cli",
        "Accept": "application/json",
        "User-Agent": "agentdesk",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return _parse(json.loads(r.read().decode("utf-8", "replace")))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"error": "Grok login rejected: run `grok login` on this PC."}
        return {"error": "Grok usage failed (HTTP %d)." % e.code}
    except ValueError:
        return {"error": "Grok usage returned invalid JSON."}
    except OSError:
        return {"error": "Could not read Grok usage."}


usage = plan_usage.Reader(lambda: _fetch())
