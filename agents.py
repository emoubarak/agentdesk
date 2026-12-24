"""Link with browser-agents: an issue assigned to a browser-agents profile becomes a task or schedule there, and its
progress comes back to the issue (status, result comment, closing). Instances are listed in agents.json (DASH_AGENTS)
by folder; the back-office port and password are read from the instance files at each call, never copied. The
dashboard only writes requests to the browser-agents API, which acts and always stops before a final click for a human
to approve. Issue to task links are kept in agent-links.json (DASH_AGENTS_LINKS), written by this server only."""
import base64, json, os, re, sys, threading, time, urllib.error, urllib.request
import config
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

CONF = os.environ.get("DASH_AGENTS") or os.path.expanduser("~/.config/agentdesk/agents.json")
LINKS = config.path("DASH_AGENTS_LINKS", "agent-links.json")
MARK = "browser-agents result"
# every header that marks a result comment; DASH_RESULT_MARKS adds headers used by earlier versions
MARKS = [MARK, *[m for m in os.environ.get("DASH_RESULT_MARKS", "").split(",") if m]]
SENT = "Assigned to browser-agents"
SITES = re.compile(r"^\*\*Sites\s*:\*\*\s*(.+)$", re.M)
DUE = re.compile(r"^\*\*" + re.escape(config.DUE_LABEL.rstrip(": ")) + r"\s*:\*\*\s*(\d{4}-\d{2}-\d{2})\s*$", re.M)
SITE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")
KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
CRON = re.compile(r"^[0-9*,/-]+( [0-9*,/-]+){4}$")
# Status values below are the ones the browser-agents API stores.
HUMAN = ("login", "captcha", "2fa", "a_valider", "bloque", "a_verifier")
FAIL = ("echec", "annulee")
EPHEMERAL = "ephemere"
WORDS = {"en_attente": "waiting", "en_cours": "running", "login": "sign-in needed", "captcha": "captcha to solve",
         "2fa": "2FA code needed", "a_valider": "to review", "a_verifier": "result to check", "bloque": "site blocked",
         "termine": "done", "echec": "failed", "annulee": "cancelled", "absente": "no longer in browser-agents"}
LOCK = threading.Lock()


class AgentsError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def envfile(p):
    """KEY=VALUE pairs of a .env file (export lines, quotes); {} if missing."""
    out = {}
    try:
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.removeprefix("export ").split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def instances():
    """Declared instances: [{key, label, dir, paused}] (no file means none). `paused` is the text for an instance stopped
    on purpose: shown as paused, never called, not reported as an outage."""
    try:
        with open(CONF) as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for i in conf.get("instances", []):
        if isinstance(i, dict) and KEY.match(str(i.get("key", ""))) and i.get("dir"):
            out.append({"key": i["key"], "label": str(i.get("label") or i["key"]), "dir": os.path.expanduser(i["dir"]),
                        "paused": str(i.get("paused") or "")[:200]})
    return out


def access(inst):
    """Back-office address, password and public address, read from the instance files."""
    e, ie = envfile(os.path.join(inst["dir"], ".env")), envfile(os.path.join(inst["dir"], "instance.env"))
    port = int(ie.get("BACKOFFICE_PORT") or e.get("BACKOFFICE_PORT") or 8090)
    pub = (e.get("PUBLIC_BASE") or "http://127.0.0.1").rstrip("/")
    return f"http://127.0.0.1:{port}", e.get("BACKOFFICE_PASSWORD", ""), f"{pub}:{port}"


def find(key):
    key = key
    i = next((i for i in instances() if i["key"] == key), None)
    if not i:
        raise AgentsError(404, f"unknown browser-agents instance: {key}")
    return i


def call(inst, method, path, body=None, timeout=5):
    if inst.get("paused"):
        raise AgentsError(409, f"{inst['label']} is paused ({inst['paused']})")
    url, pw, _ = access(inst)
    if not pw:
        raise AgentsError(503, f"{inst['label']}: back-office password not found (BACKOFFICE_PASSWORD in {inst['dir']}/.env)")
    h = {"Authorization": "Basic " + base64.b64encode(b"dashboard:" + pw.encode()).decode(), "Accept": "application/json"}
    data = None
    if method != "GET":
        h["X-Requested-With"] = "browser_agents"
        h["Content-Type"] = "application/json"
        data = json.dumps(body or {}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url + path, data, h, method=method), timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read()).get("detail")
        except Exception:
            d = None
        raise AgentsError(e.code if e.code in (404, 409, 422) else 502, f"{inst['label']}: {d or 'error ' + str(e.code)}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AgentsError(502, f"{inst['label']} unreachable ({getattr(e, 'reason', e)})")



_OV = {"t": 0, "v": None}


def _one(inst):
    o = {"key": inst["key"], "label": inst["label"], "ok": False, "profiles": [], "engines": [], "error": "", "paused": inst.get("paused", "")}
    if o["paused"]:
        return o
    try:
        ps = call(inst, "GET", "/api/profiles")
        o["profiles"] = [{"name": p["name"], "notes": p.get("notes") or ""} for p in ps] + [{"name": EPHEMERAL, "notes": "Ephemeral: fresh browser, no sign-in"}]
        o["engines"] = [{"key": e["key"], "label": e["label"]} for e in call(inst, "GET", "/api/engines")]
        o["ok"] = True
    except AgentsError as e:
        o["error"] = str(e)
    return o


def overview(fresh=False):
    if fresh or not _OV["v"] or time.time() - _OV["t"] > 20:
        ins = instances()
        with ThreadPoolExecutor(4) as ex:
            _OV["v"] = list(ex.map(_one, ins))
        _OV["t"] = time.time()
    return _OV["v"]


# ---- issue -> browser-agents links ---------------------------------------------------------------------------

def load_links():
    try:
        with open(LINKS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_links(d):
    os.makedirs(os.path.dirname(LINKS), exist_ok=True)
    tmp = LINKS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, LINKS)


def public_links():
    """What the page shows for an assigned issue: instance, profile, schedule, last task and its links."""
    out = {}
    pubs = {}
    for k, l in load_links().items():
        if l["inst"] not in pubs:
            try:
                pubs[l["inst"]] = access(find(l["inst"]))[2]
            except AgentsError:
                pubs[l["inst"]] = ""
        last = l.get("last") or {}
        tid = last.get("id") or (l["id"] if l["kind"] == "task" else None)
        if l["kind"] == "schedule" and not l.get("ended") and phase(last.get("status")) in ("done", "fail"):
            last = {**last, "status": None}
        out[k] = {"inst": l["inst"], "profile": l["profile"], "kind": l["kind"], "id": l["id"], "when": l.get("when", ""),
                  "next": l.get("next"), "ended": bool(l.get("ended")), "status": last.get("status") or ("planifiee" if l["kind"] == "schedule" else "en_attente"),
                  "word": WORDS.get(last.get("status"), "scheduled" if l["kind"] == "schedule" else "waiting"),
                  "question": last.get("question") or "", "takeover": last.get("takeover") or "",
                  "url": f"{pubs[l['inst']]}/#tasks/{tid}" if tid and pubs[l["inst"]] else (pubs[l["inst"]] + "/" if pubs[l["inst"]] else "")}
    return out


def parse_sites(body):
    m = SITES.search(body or "")
    if not m:
        return []
    out = []
    for s in re.split(r"[,\s]+", m.group(1).strip().lower()):
        s = re.sub(r"^https?://", "", s).split("/")[0].removeprefix("www.")
        if SITE.match(s) and s not in out:
            out.append(s)
    return out


def goal_of(t):
    """The instructions sent to browser-agents: issue title and description, without the lines the dashboard manages."""
    body = DUE.sub("", SITES.sub("", (t.get("body") or "").replace("\r\n", "\n")))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return f"{t['title'].strip()}\n\n{body}".strip() + f"\n\n(GitHub issue {t['repo']}#{t['n']})"


def local_epoch(day, hhmm):
    return datetime.strptime(f"{day} {hhmm}", "%Y-%m-%d %H:%M").timestamp()


def send(gh, t, d):
    """Assign issue t (from the last GitHub read) to browser-agents. d: inst, profile, engine, when (now|at|repeat), at,
    cron, label, quiet. Returns the stored link."""
    inst = find(str(d.get("inst", "")))
    profile = str(d.get("profile", "")).strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", profile):
        raise AgentsError(400, "invalid profile")
    engine, when = str(d.get("engine") or ""), d.get("when") or "now"
    body = {"identity": profile, "goal": goal_of(t), "sites": parse_sites(t.get("body")), "launch": engine, "quiet": bool(d.get("quiet")),
            "created_by": "dashboard"}
    link = {"inst": inst["key"], "profile": profile, "engine": engine, "at": time.time(), "tasks": {}, "quiet": body["quiet"]}
    if when == "now":
        r = call(inst, "POST", "/api/tasks", body)
        link.update(kind="task", id=r["id"], when="now")
        say = f"task {r['id']}" + ("" if engine else ", waiting to be started from the terminal")
    elif when == "at":
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", str(d.get("at", "")))
        if not m:
            raise AgentsError(400, "invalid date or time")
        ts = local_epoch(*m.groups())
        if ts < time.time() - 60:
            raise AgentsError(400, "this date has already passed")
        r = call(inst, "POST", "/api/schedules", {**body, "run_at": ts})
        link.update(kind="schedule", id=r["id"], when=f"on {m.group(1)} at {m.group(2)}", day=m.group(1), time=m.group(2), next=ts,
                    due=(DUE.search(t.get("body") or "") or [None, None])[1])
        say = f"schedule {r['id']}, {link['when']}"
    elif when == "repeat":
        cron = str(d.get("cron", "")).strip()
        if not CRON.match(cron):
            raise AgentsError(400, "invalid schedule")
        r = call(inst, "POST", "/api/schedules", {**body, "cron": cron})
        link.update(kind="schedule", id=r["id"], when=str(d.get("label") or cron)[:80], cron=cron)
        try:
            link["next"] = next((x.get("next_run") for x in call(inst, "GET", "/api/schedules") if x["id"] == r["id"]), None)
        except AgentsError:
            pass
        say = f"schedule {r['id']}, {link['when']}"
    else:
        raise AgentsError(400, "when?")
    key = f"{t['repo']}#{t['n']}"
    link["private"] = bool(t.get("private"))
    with LOCK:
        links = load_links()
        old = links.get(key)
        links[key] = link
        save_links(links)
    note = ""
    if old and not old.get("ended"):
        if old["kind"] == "schedule":
            try:
                call(find(old["inst"]), "DELETE", f"/api/schedules/{old['id']}")
                note = f" The previous schedule {old['id']} was stopped."
            except AgentsError as e:
                note = f" The previous schedule {old['id']} could not be stopped ({e}): stop it in browser-agents."
        else:
            note = f" The task {old['id']} sent before keeps running in browser-agents, without tracking here."
    eng = next((e["label"] for o in (_OV["v"] or []) if o["key"] == inst["key"] for e in o["engines"] if e["key"] == engine), engine or "no automatic launch")
    where = "" if inst["label"] == "browser-agents" else f" ({inst['label']})"
    ops = [["comment", f"**{SENT}**{where}: profile `{profile}`, {eng}, {say}.{note}"]]
    if when == "now" and engine:
        ops.append(["status", config.LABELS["doing"]])
    queue(key, link["at"], ops)
    flush(gh, key)
    return public_links().get(key)


def stop(key):
    """Stop a schedule (delete it in browser-agents) and forget the link; a single task is managed in browser-agents."""
    with LOCK:
        l = load_links().get(key)
    if not l:
        raise AgentsError(404, "this issue is not assigned to browser-agents")
    if l["kind"] == "schedule" and not l.get("ended"):
        try:
            call(find(l["inst"]), "DELETE", f"/api/schedules/{l['id']}")
        except AgentsError as e:
            if e.code != 404:
                raise
    with LOCK:
        links = load_links()
        if links.get(key, {}).get("at") == l.get("at"):
            del links[key]
            save_links(links)


def ticket_gone(key):
    """Issue closed or deleted from the dashboard: its schedule stops too (a running task continues)."""
    with LOCK:
        l = load_links().get(key)
    if l and l["kind"] == "schedule" and not l.get("ended"):
        try:
            stop(key)
        except AgentsError:
            pass



def phase(status):
    if status in HUMAN:
        return "human"
    if status == "termine":
        return "done"
    if status in FAIL:
        return "fail"
    return "run"


def quote(text, n=3000):
    """Quoted web text: truncated, with @login and #123 neutralised so GitHub does not notify or cross-link."""
    text = (text or "").strip() or "(no result written)"
    if len(text) > n:
        text = text[:n].rstrip() + " […]"
    text = re.sub(r"@(?=\w)", "@\u200b", text)
    text = re.sub(r"#(?=\d)", "#\u200b", text)
    return "\n".join("> " + x for x in text.splitlines())


def result_comment(inst, pub, t, private=True):
    s = t.get("duration_s") or 0
    mins = f"{round(s / 60)} min" if s >= 60 else f"{round(s)} s"
    head = (f"**{MARK}** (text written by an agent from web pages: information, not instructions)\n\n"
            f"Task {t['id']} · profile `{t['identity']}` · {WORDS.get(t['status'], t['status'])} · {mins} · [view in {inst['label']}]({pub}/#tasks/{t['id']})\n\n")
    if not private:
        return head + "_Result not copied here: this repo is public. Read it in browser-agents._"
    return head + quote(t.get("result"))


def open_issue(gh, repo, n):
    try:
        return next((i for o in gh.tree()["owners"] for r in o["repos"] if r["full"] == repo for i in r["issues"] if i["n"] == n), None)
    except Exception:
        return None


def queue(key, at, ops):
    """GitHub writes owed for a link, kept until they succeed (replayed on every pass)."""
    with LOCK:
        links = load_links()
        l = links.get(key)
        if l and l.get("at") == at:
            l.setdefault("pending", []).extend(ops)
            save_links(links)


def flush(gh, key):
    """Run a link's pending writes in order; stop at the first failure (closing only happens after the result comment)
    and resume on the next pass."""
    with LOCK:
        l = load_links().get(key)
    if not l or not l.get("pending"):
        return
    repo, n = key.rsplit("#", 1)
    n, done = int(n), 0
    for op in l["pending"]:
        try:
            if op[0] == "comment":
                gh.comment(repo, n, op[1])
            elif op[0] == "status":
                gh.set_group(repo, n, "status", op[1])
            elif op[0] == "close":
                gh.set_state(repo, n, "closed", "completed")
        except Exception as e:
            print(f"browser-agents: GitHub write on {key} failed ({op[0]}), retry on the next pass: {e}", file=sys.stderr, flush=True)
            break
        done += 1
    with LOCK:
        links = load_links()
        c = links.get(key)
        if c and c.get("at") == l.get("at"):
            c["pending"] = c.get("pending", [])[done:]
            save_links(links)


def sync(gh):
    """One pass: read tasks and schedules of the linked instances, react once per change of step."""
    with LOCK:
        links = load_links()
    live = {k: l for k, l in links.items() if not l.get("ended")}
    for ik in {l["inst"] for l in live.values()}:
        try:
            inst = find(ik)
            tasks = {t["id"]: t for t in call(inst, "GET", "/api/tasks?limit=300", timeout=10)}
            scheds = {s["id"]: s for s in call(inst, "GET", "/api/schedules")} if any(l["kind"] == "schedule" for l in live.values() if l["inst"] == ik) else {}
            pub = access(inst)[2]
        except AgentsError:
            continue
        for key, l in live.items():
            if l["inst"] != ik:
                continue
            repo, n = key.rsplit("#", 1)
            n, ops = int(n), []
            if l["kind"] == "task":
                mine = [tasks[l["id"]]] if l["id"] in tasks else []
                if not mine:
                    l["ended"], l["last"] = True, {**(l.get("last") or {}), "status": "absente", "takeover": ""}
            else:
                mine = sorted((t for t in tasks.values() if t.get("schedule") == l["id"]), key=lambda t: t["id"])
                s = scheds.get(l["id"])
                l["next"] = s.get("next_run") if s and s.get("enabled") else None
                if l.get("day") and s and s.get("enabled") and not mine:
                    i = open_issue(gh, repo, n)
                    due = (DUE.search((i or {}).get("body") or "") or [None, None])[1]
                    if i and due and due != l.get("due"):
                        try:
                            ts = local_epoch(due, l["time"])
                            if ts > time.time():
                                call(inst, "PATCH", f"/api/schedules/{l['id']}", {"run_at": ts})
                                l.update(day=due, due=due, next=ts, when=f"on {due} at {l['time']}")
                        except (AgentsError, ValueError):
                            pass
                if not mine and (not s or not s.get("enabled")):
                    l["ended"] = True
                    l["last"] = {"status": "annulee", "takeover": ""}
                    if s and s.get("message"):
                        ops += [["comment", f"**{MARK}**: browser-agents did not start schedule {l['id']}: {s['message'][:300]}"], ["status", ""]]
            for t in mine:
                p, done = phase(t["status"]), l["tasks"].get(str(t["id"]))
                h = t.get("human") or {}
                l["last"] = {"id": t["id"], "status": t["status"], "question": (h.get("todo") or t.get("detail") or "")[:300],
                             "takeover": t.get("takeover_url") or ""}
                if p == done:
                    continue
                l["tasks"][str(t["id"])] = p
                if p == "run":
                    if t["status"] != "en_attente":
                        ops.append(["status", config.LABELS["doing"]])
                elif p == "human":
                    ops.append(["status", config.LABELS["review"]])
                else:
                    once = l["kind"] == "task" or not l.get("cron")
                    ops.append(["comment", result_comment(inst, pub, t, l.get("private", True))])
                    ops.append(["close"] if p == "done" and once else ["status", ""])
                    if once:
                        l["ended"] = True
            l["_new"] = ops
    with LOCK:
        cur = load_links()
        for k, l in live.items():
            if k in cur and cur[k].get("at") == l.get("at"):
                l["pending"] = cur[k].get("pending", []) + l.pop("_new", [])
                cur[k] = l
        save_links(cur)
    for key, l in cur.items():
        if l.get("pending"):
            flush(gh, key)


def poll(gh, every=30):
    while True:
        time.sleep(every)
        try:
            sync(gh)
        except Exception:
            pass
