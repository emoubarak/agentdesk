"""Runs of scheduled automations for the calendar. Source: an optional scheduler page (DASH_ROUTINES_URL + DASH_ROUTINES_PATH; format in docs/instance.md).
Dates come from `systemd-analyze calendar` on the OnCalendar expression. Automations running more than 3 times a day
are listed apart in `frequent`. Read only."""
import datetime as dt, json, os, re, subprocess, threading, time, urllib.request

ROUTINES_URL = os.environ.get("DASH_ROUTINES_URL", "").rstrip("/")  # optional
ROUTINES_PATH = os.environ.get("DASH_ROUTINES_PATH", "/api/state")
# "source=expected,..." for a scheduler that names its fields or statuses differently
ALIASES = dict(p.split("=", 1) for p in os.environ.get("DASH_ROUTINES_ALIASES", "").split(",") if "=" in p)
FAILED = "fail|interrupt|timeout|limit"
MAX_PER_DAY = 3
_lock = threading.Lock()
_cache = {"at": 0, "d": None, "err": ""}
_occ = {}  # (expr, a, b) -> [epoch]


def _normalize(o, key=""):
    """Applies ALIASES to field names everywhere, and inside the values of "status" and "result"."""
    if isinstance(o, dict):
        return {ALIASES.get(k, k): _normalize(v, ALIASES.get(k, k)) for k, v in o.items()}
    if isinstance(o, list):
        return [_normalize(v) for v in o]
    if isinstance(o, str) and key in ("status", "result"):
        for a, b in ALIASES.items():
            o = re.sub(rf"(?<![a-z]){re.escape(a)}(?![a-z])", lambda m: b, o)
    return o


def _state():
    if not ROUTINES_URL:
        return None
    with _lock:
        if _cache["d"] is not None and time.time() - _cache["at"] < 300:
            return _cache["d"]
        try:
            with urllib.request.urlopen(ROUTINES_URL + ROUTINES_PATH, timeout=8) as r:
                _cache.update(d=_normalize(json.load(r)), at=time.time(), err="")
        except Exception as e:
            _cache.update(err=str(e)[:200], at=time.time() - 240)
        return _cache["d"]


def _timer_exprs(units):
    """.timer unit -> list of its OnCalendar expressions."""
    if not units:
        return {}
    try:
        p = subprocess.run(["systemctl", "--user", "show", "-p", "Id,TimersCalendar", "--", *units],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for block in p.stdout.split("\n\n"):
        m = re.search(r"^Id=(.+)$", block, re.M)
        if m:
            out[m.group(1).strip()] = re.findall(r"OnCalendar=(.+?) ; next_elapse", block)
    return out


def _occurrences(expr, a, b, limit=400):
    """Runs of expr in [a, b) (epochs), computed by systemd."""
    k = (expr, a, b)
    if k in _occ:
        return _occ[k]
    base = dt.datetime.fromtimestamp(a - 1).strftime("%Y-%m-%d %H:%M:%S")
    try:
        p = subprocess.run(["systemd-analyze", "calendar", f"--iterations={limit}", f"--base-time={base}", "--", expr],
                           capture_output=True, text=True, timeout=10)
        res = []
        for m in re.finditer(r"(?:Next elapse|Iteration #\d+):\s+\w+ (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", p.stdout):
            t = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
            if t >= b:
                break
            if t >= a:
                res.append(t)
    except (OSError, subprocess.TimeoutExpired):
        res = []
    if len(_occ) > 2000:
        _occ.clear()
    _occ[k] = res
    return res


def _frequent(expr):
    """More than MAX_PER_DAY runs on a typical day?"""
    d0 = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time()).timestamp()
    return len(_occurrences(expr, d0, d0 + 86400, MAX_PER_DAY + 2)) > MAX_PER_DAY


def failures(state):
    """Automations whose last run failed; a repaired one disappears by itself."""
    out = []
    for t in state.get("tasks", []):
        d = t.get("last") or {}
        if t.get("active") and not t.get("paused") and re.search(FAILED, d.get("status") or ""):
            out.append({"id": t["id"], "name": t.get("name") or t["id"], "url": f"{ROUTINES_URL}/#task/{t['id']}", "at": d.get("started") or 0})
    for m in (state.get("others") or {}).get("timers", []):
        if not m.get("system") and m.get("active", True) and not m.get("ours") and not m.get("running") and m.get("result") not in ("ok", "success", "", None):
            out.append({"id": m["unit"].removesuffix(".timer"), "name": m.get("name") or m["unit"], "url": f"{ROUTINES_URL}/#schedule", "at": m.get("last") or 0})
    return out


def runs(a, b):
    """a, b: ISO dates (b excluded). {"runs": [...], "frequent": [...], "error"?}."""
    ta = dt.datetime.fromisoformat(a).timestamp()
    tb = dt.datetime.fromisoformat(b).timestamp()
    state = _state()
    if state is None:
        return {"runs": [], "frequent": [], "error": "Routines unreachable: " + _cache["err"]}
    items = []  # (id, name, description, expressions, link, project, kind)
    for t in state.get("tasks", []):
        if not t.get("active") or t.get("paused") or not t.get("when"):
            continue
        items.append((t["id"], t.get("name") or t["id"], t.get("description") or "", [t["when"]],
                      f"{ROUTINES_URL}/#task/{t['id']}", t.get("project") or "", "routine"))
    timers = [m for m in (state.get("others") or {}).get("timers", []) if not m.get("system") and m.get("active", True)]
    exprs = _timer_exprs([m["unit"] for m in timers])
    for m in timers:
        ex = exprs.get(m["unit"]) or []
        if ex:
            items.append((m["unit"].removesuffix(".timer"), m.get("name") or m["unit"], m.get("command") or "", ex,
                          f"{ROUTINES_URL}/#schedule", "", "timer"))
    done = {}
    for p in state.get("runs", []):
        done.setdefault(p.get("task"), []).append((p.get("started") or 0, p.get("status") or ""))
    out, freq = [], []
    for id_, name, desc, ex, link, project, kind in items:
        if any(_frequent(e) for e in ex):
            freq.append({"id": id_, "name": name, "url": link, "type": kind})
            continue
        for e in ex:
            for t in _occurrences(e, ta, tb, int((tb - ta) / 86400 + 2) * MAX_PER_DAY + 5):
                st = next((s for d, s in done.get(id_, []) if abs(d - t) < 600), "")
                out.append({"id": id_, "name": name, "desc": desc, "url": link, "repo": project, "type": kind,
                            "start": dt.datetime.fromtimestamp(t).astimezone().isoformat(), "status": st})
    out.sort(key=lambda r: r["start"])
    res = {"runs": out, "failures": failures(state), "frequent": sorted(freq, key=lambda f: f["name"].lower())}
    if _cache["err"]:
        res["error"] = "Routines: last reading kept (" + _cache["err"] + ")"
    return res
