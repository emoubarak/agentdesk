"""Shared cache of the plan usage readers (codex_usage, grok_usage): 2 minutes because several devices poll every
minute, a new reading as soon as a window has reset, and the last good reading kept when a new one fails."""
import datetime, threading, time

TTL = 120


def iso(epoch):
    """ISO UTC time from epoch seconds, "" when absent."""
    try:
        return datetime.datetime.fromtimestamp(float(epoch), datetime.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def reset_passed(res):
    """True if one of the windows has already reset: its percentage no longer holds."""
    res = res or {}
    for w in [*(res.get("limits") or []), res.get("five_hour"), res.get("monthly")]:
        try:
            cut = (w or {}).get("resets_at")
            if cut and datetime.datetime.fromisoformat(cut.replace("Z", "+00:00")).timestamp() <= time.time():
                return True
        except (AttributeError, TypeError, ValueError):
            pass
    return False


class Reader:
    def __init__(self, fetch):
        self.fetch, self.lock, self.at, self.res = fetch, threading.Lock(), 0, None

    def __call__(self, fresh=False):
        with self.lock:
            if fresh or not self.res or time.time() - self.at > TTL or reset_passed(self.res):
                res = self.fetch()
                if "error" in res and self.res and "error" not in self.res and not reset_passed(self.res):
                    res = dict(self.res, stale=res["error"])
                self.at, self.res = time.time(), res
            return self.res
