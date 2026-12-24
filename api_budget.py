"""This month's Claude API spend, estimated from Claude Code sessions billed to an API key, against a monthly cap.
Recomputed from the transcripts (message.usage, deduplicated by message id) at public prices, because the cost report
needs an admin key. Transcripts do not say whether a request used the subscription or the key, so the billed periods
come from the config file (DASH_API_BUDGET): {"monthly_usd": 200, "periods": [{"from": "...", "to": null}]}. Only this
machine's sessions count."""
import glob, json, os, threading, time
from datetime import datetime, timezone

CONF = os.environ.get("DASH_API_BUDGET") or os.path.expanduser("~/.config/agentdesk/api-budget.json")
PROJ = os.environ.get("DASH_CLAUDE_PROJECTS") or os.path.expanduser("~/.claude/projects")
TTL = 120
PRICES = {
    "claude-fable-5-2": (8, 10, 16, 0.20, 40), "claude-mythos-5-2": (8, 10, 16, 0.20, 40),
    "claude-fable-5-1": (10, 12.5, 20, 0.25, 50), "claude-mythos-5-1": (10, 12.5, 20, 0.25, 50),
    "claude-fable-5": (10, 12.5, 20, 1, 50),
    "claude-opus-5-5": (4, 5, 8, 0.20, 20), "claude-opus-5": (5, 6.25, 10, 0.5, 25),
    "claude-opus-4-8": (5, 6.25, 10, 0.5, 25), "claude-opus-4-7": (5, 6.25, 10, 0.5, 25), "claude-opus-4-6": (5, 6.25, 10, 0.5, 25),
    "claude-sonnet-5-5": (2, 2.5, 4, 0.10, 10), "claude-sonnet-5": (2, 2.5, 4, 0.2, 10), "claude-sonnet-4-6": (3, 3.75, 6, 0.3, 15),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50), "claude-haiku-4-5": (1, 1.25, 2, 0.1, 5),
}
HAIKU55_LONG = (0.50, 0.625, 1, 0.05, 2.50)
FAST = {"claude-opus-5-5": 2, "claude-fable-5-2": 2}  # fast mode: price x2
SEARCH_USD = 0.01
_LOCK = threading.Lock()
_CACHE = {"t": 0, "res": None}


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def cost(model, u, speed=None):
    """Cost in dollars of one usage block (message or iteration). None if the model is unknown."""
    model = (model or "").split("[")[0]
    p = PRICES.get(model)
    if not p:
        return None
    cc = u.get("cache_creation") or {}
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    if w5 is None and w1 is None:
        w5, w1 = u.get("cache_creation_input_tokens") or 0, 0
    inp, rd, out = u.get("input_tokens") or 0, u.get("cache_read_input_tokens") or 0, u.get("output_tokens") or 0
    if model == "claude-haiku-5-5" and inp + rd + (w5 or 0) + (w1 or 0) > 100_000:
        p = HAIKU55_LONG
    c = (inp * p[0] + (w5 or 0) * p[1] + (w1 or 0) * p[2] + rd * p[3] + out * p[4]) / 1e6
    if speed == "fast":
        c *= FAST.get(model, 1)
    if u.get("inference_geo") == "us":
        c *= 1.1
    return c


def msg_cost(m):
    """Cost of an assistant message: each iteration at its own model's price."""
    u = m.get("usage") or {}
    its = u.get("iterations") or [dict(u, type="message")]
    total, unknown = 0.0, set()
    for it in its:
        mod = it.get("model") or m.get("model")
        c = cost(mod, dict(it, inference_geo=u.get("inference_geo")), u.get("speed"))
        if c is None:
            unknown.add(mod)
        else:
            total += c
    total += ((u.get("server_tool_use") or {}).get("web_search_requests") or 0) * SEARCH_USD
    return total, unknown


def _conf():
    try:
        with open(CONF) as f:
            c = json.load(f)
    except (OSError, ValueError):
        return None
    return {"budget": float(c.get("monthly_usd") or 0),
            "periods": [(_ts(p.get("from")) or 0, _ts(p.get("to")) or float("inf")) for p in c.get("periods") or []]}


def _compute(now=None):
    c = _conf()
    if not c or not c["budget"]:
        return {"error": "No API budget set (~/.config/agentdesk/api-budget.json)."}
    now = now or time.time()
    d = datetime.fromtimestamp(now, timezone.utc)
    m0 = datetime(d.year, d.month, 1, tzinfo=timezone.utc)
    m1 = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=timezone.utc)
    start, end = m0.timestamp(), m1.timestamp()
    lo = max(start, min((a for a, _ in c["periods"]), default=end))
    seen, unknown = {}, set()
    for f in glob.glob(os.path.join(PROJ, "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(f) < lo:
                continue
            fh = open(f, errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"assistant"' not in line or '"usage"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                m = e.get("message") or {}
                if e.get("type") != "assistant" or not m.get("usage") or m.get("model") == "<synthetic>":
                    continue
                t = _ts(e.get("timestamp"))
                if t is None or not (start <= t < end) or not any(a <= t < b for a, b in c["periods"]):
                    continue
                k = m.get("id") or e.get("requestId") or e.get("uuid")
                if k in seen:
                    continue
                v, unk = msg_cost(m)
                unknown |= unk
                seen[k] = v
    spent = sum(seen.values())
    return {"spent": round(spent, 2), "budget": c["budget"], "percent": spent * 100 / c["budget"],
            "month_start": start, "resets_at": end, "requests": len(seen), "unknown_models": sorted(unknown),
            "day": int((now - start) // 86400) + 1, "days": round((end - start) / 86400), "at": now}


def usage(fresh=False):
    """Last computation right away; when older than TTL it is redone in the background. fresh, or nothing yet: compute
    before answering."""
    if not fresh and _CACHE["res"]:
        if time.time() - _CACHE["t"] > TTL and _LOCK.acquire(blocking=False):
            def go():
                try:
                    _CACHE.update(t=time.time(), res=_compute())
                except Exception as e:
                    print("api_budget:", e, flush=True)
                finally:
                    _LOCK.release()
            threading.Thread(target=go, daemon=True).start()
        return _CACHE["res"]
    with _LOCK:
        if fresh or not _CACHE["res"] or time.time() - _CACHE["t"] > TTL:
            _CACHE.update(t=time.time(), res=_compute())
        return _CACHE["res"]
