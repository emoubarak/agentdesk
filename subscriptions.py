"""End or next renewal of the subscription behind each plan usage block, for its tooltip. Codex and Grok give the date.
Claude gives the start of the subscription and OpenCode the day its month turns: the date is then worked out for a
monthly billing and marked `estimate`. Antigravity gives nothing."""
import calendar, datetime, json, os, urllib.request
import claude_usage, grok_usage, plan_usage

TTL = 6 * 3600
CODEX_URL = "https://chatgpt.com/backend-api/subscriptions?account_id="
CLAUDE_URL = "https://api.anthropic.com/api/oauth/profile"
GROK_URL = "https://grok.com/rest/subscriptions"


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _get(url, headers):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "agentdesk", **headers})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _sub(name, date, ends=False, estimate=False):
    """A date already behind says nothing about the current period: left out."""
    t = plan_usage.when(date)
    return {"name": name, "date": t.isoformat() if t and t > _now() else "", "ends": bool(ends), "estimate": estimate}


def next_month_day(start, now):
    """First monthly anniversary of `start` after `now` (the 31st falls on the last day of a shorter month)."""
    y, m = now.year, now.month
    while True:
        t = start.replace(year=y, month=m, day=min(start.day, calendar.monthrange(y, m)[1]))
        if t > now:
            return t
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def parse_codex(d):
    e = d.get("entitlement") or {}
    name = "ChatGPT " + str(d.get("plan_type") or "").replace("_", " ").title()
    stop = e.get("cancels_at")
    if stop:
        return _sub(name.strip(), stop, ends=True)
    return _sub(name.strip(), d.get("active_until") or e.get("renews_at") or e.get("expires_at"), ends=d.get("will_renew") is False)


def parse_claude(d):
    o = d.get("organization") or {}
    kind, tier = str(o.get("organization_type") or ""), str(o.get("rate_limit_tier") or "")
    name = {"claude_max": "Claude Max", "claude_pro": "Claude Pro"}.get(kind, "Claude")
    if kind == "claude_max" and tier.endswith("x"):
        name += " " + tier.rsplit("_", 1)[-1]
    start = plan_usage.when(o.get("subscription_created_at"))
    if not start or o.get("subscription_status") != "active":
        return _sub(name, "")
    return _sub(name, next_month_day(start, _now()).isoformat(), estimate=True)


def parse_grok(d):
    main = d.get("dominantPlan") or {}
    name = str((main.get("surfaceNames") or {}).get("SURFACE_DISPLAY") or "Grok")
    subs = [s for s in d.get("subscriptions") or [] if isinstance(s, dict) and s.get("status") == "SUBSCRIPTION_STATUS_ACTIVE"]
    s = next((s for s in subs if s.get("plan") and s["plan"] == main.get("plan")), subs[0] if len(subs) == 1 else {})
    store = next((s[k] for k in ("google", "apple") if isinstance(s.get(k), dict)), {})
    return _sub(name, s.get("billingPeriodEnd"), ends=s.get("cancelAtPeriodEnd") or store.get("autoRenewEnabled") is False)


def _codex():
    with open(os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "auth.json")) as f:
        t = json.load(f)["tokens"]
    return parse_codex(_get(CODEX_URL + t["account_id"], {"Authorization": "Bearer " + t["access_token"], "ChatGPT-Account-Id": t["account_id"]}))


def _claude():
    with open(claude_usage._creds_file()) as f:
        tok = json.load(f)["claudeAiOauth"]["accessToken"]
    return parse_claude(_get(CLAUDE_URL, {"Authorization": "Bearer " + tok, "anthropic-beta": "oauth-2025-04-20"}))


def _grok():
    return parse_grok(_get(GROK_URL, {"Authorization": "Bearer " + grok_usage._login()[0]}))


def _safe(fn):
    def read():
        try:
            return fn()
        except Exception as e:  # unofficial pages: a change there must never cost the usage bars
            return {"error": type(e).__name__}
    return read


READERS = {k: plan_usage.Reader(_safe(fn), TTL) for k, fn in (("codex", _codex), ("claude", _claude), ("grok", _grok))}


def add(provider, usage):
    """The usage reading with its subscription, when one is known."""
    if "error" in usage:
        return usage
    if provider == "opencode":
        sub = _sub("OpenCode Go", (usage.get("monthly") or {}).get("resets_at"), estimate=True)
    else:
        sub = READERS[provider]() if provider in READERS else {}
    return dict(usage, subscription={k: sub[k] for k in ("name", "date", "ends", "estimate")}) if sub.get("date") else usage
