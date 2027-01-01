"""Shared cache of the plan usage readers (codex_usage, grok_usage, subscriptions): 2 minutes by default because several devices poll every
minute, a new reading as soon as a window has reset, and the last good reading kept when a new one fails."""
import datetime, threading, time

TTL = 120


def iso(epoch):
    """ISO UTC time from epoch seconds, "" when absent."""
    try:
        return datetime.datetime.fromtimestamp(float(epoch), datetime.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def when(v):
    """Time of an ISO string (UTC when it names no zone), None when it is not one."""
    try:
        t = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def reset_passed(res):
    """True if one of the windows has already reset: its percentage no longer holds."""
    res = res or {}
    cuts = [w.get("resets_at") for w in [*(res.get("limits") or []), res.get("five_hour"), res.get("monthly")] if isinstance(w, dict)]
    return any(t and t.timestamp() <= time.time() for t in map(when, [*cuts, res.get("date")]))


class Reader:
    def __init__(self, fetch, ttl=TTL):
        self.ttl = ttl
        self.fetch, self.lock, self.at, self.res = fetch, threading.Lock(), 0, None

    def __call__(self, fresh=False):
        with self.lock:
            if fresh or not self.res or time.time() - self.at > (TTL if "error" in self.res or "stale" in self.res else self.ttl) or reset_passed(self.res):
                res = self.fetch()
                if "error" in res and self.res and "error" not in self.res and not reset_passed(self.res):
                    res = dict(self.res, stale=res["error"])
                self.at, self.res = time.time(), res
            return self.res
