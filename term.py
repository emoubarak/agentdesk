"""Terminals in the page: tmux sessions on their own server, outside the dashboard's systemd unit so they survive page
reloads and restarts, relayed over a minimal WebSocket (RFC 6455, no dependency). Each agent's state (busy, waiting,
done) is written to STATE/<id>.json by its hook or extension, which finds the terminal through DASH_TERM."""
import base64, datetime, hashlib, itertools, json, os, queue, re, secrets, shlex, shutil, socket, sqlite3, struct, subprocess, threading, time, urllib.parse
import fcntl, sys, termios
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves the script folder out
import agy_usage
import config
import dialog

SOCK = os.environ.get("DASH_TMUX") or "agentdesk"
CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tmux.conf")
TERMBIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "termbin")
STATE = config.path("DASH_TERM_STATE", "term")
TERM_IMG = config.path("DASH_TERM_IMG", "term-images")  # same folder as the page's uploads (server.py)
TID = re.compile(r"^t[0-9a-f]{8}$")
LOCAL_HOME = os.path.realpath(os.path.expanduser("~"))
# optional second machine, off unless DASH_REMOTE_HOST is set
REMOTE_ID = os.environ.get("DASH_REMOTE_ID") or "remote"      # stored with each terminal (tmux @host, open.json)
REMOTE_HOST = os.environ.get("DASH_REMOTE_HOST", "")          # ssh host
REMOTE_LABEL = os.environ.get("DASH_REMOTE_LABEL") or "Remote"
REMOTE_VIEW = os.environ.get("DASH_REMOTE_VIEW", "/mnt/dash-home")     # on the remote host: this machine's home, mounted
REMOTE_MOUNT = os.environ.get("DASH_REMOTE_MOUNT", "/mnt/dash-remote")  # here: the remote host's home, mounted
GHOSTS = {REMOTE_ID: REMOTE_LABEL}
# program found on the remote host -> terminal kinds it offers
REMOTE_PROGS = {"claude": ("claude-ask", "claude"), "agy": ("agy", "agy-auto"),
                "opencode": ("opencode", "opencode-auto"), "pi": ("pi",)}


def remote_config():
    return {"id": REMOTE_ID, "label": REMOTE_LABEL} if REMOTE_HOST else None


BYPASS = config.flag("DASH_BYPASS")  # offer the variants that skip the agent's permission prompts


def bypass_args():
    return ["--dangerously-skip-permissions"] if BYPASS else []


PROGRAMS = {"claude": " ".join(["claude", *bypass_args()]), "claude-ask": "claude",
            "opencode": "opencode --standalone", "opencode-auto": "opencode --standalone" + (" --auto" if BYPASS else ""), "pi": "pi",
            "agy": "agy", "agy-auto": " ".join(["agy", *bypass_args()])}
# DASH_PROGRAMS="agy=my-wrapper --ask;agy-auto=my-wrapper" replaces the command of a kind
for _pair in os.environ.get("DASH_PROGRAMS", "").split(";"):
    _k, _sep, _v = _pair.partition("=")
    if _sep and _k.strip() in PROGRAMS and _v.strip():
        PROGRAMS[_k.strip()] = _v.strip()


def _opencode_cmd(kind):
    """Command of an opencode terminal. --standalone (a private server per terminal) while an inotify instance is
    available; when exhausted the private server hangs silently, so fall back to the shared service."""
    prog = PROGRAMS[kind].split()
    if "--standalone" in prog:
        import ctypes
        import ctypes.util
        try:
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            libc.inotify_init.restype = ctypes.c_int
            fd = libc.inotify_init()
            if fd >= 0:
                os.close(fd)
            else:
                prog = [w for w in prog if w != "--standalone"]
        except OSError:
            pass
    return " ".join(prog)
AGENTS = {"claude": "Claude", "claude-ask": "Claude", "opencode": "opencode", "opencode-auto": "opencode", "pi": "Pi",
          "agy": "Antigravity", "agy-auto": "Antigravity"}
KINDS = ("shell", *PROGRAMS)
HOME_REPOS = "~/repos"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


REPOS_DIR = os.environ.get("DASH_REPOS_DIR") or HOME_REPOS


def tmux(*a):
    return subprocess.run(["tmux", "-L", SOCK, "-f", CONF, *a], capture_output=True, text=True, timeout=10)


def _to_remote_view(p):
    """Local path (under home) -> the same file seen from the remote machine."""
    p = os.path.realpath(p)
    if p == LOCAL_HOME:
        return REMOTE_VIEW
    if p.startswith(LOCAL_HOME + os.sep):
        return REMOTE_VIEW + p[len(LOCAL_HOME):]
    raise ValueError(f"this folder is outside your home folder, it is not shared with {REMOTE_LABEL}")


def _remote_local(p):
    """Path written on the remote machine -> path readable here ("" if not shared)."""
    p = os.path.normpath(str(p or ""))
    if p == REMOTE_VIEW or p.startswith(REMOTE_VIEW + os.sep):
        return LOCAL_HOME + p[len(REMOTE_VIEW):]
    if p == LOCAL_HOME or p.startswith(LOCAL_HOME + os.sep):
        return REMOTE_MOUNT + p[len(LOCAL_HOME):]
    return ""


def _unmap_remote_local(p):
    """Path mounted here from the remote machine -> the path as that machine sees it."""
    if p == REMOTE_MOUNT:
        return LOCAL_HOME
    if p.startswith(REMOTE_MOUNT + os.sep):
        return LOCAL_HOME + p[len(REMOTE_MOUNT):]
    return p


_REM = {"ok": None, "programs": [], "reason": "", "t": 0.0, "busy": False}
_REM_LOCK = threading.Lock()
_REM_TTL = 10


def _remote_probe():
    """Does the remote machine answer over ssh, is this home mounted there, which programs are installed? (3 s at most)"""
    if not REMOTE_HOST:
        return {"ok": False, "programs": [], "reason": f"{REMOTE_LABEL} is unavailable"}
    wrapper = shlex.quote(PROGRAMS["agy"].split()[0])
    script = (f"for c in claude {wrapper} agy opencode pi; do command -v \"$c\" >/dev/null 2>&1 && echo prog=$c; done; "
              f"test -d {shlex.quote(REMOTE_VIEW)} && echo view=ok")
    try:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", REMOTE_HOST, script],
                           capture_output=True, text=True, timeout=6, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "programs": [], "reason": f"{REMOTE_LABEL} is unreachable"}
    if r.returncode != 0:
        return {"ok": False, "programs": [], "reason": f"{REMOTE_LABEL} is unreachable"}
    progs = [l.split("=", 1)[1] for l in r.stdout.splitlines() if l.startswith("prog=")]
    if "view=ok" not in r.stdout.splitlines():
        return {"ok": False, "programs": progs, "reason": f"the PC home folder is not mounted on {REMOTE_LABEL}"}
    return {"ok": True, "programs": progs, "reason": ""}


def _remote_refresh():
    res = _remote_probe()
    with _REM_LOCK:
        _REM.update(res)
        _REM["t"] = time.time()
        _REM["busy"] = False


def remote_info(fresh=False):
    """Remote machine state for the page: last result at once, refreshed in the background."""
    with _REM_LOCK:
        stale = time.time() - _REM["t"] > _REM_TTL
        if REMOTE_HOST and (fresh or stale) and not _REM["busy"]:
            _REM["busy"] = True
            threading.Thread(target=_remote_refresh, daemon=True).start()
        return {"ok": _REM["ok"], "programs": list(_REM["programs"]), "reason": _REM["reason"],
                "checking": bool(_REM["busy"]) or (bool(REMOTE_HOST) and _REM["ok"] is None)}


def remote_ready():
    """Synchronous check when opening a remote terminal (reuses a result less than 5 s old)."""
    if not REMOTE_HOST:
        return False
    with _REM_LOCK:
        if _REM["ok"] is not None and time.time() - _REM["t"] < 5:
            return bool(_REM["ok"])
    res = _remote_probe()
    with _REM_LOCK:
        _REM.update(res)
        _REM["t"] = time.time()
    return bool(res["ok"])


def remote_ok():
    """Cached answer, never blocking: can the remote machine's files be read?"""
    if not REMOTE_HOST:
        return False
    with _REM_LOCK:
        ok, stale, busy = bool(_REM["ok"]), time.time() - _REM["t"] > _REM_TTL, _REM["busy"]
    if stale and not busy:
        remote_info(fresh=True)
    return ok


def remote_kinds():
    """Terminal kinds available on the remote machine according to the last probe."""
    with _REM_LOCK:
        progs = set(_REM["programs"])
    out = ["shell"]
    if "claude" in progs:
        out += list(REMOTE_PROGS["claude"])
    if {"agy", PROGRAMS["agy"].split()[0]} <= progs:
        out += list(REMOTE_PROGS["agy"])
    if "opencode" in progs:
        out += list(REMOTE_PROGS["opencode"])
    if "pi" in progs:
        out += list(REMOTE_PROGS["pi"])
    return out


def hosts_info():
    """What the page knows about the remote machine for the new-terminal menu."""
    info = remote_info()
    return {REMOTE_ID: {"ok": info["ok"], "checking": info["checking"], "reason": info["reason"],
                        "programs": remote_kinds()[1:] if info["ok"] else []}}


def host_of(tid):
    """"" for this machine, the remote id for a terminal running there."""
    try:
        r = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{@host}")
        h = r.stdout.strip() if r is not None and getattr(r, "returncode", 1) == 0 else ""
    except (OSError, subprocess.SubprocessError, AttributeError):
        return ""
    return h if h in GHOSTS else ""


def proc_info(tid):
    """What the remote monitor writes (termbin/remote-monitor.py): foreground agent and pid, stale after 8 s."""
    try:
        with open(os.path.join(STATE, tid + ".proc.json")) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict) or time.time() - float(d.get("t") or 0) > 8:
        return {}
    return d


def _remote_script(kind, repo, d, tid, cmd=None):
    """Script run on the remote machine: mounted folder, terminal variables, state monitor, then the program."""
    rdir = _to_remote_view(d)
    rstate = _to_remote_view(STATE)
    rbin = _to_remote_view(TERMBIN)
    mon = _to_remote_view(os.path.join(TERMBIN, "remote-monitor.py"))
    env = {"DASH_TERM": tid, "DASH_REPO": repo, "DASH_TERM_STATE": rstate, "DASH_REMOTE": "1", "PI_CLIPBOARD_OSC52": "1",
           "DASH_REMOTE_VIEW": REMOTE_VIEW, "DASH_REMOTE_HOME": LOCAL_HOME}
    exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    if cmd:
        run = "exec bash -lc " + shlex.quote(shlex.join(cmd) + "; exec bash -l")
    elif kind in PROGRAMS:
        run = "exec bash -lc " + shlex.quote(PROGRAMS[kind] + "; exec bash -l")
    else:
        run = "exec bash -l"
    trust = ""
    if not cmd and kind in ("claude", "claude-ask"):
        trust = "python3 " + shlex.quote(rbin + "/remote-trust.py") + " " + shlex.quote(rdir) + " </dev/null >/dev/null 2>&1 || true; "
    return (f"cd {shlex.quote(rdir)} || exit 1; "
            f"export {exports} PATH={shlex.quote(rbin)}:\"$PATH\" BROWSER={shlex.quote(rbin + '/xdg-open')}; "
            f"python3 {shlex.quote(mon)} </dev/null >/dev/null 2>&1 & {trust}{run}")


def _remote_launch(script):
    """tmux pane command (run here): ssh to the remote machine; at the end, a clear message kept for 15 s."""
    ssh = ["ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=10",
           "-o", "ServerAliveCountMax=3", REMOTE_HOST, script]
    tail = ('rc=$?; if [ "$rc" = 255 ]; then echo; echo "[Could not reach the remote machine, or the connection was lost]"; '
            'else echo; echo "[Remote session ended (exit $rc)]"; fi; echo "[Press Enter to close]"; '
            'read -r -t 15 -n 1 -s || true')
    return ["bash", "-lc", shlex.join(ssh) + "; " + tail]


def seen_at(tid):
    """When this terminal was last looked at in the page (separate file: the hook rewrites <id>.json without reading it)."""
    try:
        return os.path.getmtime(os.path.join(STATE, tid + ".seen"))
    except OSError:
        return 0


def asking(tid):
    """A window of the agent is open (question, permission request, menu): text sent now would answer it. The screen
    decides; the state its hook wrote (unless Claude was interrupted since) only when no window could be read."""
    who = _live(tid)
    if who:
        ansi = _styled(tid)
        if dialog.read(who, ansi):
            return True
        if who != "agy" and _box_shown(who, ansi):
            return False
    s = read_state(tid)
    if bool(s.get("ask")) and stopped_at(tid) <= (s.get("t") or 0):
        return True
    return bool(agy_pid(tid)) and agy_screen(_screen(tid))["dialog"]


def read_state(tid):
    try:
        with open(os.path.join(STATE, tid + ".json")) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


_TURN = re.compile(rb'"type": ?"(user|assistant)"')
_STOPPED = {}


def _claude_stopped_at(tid):
    p, _ = chat_file(tid)
    if not p:
        return 0
    try:
        st = os.stat(p)
        key = (st.st_size, st.st_mtime)
        if _STOPPED.get(p, (None,))[0] == key:
            return _STOPPED[p][1]
        with open(p, "rb") as f:
            f.seek(max(0, st.st_size - (256 << 10)))
            lines = f.read().split(b"\n")
    except OSError:
        return 0
    at = 0
    for line in reversed(lines):
        if not _TURN.search(line):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") not in ("user", "assistant") or o.get("isMeta") or o.get("isSidechain"):
            continue
        c = (o.get("message") or {}).get("content")
        texts = [c] if isinstance(c, str) else [x.get("text") or "" for x in c or [] if isinstance(x, dict)]
        if o["type"] == "user" and any(t.startswith("[Request interrupted") for t in texts):
            try:
                at = datetime.datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        break
    _STOPPED[p] = (key, at)
    return at


def _file_interrupted_at(p, conv):
    """When the last item of this jsonl conversation is an interrupted turn (file modification time), else 0."""
    try:
        st = os.stat(p)
        key = (st.st_size, st.st_mtime)
        if _STOPPED.get(p, (None,))[0] == key:
            return _STOPPED[p][1]
    except OSError:
        return 0
    items = _tail_items(p, conv)
    at = st.st_mtime if items and items[-1].get("role") == "system" and items[-1].get("text") == "Interrupted" else 0
    _STOPPED[p] = (key, at)
    return at


def _opencode_stopped_at(sid, host=""):
    """When opencode recorded an interrupted idle turn last (database modification time), else 0."""
    if not sid:
        return 0
    p = _oc_db(host)
    try:
        st = os.stat(p)
        key = (st.st_size, st.st_mtime)
    except OSError:
        return 0
    ck = ("opencode", p, sid)
    if _STOPPED.get(ck, (None,))[0] == key:
        return _STOPPED[ck][1]
    at = 0
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(p) + "?mode=ro", uri=True, timeout=1)
        try:
            row = db.execute("select type,data from session_message where session_id=? and type in ('idle','user','assistant') "
                             "order by seq desc limit 1", (sid,)).fetchone()
        finally:
            db.close()
        if row and row[0] == "idle":
            d = json.loads(row[1] or "{}")
            if isinstance(d, dict) and d.get("outcome") == "interrupted":
                at = st.st_mtime
    except (sqlite3.Error, ValueError):
        pass
    _STOPPED[ck] = (key, at)
    return at


def stopped_at(tid):
    """When the agent was interrupted, if that is the last thing in its conversation: no hook or event may say so, so
    the state would stay busy."""
    who = chat_agent(tid)
    if who == "claude":
        return _claude_stopped_at(tid)
    host = host_of(tid)
    if host == REMOTE_ID and not remote_ok():
        return 0
    if who == "pi":
        p = pi_session(tid)
        return _file_interrupted_at(p, _pi_items) if p else 0
    if who == "agy":
        sid = agy_session(tid, host=host)
        p = agy_file(sid, host) if sid else ""
        return _file_interrupted_at(p, _agy_items) if p and os.path.isfile(p) else 0
    if who == "opencode":
        return _opencode_stopped_at(opencode_session(tid), host)
    return 0


NAME_MAX = 40
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_TABS = threading.Lock()


def _tabs_path():
    return os.path.join(STATE, "tabs.json")


def tabs():
    try:
        with open(_tabs_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {"order": [], "names": {}}
    d = d if isinstance(d, dict) else {}
    order, names = d.get("order"), d.get("names")
    return {"order": [x for x in order if isinstance(x, str)] if isinstance(order, list) else [],
            "names": {k: v for k, v in names.items() if isinstance(v, str)} if isinstance(names, dict) else {}}


def _sorted(lst, order):
    """Terminals in the chosen order; unknown (new) ones at the end, in opening order."""
    pos = {x: i for i, x in enumerate(order)}
    return sorted(lst, key=lambda x: (pos.get(x["id"], len(pos)), x["created"], x["id"]))


def _tabs_edit(change):
    """Read, change (also receives the current ids in order), atomic write; closed terminals are dropped on the way."""
    with _TABS:
        cur = _list()
        live = {s["id"] for s in cur}
        d = tabs()
        change(d, [s["id"] for s in _sorted(cur, d["order"])])
        d = {"order": [x for x in dict.fromkeys(d["order"]) if x in live], "names": {k: v for k, v in d["names"].items() if k in live and v}}
        os.makedirs(STATE, exist_ok=True)
        tmp = _tabs_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, _tabs_path())
    snapshot()


def clean_name(name):
    """Tab name: control characters removed, spaces squeezed, NAME_MAX characters at most; empty means default name."""
    return " ".join(_CTRL.sub(" ", str(name or "")).split())[:NAME_MAX].strip()


def rename(tid, name):
    name = clean_name(name)
    _tabs_edit(lambda d, cur: d["names"].__setitem__(tid, name))
    return name


def reorder(ids):
    """Tabs of a view in their new order, permuted within the places they hold in the server's order, so a page with a
    stale list does not move other projects."""
    def change(d, cur):
        live = set(cur)
        want = [x for x in dict.fromkeys(ids) if isinstance(x, str) and x in live]
        sel = set(want)
        out = list(cur)
        for i, x in zip([i for i, y in enumerate(cur) if y in sel], want):
            out[i] = x
        d["order"] = out
    _tabs_edit(change)


def _list():
    r = tmux("list-sessions", "-F", "#{session_name}\t#{@repo}\t#{@kind}\t#{session_created}\t#{@made}\t#{pane_pid}\t#{@host}\t#{@show}")
    out = []
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        tid, repo, kind, created, made, pid, host, show = (line.split("\t") + [""] * 8)[:8]
        if TID.match(tid):
            out.append({"id": tid, "repo": repo, "kind": kind if kind in KINDS else "shell",
                        "pid": pid, "host": host if host in GHOSTS else "", **({"show": True} if show == "1" else {}),
                        "created": int(made) / 1e9 if made.isdigit() else int(created or 0)})
    return out


BG_HOLD = 600   # s: a turn ended with commands still running shows at once, but only notifies if nothing resumed by then


def sessions():
    """Open terminals, in the order chosen with the mouse, else oldest first."""
    tb = tabs()
    out = []
    for x in _list():
        tid, pid, host = x["id"], x.pop("pid"), x.get("host", "")
        down = host == REMOTE_ID and not remote_ok()
        if host == REMOTE_ID and not down:
            agy_sync(tid, pid)
        elif host == REMOTE_ID:
            agy_sync(tid, "")
        s = {} if down else claude_sync(tid, read_state(tid))
        if host == REMOTE_ID and not down and s.get("state") in ("busy", "wait"):
            info = proc_info(tid)
            if info and not info.get("agent") and time.time() - (s.get("t") or 0) > 15:
                s = {}
        st = s.get("state") if s.get("state") in ("busy", "wait", "done") else ""
        t = s.get("t") or 0
        if st in ("busy", "wait") and not down:
            at = stopped_at(tid)
            if at > t:
                st, t, s = "", at, {}
        row = {**x, "name": tb["names"].get(tid, ""),
               "state": st, "t": t, "msg": str(s.get("msg") or "")[:300], "unseen": st == "done" and t > seen_at(tid),
               "agent": str(s.get("agent") or AGENTS.get(x.get("kind", ""), "")),
               "chat": (who := chat_agent(tid, pid, x["kind"])), "queue": _queue_view(tid, who) if st == "busy" and not down else [],
               "ask": bool(s.get("ask")) and st == "wait",
               "bg": (bg := int(s.get("bg") or 0) if st == "done" else 0), "hold": bool(bg) and time.time() - t < BG_HOLD,
               "live": bool(not down and (proc_info(tid).get("agent") if host == REMOTE_ID else agent_live(pid)))}
        if down:
            row["offline"] = True
        out.append(row)
    return _sorted(out, tb["order"])


def find(tid):
    return next((s for s in sessions() if s["id"] == tid), None)


SERVICE_ENV = ("HOST", "PORT")
PROMPT_FIX = "PROMPT_COMMAND=PROMPT_END='\\n'"
PI_OSC52 = "PI_CLIPBOARD_OSC52=1"


# Variables of a tool that starts terminals (an agent runner) and must not leak into them:
# DASH_SCRUB_PREFIXES="FOO_,BAR_" drops variables by prefix, DASH_SCRUB_DIR drops values and PATH entries under that folder.
SCRUB_PREFIXES = tuple(p for p in os.environ.get("DASH_SCRUB_PREFIXES", "").split(",") if p)
SCRUB_DIR = os.path.realpath(os.path.expanduser(os.environ["DASH_SCRUB_DIR"])) if os.environ.get("DASH_SCRUB_DIR") else ""


def _scrubbed(k, v):
    return ((bool(SCRUB_PREFIXES) and k.startswith(SCRUB_PREFIXES))
            or bool(SCRUB_DIR and k != "PATH" and (v == SCRUB_DIR or v.startswith(SCRUB_DIR + os.sep))))


def scrub_env(env):
    env = {k: v for k, v in env.items() if not _scrubbed(k, v)}
    if SCRUB_DIR and "PATH" in env:
        env["PATH"] = os.pathsep.join(x for x in env["PATH"].split(os.pathsep)
                                      if x and not os.path.realpath(x).startswith(SCRUB_DIR + os.sep))
    return env


def create(repo, d, kind, env, cmd=None, host=""):
    """New tmux session in folder d. With systemd-run --scope the tmux server lives in its own unit and survives a
    dashboard restart. host = remote id: the program runs there, the tmux session stays here."""
    if host and host not in GHOSTS:
        raise RuntimeError("unknown host: " + str(host))
    tid = "t" + secrets.token_hex(4)
    env = scrub_env({k: v for k, v in env.items() if k not in SERVICE_ENV and not k.startswith("DASH_")})
    r = subprocess.run(["tmux", "-L", SOCK, "show-environment", "-g"], capture_output=True, text=True, timeout=5,
                       stdin=subprocess.DEVNULL)
    glob = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l) if r.returncode == 0 else {}
    for k in [*SERVICE_ENV, *(k for k, v in glob.items() if _scrubbed(k, v))]:
        subprocess.run(["tmux", "-L", SOCK, "set-environment", "-g", "-u", k], capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
    if "PATH" in glob and scrub_env({"PATH": glob["PATH"]})["PATH"] != glob["PATH"]:
        subprocess.run(["tmux", "-L", SOCK, "set-environment", "-g", "PATH", scrub_env({"PATH": glob["PATH"]})["PATH"]],
                       capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
    cmd = cmd or []
    if host:
        launch = _remote_launch(_remote_script(kind, repo, d, tid, cmd or None))
    else:
        if cmd:
            cmd = ["bash", "-lc", shlex.join(cmd) + "; exec bash -l"]
        elif kind in PROGRAMS:
            prog = _opencode_cmd(kind) if kind in ("opencode", "opencode-auto") else PROGRAMS[kind]
            cmd = ["bash", "-lc", prog + "; exec bash -l"]
        launch = cmd
    opts = ["set-option", "-t", tid, "@repo", repo, ";", "set-option", "-t", tid, "@kind", kind,
            ";", "set-option", "-t", tid, "@made", str(time.time_ns())]
    if os.environ.get("DASH_SHOW") == "1":
        opts += [";", "set-option", "-t", tid, "@show", "1"]
    if host:
        opts += [";", "set-option", "-t", tid, "@host", host]
    scope = [] if os.environ.get("DASH_SCOPE") == "0" or not shutil.which("systemd-run") else ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--"]
    r = subprocess.run([*scope,
                        "tmux", "-L", SOCK, "-f", CONF, "new-session", "-d", "-s", tid, "-c", d, "-x", str(CHAT_COLS), "-y", str(CHAT_ROWS),
                        "-e", "DASH_TERM=" + tid, "-e", "DASH_TERM_STATE=" + STATE, "-e", "DASH_REPO=" + repo, "-e", "DASH_OPENER=" + os.environ.get("DASH_OPENER", ""),
                        "-e", PROMPT_FIX, "-e", PI_OSC52, "-e", "PATH=" + TERMBIN + ":" + env.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                        "-e", "BROWSER=" + os.path.join(TERMBIN, "xdg-open"), *launch, ";", *opts],
                       env=env, cwd=d, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-200:] or "tmux refused")
    snapshot()
    return tid


def kill(tid):
    tmux("kill-session", "-t", "=" + tid)
    _forget(tid)
    snapshot()


def _forget(tid):
    for ext in (".json", ".seen", ".claude.json", ".pi.json", ".opencode.json", ".agy.json", ".proc.json", ".auto", ".tmp", ".pi.tmp", ".opencode.tmp"):
        try:
            os.remove(os.path.join(STATE, tid + ext))
        except OSError:
            pass


_SNAP = threading.Lock()


def _open_path():
    return os.path.join(STATE, "open.json")


def _boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        return ""


def snapshot():
    """Write open.json; nothing if tmux does not answer (an empty list by mistake would lose the terminals at next
    start)."""
    r = tmux("list-sessions", "-F", "#{session_name}\t#{session_path}")
    if r.returncode and "no server running" not in (r.stderr or "") and "error connecting" not in (r.stderr or ""):
        return
    paths = dict(line.split("\t", 1) for line in r.stdout.splitlines() if "\t" in line) if r.returncode == 0 else {}
    tb = tabs()
    terms = [{"id": s["id"], "repo": s["repo"], "kind": s["kind"], "dir": paths.get(s["id"], ""),
              "name": tb["names"].get(s["id"], ""), "auto": is_auto(s["id"]), "host": s.get("host", "")}
             for s in _sorted(_list(), tb["order"])]
    with _SNAP:
        os.makedirs(STATE, exist_ok=True)
        tmp = _open_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"boot": _boot_id(), "t": time.time(), "terms": terms}, f, ensure_ascii=False)
        os.replace(tmp, _open_path())


def restore(env, snap=None, force=False):
    """Reopen the terminals of open.json when tmux has none left. Returns [(old id, new id)]; state files of old ids are
    removed."""
    if snap is None:
        try:
            with open(_open_path(), encoding="utf-8") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            return []
    terms = [t for t in (snap.get("terms") or []) if isinstance(t, dict) and TID.match(str(t.get("id", "")))]
    if not terms or (_list() and not force):
        return []
    remote = any(t.get("host") in GHOSTS for t in terms)
    if remote and not remote_ready():
        terms = [t for t in terms if t.get("host") not in GHOSTS]
    done, home = [], os.path.expanduser(REPOS_DIR)
    for t in terms:
        kind = t.get("kind") if t.get("kind") in KINDS else "shell"
        host = t.get("host") if t.get("host") in GHOSTS else ""
        d = t.get("dir") if os.path.isdir(str(t.get("dir") or "")) else home
        cmd = None
        if kind in ("claude", "claude-ask"):
            p, sid = chat_file(t["id"], host)
            if p and re.fullmatch(r"[0-9a-f-]{36}", sid):
                cmd = PROGRAMS[kind].split() + ["--resume", sid]
                if host == REMOTE_ID:
                    default = p.startswith(REMOTE_MOUNT + "/.claude/projects/")
                    other = re.match("^" + re.escape(REMOTE_MOUNT) + r"/\.local/share/claude-[A-Za-z0-9_.-]+/projects/", p)
                    if other and not default:
                        cmd = ["env", "CLAUDE_CONFIG_DIR=" + _unmap_remote_local(p[:p.rindex("/projects/")])] + cmd
                elif not p.startswith(PROJECTS + os.sep):
                    cmd = ["env", "CLAUDE_CONFIG_DIR=" + p[:p.rindex("/projects/")]] + cmd
        elif kind == "pi":
            p = pi_session(t["id"])
            if p and not host:
                cmd = ["pi", "--session", p]
        elif kind in ("opencode", "opencode-auto"):
            sid = opencode_session(t["id"])
            if sid:
                cmd = _opencode_cmd(kind).split() + ["--session", sid]
        elif kind in ("agy", "agy-auto"):
            conv = agy_session(t["id"], host=host)
            ap = agy_file(conv, host) if conv else ""
            if conv and ap and (host != REMOTE_ID or remote_ok()) and os.path.isfile(ap):
                cmd = PROGRAMS[kind].split() + ["--conversation", conv]
        try:
            if host:
                new = create(str(t.get("repo") or HOME_REPOS), d, kind, env, cmd, host=host)
            else:
                new = create(str(t.get("repo") or HOME_REPOS), d, kind, env, cmd)
        except (RuntimeError, OSError, subprocess.SubprocessError):
            continue
        done.append((t["id"], new))
        if kind in ("opencode", "opencode-auto") and sid:
            try:
                with open(os.path.join(STATE, new + ".opencode.json"), "w") as f:
                    json.dump({"session": sid, "t": time.time()}, f)
            except OSError:
                pass
        if t.get("auto"):
            set_auto(new)
        if t.get("name"):
            rename(new, t["name"])
    reorder([n for _, n in done])
    for old, _ in done:
        _forget(old)
    snapshot()
    return done


PROJECTS = os.path.realpath(os.path.expanduser("~/.claude/projects"))
OTHER_PROJECTS = re.compile("^" + re.escape(os.path.realpath(os.path.expanduser("~/.local/share"))) + r"/claude-[A-Za-z0-9_.-]+/projects/")
CHAT_TAIL = 6 << 20
CHAT_MAX = 400
CHAT_OLD = 250
CHAT_BACK = 48 << 20
_TAG = re.compile(r"<(system-reminder|local-command-caveat)>.*?</\1>", re.S)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def chat_file(tid, host=None):
    """Conversation file of this terminal, as noted by the hook; only under ~/.claude/projects (or another config
    folder's projects)."""
    if host is None:
        host = host_of(tid)
    try:
        with open(os.path.join(STATE, tid + ".claude.json")) as f:
            d = json.load(f)
        raw = str(d.get("transcript") or "")
    except (OSError, ValueError, AttributeError):
        return None, ""
    if host == REMOTE_ID:
        if not remote_ok():
            return None, ""
        mp = _remote_local(raw)
        if not mp:
            return None, ""
        p = os.path.realpath(mp)
        other = re.compile("^" + re.escape(REMOTE_MOUNT) + r"/\.local/share/claude-[A-Za-z0-9_.-]+/projects/")
        ok = p.startswith(REMOTE_MOUNT + "/.claude/projects/") or other.match(p)
    else:
        try:
            p = os.path.realpath(raw)
        except (OSError, ValueError):
            return None, ""
        ok = p.startswith(PROJECTS + os.sep) or OTHER_PROJECTS.match(p)
    if not ok or not p.endswith(".jsonl") or not os.path.isfile(p):
        return None, ""
    return p, str(d.get("session") or "")


def _cut(t, n):
    t = str(t)
    return t if len(t) <= n else t[:n] + f"\n… ({len(t) - n} more characters)"


def _summary(name, i):
    """What a tool call does, on one line (collapsed card)."""
    if not isinstance(i, dict):
        return ""
    for k in {"Bash": ("command", "description"), "Read": ("file_path",), "Write": ("file_path",), "Edit": ("file_path",),
              "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",), "Grep": ("pattern",), "Glob": ("pattern",),
              "WebFetch": ("url",), "WebSearch": ("query",), "Agent": ("description",), "Task": ("description",),
              "Skill": ("skill",), "TaskManage": ("summary", "action"), "Subagents": ("summary", "action"),
              "SendMessage": ("message", "recipient"), "DefineAgent": ("name", "description"),
              "Schedule": ("when", "prompt"), "Workflow": ("description",), "Swarm": ("summary", "action"),
              "AskUserQuestion": ("question",), "McpResource": ("uri", "server")}.get(name, ()):
        if i.get(k):
            return str(i[k]).strip().splitlines()[0][:200]
    v = next((v for v in i.values() if isinstance(v, str) and v.strip()), "")
    return v.strip().splitlines()[0][:200] if v else ""


def _user_text(t):
    """Text typed by the user, or a system line: /command, local command output, interruption."""
    m = re.search(r"<command-name>(.*?)</command-name>", t, re.S)
    if m:
        a = re.search(r"<command-args>(.*?)</command-args>", t, re.S)
        return "system", (m.group(1).strip() + " " + (a.group(1).strip() if a else "")).strip()
    m = re.search(r"<local-command-(stdout|stderr)>(.*?)</local-command-\1>", t, re.S)
    if m:
        return "out", _out_fr(_ANSI.sub("", m.group(2)).strip())
    t = re.sub(r"</?pasted_content[^>]*>\n?", "", _TAG.sub("", t)).strip()
    if t.startswith("[Request interrupted"):
        return "system", "Interrupted"
    if t.startswith("<task-notification>"):
        m = re.search(r"<summary>(.*?)</summary>", t, re.S)
        return "system", "Background task: " + (m.group(1).strip() if m else "finished")
    return "user", t


_AGENT_MSG = re.compile(r"(?:Another Claude session sent a message:\s*)?<agent-message\b([^>]*)>(.*)</agent-message>", re.S)


_CROSS_MSG = re.compile(r"(?:Another Claude session sent a message:\s*)?(<cross-session-message\b[^>]*>)(.*)(</cross-session-message>)", re.S)


def _agent_message(uid, t, origin):
    """Message of a subagent or of another session, which Claude receives in place of a user message (mid-turn, or to
    start a turn): who wrote it and its own text, without the instructions to the model around it. None when t is not one."""
    m = _CROSS_MSG.match(t.strip())
    if m:  # the page reads the sender's name in the tag
        return {"id": uid, "role": "agent", "cross": True, "text": m.group(1) + _cut(m.group(2), 60000) + m.group(3)}
    m = _AGENT_MSG.match(t.strip())
    if not m:
        return None
    sender, body = re.search(r'\bfrom="([^"]*)"', m.group(1)), m.group(2).strip()
    report = body.startswith("[Subagent hand-back]")
    if report:
        body = re.sub(r"^  ", "", body.partition("The report follows:\n")[2] or body, flags=re.M)
        body = re.sub(r"\A(?:\s*\[harness: [^\n]*\]\n)+", "", body).strip()
    return {"id": uid, "role": "agent", "from": sender.group(1) if sender else "", "report": report, "text": _cut(body, 60000),
            "name": str(origin.get("name") or "") if isinstance(origin, dict) else ""}


_OUT_FR = ((re.compile(r"^Set model to `?(.+?)`?( and saved as your default for new sessions)?$", re.S),
            lambda m: "Model: " + m.group(1) + (" (also for future sessions)" if m.group(2) else "")),
           (re.compile(r"^Set effort level to (\w+)( \(saved as your default for new sessions\))?:.*$", re.S),
            lambda m: "Effort: " + m.group(1) + (" (also for future sessions)" if m.group(2) else "")),
           (re.compile(r"^Kept model as (.+)$", re.S), lambda m: "Model unchanged: " + m.group(1).strip("`")))


def _out_fr(t):
    for r, f in _OUT_FR:
        m = r.match(t)
        if m:
            return f(m)
    return t


def _progress_note(t, stop):
    """Claude's readable "thinking" before a tool is a short note to the user about what it found and does next; its real
    reasoning arrives empty. Anything longer or structured is a reasoning summary."""
    return stop == "tool_use" and len(t) <= 600 and "\n\n" not in t and not t.startswith("**")


def _save_image(source):
    """A picture stored as base64 in a Claude transcript, written as a file the page previews like any other: its path,
    or "" when it is not a png, jpg, gif or webp or cannot be written."""
    try:
        data = source["data"]
        head = base64.b64decode(data[:16])
        ext = next((e for m, e in ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif")) if head.startswith(m)), "")
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            ext = "webp"
        if not ext:
            return ""
        p = os.path.join(TERM_IMG, f"image-{hashlib.sha1(data.encode()).hexdigest()[:16]}.{ext}")
        if os.path.isfile(p):
            os.utime(p)  # still shown: the weekly cleanup of uploads keeps it
        else:
            os.makedirs(TERM_IMG, exist_ok=True)
            tmp = f"{p}.{os.urandom(4).hex()}"
            with open(tmp, "wb") as f:
                f.write(base64.b64decode(data))
            os.replace(tmp, p)
        return p
    except (KeyError, TypeError, ValueError, OSError):
        return ""


def _remote_items(o, n):
    """_items of a transcript of the remote machine: saved pictures are named as that machine sees them, which is what
    /api/term/media expects for its terminals."""
    items = _items(o, n)
    for x in items:
        if x.get("images"):
            try:
                x["images"] = [_to_remote_view(p) for p in x["images"]]
            except ValueError:
                pass  # DASH_TERM_IMG outside the home folder: not shared, attachments do not work there
    return items


def _items(o, n):
    """Displayable items of one transcript line. Claude's texts carry note: True before a tool (progress), False when the
    text ends the turn (the answer), nothing when the transcript does not say."""
    if not isinstance(o, dict) or o.get("isSidechain") or o.get("isCompactSummary"):
        return []
    uid, typ = str(o.get("uuid") or n), o.get("type")
    if o.get("isMeta"):
        x = _agent_message(uid, _blocks_text((o.get("message") or {}).get("content")), o.get("origin")) if typ == "user" else None
        return [x] if x else []
    a = o.get("attachment") if typ == "attachment" else None
    if isinstance(a, dict) and a.get("type") == "queued_command" and a.get("prompt"):
        p, pics = a["prompt"], []
        if isinstance(p, list):
            pics = [s for x in p if isinstance(x, dict) and x.get("type") == "image" and (s := _save_image(x.get("source")))]
            p = "\n".join(str(x.get("text", "")) for x in p if isinstance(x, dict) and x.get("type") == "text")
        x = _agent_message(uid, str(p), a.get("origin"))
        if x:
            return [x]
        role, t = _user_text(str(p))
        if pics and role == "user":
            return [{"id": uid, "role": role, "text": _cut(t or "[image]", 60000), "images": pics}]
        return [{"id": uid, "role": role, "text": _cut(t, 60000)}] if t else []
    if typ == "system" and o.get("subtype") == "local_command" and isinstance(o.get("content"), str):
        role, t = _user_text(o["content"])
        return [{"id": uid, "role": role, "text": _cut(t, 60000)}] if t and role != "user" else []
    if typ == "system" and o.get("subtype") == "stop_hook_summary":
        return [{"id": uid, "role": "turn"}]
    if typ == "system":
        return [{"id": uid, "role": "system", "text": "Conversation summarized to free up space"}] if o.get("subtype") == "compact_boundary" else []
    if typ not in ("user", "assistant"):
        return []
    c, stop = (o.get("message") or {}).get("content"), (o.get("message") or {}).get("stop_reason")
    blocks = [{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else []
    out, ran = [], o.get("toolUseResult")
    pics, pic_id = [], ""
    agent = str(ran.get("agentId") or "") if isinstance(ran, dict) else ""
    for j, b in enumerate(blocks):
        if not isinstance(b, dict):
            continue
        bid, bt = f"{uid}.{j}", b.get("type")
        if bt == "text" and str(b.get("text", "")).strip():
            role, t = _user_text(str(b["text"])) if typ == "user" else ("assistant", str(b["text"]).strip())
            if t:
                x = {"id": bid, "role": role, "text": _cut(t, 60000)}
                if typ == "assistant":
                    model = (o.get("message") or {}).get("model")
                    if o.get("isApiErrorMessage") and o.get("error") == "rate_limit":
                        x["limit"] = True  # the page shows it apart from the answers
                    elif model and model != "<synthetic>":
                        x["model"] = str(model)  # what the Chat's model selector shows
                out.append({**x, "note": stop == "tool_use"} if typ == "assistant" and stop else x)
        elif bt == "thinking" and typ == "assistant" and str(b.get("thinking", "")).strip():
            t = str(b["thinking"]).strip()
            out.append({"id": bid, "role": "note", "text": t} if _progress_note(t, stop)
                       else {"id": bid, "role": "thinking", "text": _cut(t, 20000), "fold": True})
        elif bt == "image":
            saved = _save_image(b.get("source")) if typ == "user" else ""
            if saved:
                pics.append(saved)
                pic_id = pic_id or bid
            else:
                out.append({"id": bid, "role": "user", "text": "[image]"})
        elif bt == "tool_use":
            i = b.get("input") if isinstance(b.get("input"), dict) else {}
            out.append({"id": bid, "role": "tool", "tool": str(b.get("id", "")), "name": str(b.get("name", "")),
                        "summary": _summary(b.get("name"), i), "input": {k: _cut(v, 4000) if isinstance(v, str) else v if len(json.dumps(v)) < 4000
                                                                     else _cut(json.dumps(v, ensure_ascii=False, indent=1), 4000) for k, v in i.items()}})
        elif bt == "server_tool_use":
            i = b.get("input") if isinstance(b.get("input"), dict) else {}
            out.append({"id": bid, "role": "tool", "tool": str(b.get("id", "")), "name": str(b.get("name", "")),
                        "summary": _summary(b.get("name"), i), "input": {k: _cut(v, 4000) for k, v in i.items() if isinstance(v, str)}})
        elif bt.endswith("_tool_result") and bt != "tool_result":
            r = b.get("content")
            t = r.get("text", "") if isinstance(r, dict) and r.get("type") == "text" else ""
            out.append({"id": bid, "role": "result", "tool": str(b.get("tool_use_id", "")), "text": _cut(t, 6000),
                        "error": isinstance(r, dict) and str(r.get("type", "")).endswith("error")})
        elif bt == "tool_result":
            r = b.get("content")
            if isinstance(r, list):
                r = "\n".join(x.get("text", "") if x.get("type") == "text" else "[image]" for x in r if isinstance(x, dict))
            out.append({"id": bid, "role": "result", "tool": str(b.get("tool_use_id", "")), "text": _cut(_ANSI.sub("", str(r or "")), 6000),
                        "error": bool(b.get("is_error")), **({"agent": agent} if agent else {})})
    if pics:  # shown in the bubble of the text they were sent with
        x = next((x for x in out if x["role"] == "user" and x["text"] != "[image]"), None)
        if not x:
            x = {"id": pic_id, "role": "user", "text": "[image]"}
            out.append(x)
        x["images"] = pics
    return out


_TOOLS = {"bash": "Bash", "shell": "Bash", "read": "Read", "edit": "Edit", "write": "Write", "grep": "Grep", "glob": "Glob", "find": "Glob",
          "ls": "Glob", "websearch": "WebSearch", "webfetch": "WebFetch", "subagent": "Agent", "task": "Agent", "skill": "Skill", "todowrite": "TodoWrite"}


def _tool_item(iid, call, name, i):
    """A pi or opencode tool call with Claude's names and fields, which the page knows how to show."""
    i = dict(i) if isinstance(i, dict) else {}
    n = _TOOLS.get(str(name).lower(), str(name))
    if n in ("Read", "Edit", "Write"):
        for k in ("path", "filePath"):
            if k in i:
                i["file_path"] = i.pop(k)
    if n == "Edit":
        e = i.get("edits")
        if isinstance(e, list) and len(e) == 1 and isinstance(e[0], dict):
            i.update(e[0])
            i.pop("edits")
        for new, olds in (("old_string", ("oldText", "oldString")), ("new_string", ("newText", "newString"))):
            for o in olds:
                if o in i:
                    i[new] = i.pop(o)
    if n == "Glob" and "pattern" not in i and i.get("path"):
        i["pattern"] = i["path"]
    return {"id": iid, "role": "tool", "tool": str(call or iid), "name": n, "summary": _summary(n, i),
            "input": {k: _cut(v, 4000) if isinstance(v, str) else v if len(json.dumps(v)) < 4000
                      else _cut(json.dumps(v, ensure_ascii=False, indent=1), 4000) for k, v in i.items()}}


def _blocks_text(c):
    if isinstance(c, str):
        return c
    return "\n".join(str(x.get("text", "")) if x.get("type") == "text" else "[image]" for x in c or [] if isinstance(x, dict))


def _pi_items(o, n):
    if not isinstance(o, dict):
        return []
    uid = str(o.get("id") or n)
    if o.get("type") == "compaction":
        return [{"id": uid, "role": "system", "text": "Conversation summarized to free up space"}]
    m = o.get("message")
    if o.get("type") != "message" or not isinstance(m, dict):
        return []
    role, c = m.get("role"), m.get("content")
    if role == "toolResult":
        return [{"id": uid, "role": "result", "tool": str(m.get("toolCallId", "")), "text": _cut(_ANSI.sub("", _blocks_text(c)), 6000),
                 "error": bool(m.get("isError"))}]
    if role == "bashExecution":
        return [_tool_item(uid, uid, "bash", {"command": str(m.get("command", ""))}),
                {"id": uid + ".r", "role": "result", "tool": uid, "text": _cut(_ANSI.sub("", str(m.get("output", ""))), 6000), "error": bool(m.get("exitCode"))}]
    if role not in ("user", "assistant"):
        return []
    out = []
    for j, b in enumerate([{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else []):
        bt, bid = b.get("type") if isinstance(b, dict) else "", f"{uid}.{j}"
        if bt == "text" and str(b.get("text", "")).strip():
            out.append({"id": bid, "role": role, "text": _cut(str(b["text"]).strip(), 60000)})
        elif bt == "thinking" and str(b.get("thinking", "")).strip():
            out.append({"id": bid, "role": "thinking", "text": _cut(str(b["thinking"]).strip(), 20000), "fold": True})
        elif bt == "image":
            out.append({"id": bid, "role": role, "text": "[image]"})
        elif bt == "toolCall":
            out.append(_tool_item(bid, b.get("id"), b.get("name"), b.get("arguments")))
    if role == "assistant" and m.get("stopReason") == "aborted":
        out.append({"id": uid + ".x", "role": "system", "text": "Interrupted"})
    elif role == "assistant" and m.get("stopReason") == "error":
        out.append({"id": uid + ".x", "role": "out", "text": _cut(str(m.get("errorMessage") or "Error"), 2000)})
    return out


# ---- Antigravity CLI (agy) ----
AGY_DIR = os.environ.get("DASH_AGY_DIR") or os.path.expanduser("~/.gemini/antigravity-cli")
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_AGY_LOCK = re.compile(rf"/presence/({_UUID})\.lock$")
_AGY_HEAD = re.compile(r"\A(?:(?:Created|Completed) At: .*\n)+(?:A pre-tool hook changed .*\n+)?(?:(?:Command exited with code 0\.\n+(?:Command output:\n)?)|Encountered error in step execution: )?")


def agy_file(conv, host=""):
    base = REMOTE_MOUNT + "/.gemini/antigravity-cli" if host == REMOTE_ID else AGY_DIR
    return os.path.join(base, "brain", conv, ".system_generated", "logs", "transcript_full.jsonl")


def _agy_tool(name, a):
    """Claude's name and fields for an agy tool call."""
    a = dict(a) if isinstance(a, dict) else {}
    low, about = {k.lower(): v for k, v in a.items()}, a.pop("toolSummary", "")
    if name == "run_command":
        return "Bash", {"command": str(a.get("CommandLine") or ""), **({"description": about} if about else {})}
    if name == "read_file":
        extra = {k: v for k, v in (("start_line", a.get("StartLine")), ("end_line", a.get("EndLine"))) if v is not None}
        return "Read", {"file_path": str(a.get("Path") or ""), **extra}
    if name == "write_file":
        return "Write", {"file_path": str(a.get("Path") or ""), "content": str(a.get("Content") or "")}
    if name == "edit_file":
        e = [{"old_string": x.get("Target") or "", "new_string": x.get("Replacement") or ""} for x in a.get("Edits") or [a] if isinstance(x, dict)]
        f = {"file_path": str(a.get("Path") or "")}
        return ("Edit", {**f, **e[0]}) if len(e) == 1 else ("MultiEdit", {**f, "edits": e})
    if name == "search_web":
        return "WebSearch", {"query": str(low.get("query") or about)}
    if name == "invoke_subagent":
        return "Agent", {"description": str(about or a.get("Role") or a.get("TypeName") or ""), **a}
    if name == "ask_question":
        q = [str(x.get("question") or "") for x in a.get("questions") or [] if isinstance(x, dict)]
        return "AskUserQuestion", {"question": "\n".join(q), **a}
    if name == "update_steps":
        mark = {"done": "✓", "in_progress": "▸", "failed": "✗", "skipped": "–"}
        return "TodoWrite", {"todos": "\n".join(f"{mark.get(x.get('status'), '·')} {x.get('title') or ''}"
                                                for x in a.get("steps") or [] if isinstance(x, dict))}
    if name == "manage_task":
        act = str(a.get("Action") or "").strip()
        tid = str(a.get("TaskId") or "").rsplit("/", 1)[-1]
        return "TaskManage", {"action": act, **({"task_id": tid} if tid else {}), **({"input": str(a["Input"])} if a.get("Input") else {}),
                              "summary": f"{act} {tid}".strip()}
    if name == "manage_subagents":
        act = str(a.get("Action") or "").strip()
        ids = [str(x) for x in a.get("ConversationIds") or []]
        return "Subagents", {"action": act, **({"ids": ids} if ids else {}), "summary": f"{act} {', '.join(ids)}".strip()}
    if name == "send_message":
        return "SendMessage", {"recipient": str(a.get("Recipient") or ""), "message": str(a.get("Message") or "")}
    if name == "define_subagent":
        return "DefineAgent", {"name": str(a.get("Name") or ""), "description": str(a.get("Description") or ""),
                               **({"system_prompt": str(a["SystemPrompt"])} if a.get("SystemPrompt") else {})}
    if name == "schedule":
        when = str(a.get("CronExpression") or (f"in {a['DurationSeconds']}s" if a.get("DurationSeconds") is not None else ""))
        return "Schedule", {"when": when, "prompt": str(a.get("Prompt") or "")}
    if name == "run_workflow":
        return "Workflow", {"description": str(a.get("Description") or about or a.get("ScriptPath") or ""), **a}
    if name == "swarm":
        act = str(a.get("action") or "").strip()
        who = str(a.get("name") or a.get("title") or "").strip()
        return "Swarm", {**a, "summary": f"{act} {who}".strip()}
    if name in ("list_resources", "read_resource"):
        return "McpResource", {"server": str(a.get("ServerName") or "").removeprefix("claude-bridge_"),
                               **({"uri": str(a["Uri"])} if a.get("Uri") else {})}
    if name == "call_mcp_tool":
        arg = low.get("arguments")
        return f"mcp__{str(low.get('servername') or '').removeprefix('claude-bridge_')}__{low.get('toolname') or ''}", arg if isinstance(arg, dict) else {}
    return str(name), {**({"description": about} if about else {}), **a}


_LIMIT_TEXT = re.compile(r"RESOURCE_EXHAUSTED|quota (?:exhausted|exceeded|reached)|rate.?limit|usage limit", re.I)


def _agy_items(o, n):
    """Items of one agy step. The result of the i-th call of an answer (step p) is step p+1+i."""
    if not isinstance(o, dict) or not isinstance(o.get("step_index"), int):
        return []
    k, typ, st = o["step_index"], o.get("type"), o.get("status")
    uid, text = str(k), str(o.get("content") or "")
    if typ == "USER_INPUT":
        m = re.search(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", text, re.S)
        media = [x for x in o.get("media") or [] if isinstance(x, dict)]
        imgs = [str(x["uri"]) for x in media if str(x.get("uri") or "").startswith("/")]
        text = ((m.group(1) if m else text).strip() + "\n[image]" * (len(media) - len(imgs))).strip()
        if not text and not imgs:
            return []
        return [{"id": uid, "role": "user", "text": _cut(text, 60000), **({"images": imgs} if imgs else {})}]
    if typ == "CHECKPOINT":
        return [{"id": uid, "role": "system", "text": "Conversation summarized to free up space"}]
    if typ == "SYSTEM_MESSAGE":
        return []
    if typ == "PLANNER_RESPONSE":
        out = []
        if str(o.get("thinking") or "").strip():
            out.append({"id": uid + ".t", "role": "thinking", "text": _cut(str(o["thinking"]).strip(), 20000), "fold": True})
        if text.strip():
            out.append({"id": uid, "role": "assistant", "text": _cut(text.strip(), 60000)})
        if st == "CANCELED":
            return out + [{"id": uid + ".x", "role": "system", "text": "Interrupted"}]
        for i, c in enumerate(o.get("tool_calls") or []):
            if isinstance(c, dict):
                out.append(_tool_item(f"{k}.{i}", str(k + 1 + i), *_agy_tool(c.get("name"), c.get("args"))))
        return out
    if o.get("source") != "MODEL":
        err = text.strip() or str(o.get("error") or "").strip()
        if not err or "ERROR" not in str(typ) and st != "ERROR":  # the same steps as agy_limit_of
            return []
        return [{"id": uid, "role": "out", "text": _cut(err, 2000), **({"limit": True} if _LIMIT_TEXT.search(err) else {})}]
    body = _ANSI.sub("", re.sub(r"\r+\n", "\n", _AGY_HEAD.sub("", text))).strip() or (str(o.get("error") or "").strip() if st == "ERROR" else "")
    out = [{"id": uid, "role": "result", "tool": uid, "text": _cut(body, 6000),
            "error": st == "ERROR" or bool(o.get("exit_code"))}]
    return out + ([{"id": uid + ".x", "role": "system", "text": "Interrupted"}] if st == "CANCELED" else [])


def agy_pid(tid, pid=""):
    """agy process holding this terminal ("" if none). On the remote machine, read from the monitor."""
    if host_of(tid) == REMOTE_ID:
        if not remote_ok():
            return ""
        info = proc_info(tid)
        return str(info.get("pid") or "") if info.get("agent") == "agy" else ""
    pid = pid or tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_pid}").stdout.strip()
    who, p = _agent(pid) if str(pid).isdigit() else ("", "")
    return p if who == "agy" else ""


def _agy_note(tid):
    try:
        with open(os.path.join(STATE, tid + ".agy.json")) as f:
            s = str(json.load(f).get("session") or "")
    except (OSError, ValueError, AttributeError):
        return ""
    return s if re.fullmatch(_UUID, s) else ""


def agy_session(tid, p=None, host=None):
    """agy conversation of this terminal: the one its process holds open, noted so it can be restored."""
    if host is None:
        host = host_of(tid)
    note = _agy_note(tid)
    if host == REMOTE_ID:
        return note if re.fullmatch(_UUID, note) else ""
    p = agy_pid(tid) if p is None else p
    if not p:
        return note
    try:
        fds = [os.path.join(f"/proc/{p}/fd", f) for f in os.listdir(f"/proc/{p}/fd")]
    except OSError:
        return note
    for f in fds:
        try:
            m = _AGY_LOCK.search(os.readlink(f))
        except OSError:
            continue
        if m:
            if m[1] != note:
                os.makedirs(STATE, exist_ok=True)
                tmp = os.path.join(STATE, f"{tid}.agy.{threading.get_ident()}.tmp")
                with open(tmp, "w") as h:
                    json.dump({"session": m[1], "t": time.time()}, h)
                os.replace(tmp, os.path.join(STATE, tid + ".agy.json"))
            return m[1]
    return ""


def _screen(tid, back=0):
    r = tmux("capture-pane", "-p", *(["-S", str(-back)] if back else []), "-t", "=" + tid + ":")
    return r.stdout if r.returncode == 0 else ""


def _styled(tid):
    """Screen with its colors: an agent's menu may show its current line by color only."""
    r = tmux("capture-pane", "-p", "-e", "-t", "=" + tid + ":")
    return r.stdout if r.returncode == 0 else ""


def _live(tid):
    """Agent holding this terminal, "" for a shell."""
    if host_of(tid) == REMOTE_ID:
        return str(proc_info(tid).get("agent") or "") if remote_ok() else ""
    pid = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_pid}").stdout.strip()
    return agent_live(pid) if pid.isdigit() else ""


def window(tid, who=None):
    """Window the agent opened over its message box (dialog.read), or None."""
    who = _live(tid) if who is None else who
    return dialog.read(who, _styled(tid)) if who else None


def _agy_band(ansi):
    """The permission a sub-agent of agy asks in a band above the message box, or None. It is no window: the main agent
    still takes messages. whole: its command is read entirely, so it may be approved from the page."""
    band = agy_screen("\n".join(l.text for l in dialog.lines(ansi))).get("band")
    if not band:
        return None
    lines = band[:next((i for i, l in enumerate(band) if l.startswith("ctrl+k approve")), len(band))]
    text = "\n".join(lines).strip()
    at = next((i for i, l in enumerate(lines) if l.startswith("● ")), len(lines))
    cmd = "\n".join(lines[at:]).strip()
    whole = bool(cmd) and cmd.count("(") == cmd.count(")") and not re.search(r"…|\.\.\.\)?$|\bmore lines?\b|to expand", cmd, re.M)
    return {"text": text, "whole": whole, "sig": "band:" + hashlib.sha1(text.encode()).hexdigest()[:16]}


def _box_shown(who, ansi):
    """The agent's own message box is on screen: nothing is waiting for a key."""
    L = dialog.lines(ansi)
    return agy_screen("\n".join(l.text for l in L))["box"] is not None if who == "agy" else dialog._input(who, L)


CHAT_COLS, CHAT_ROWS = 120, 48


TALL_ROWS = 2000
_TALL = set()  # terminals made taller than usual by _whole


def _alone(tid):
    """Nobody looks at this terminal: no page, no real terminal (tmux attach). Its size is free."""
    with SIZES.lock:
        if SIZES.conns.get(tid):
            return False
    return tmux("display-message", "-p", "-t", "=" + tid + ":", "#{session_attached}").stdout.strip() in ("", "0")


def _roomy(tid):
    """No page shows this terminal: give it a screen large enough for a whole question, whatever the phone that showed
    it last. Its next viewer sets its own size again."""
    if not _alone(tid):
        _TALL.discard(tid)
        return
    win = SIZES._win(tid)
    if win and (win[0] < 90 or win[1] < 40):
        SIZES._manual()
        SIZES._resize(tid, max(win[0], CHAT_COLS) if win[0] >= 90 else CHAT_COLS, CHAT_ROWS)


def _whole(tid, who, ansi, d):
    """A window longer than the screen (file to create, long diff): what is approved must be read whole, so the terminal
    gets the height it lacks while nobody looks at it, and its usual one back afterwards. Returns (screen, window)."""
    if not (d["cut"] if d else not _box_shown(who, ansi) and dialog.scrolled(ansi)):
        if not d and tid in _TALL:
            _TALL.discard(tid)
            if _alone(tid):
                SIZES._resize(tid, CHAT_COLS, CHAT_ROWS)
        return ansi, d
    lock = _ANSWER.setdefault(tid, threading.Lock())
    if not _alone(tid) or not lock.acquire(blocking=False):
        return ansi, d
    try:
        for _ in range(5):
            win = SIZES._win(tid)
            if not win or win[1] >= TALL_ROWS:
                break
            if d and d["grow"]:
                press(tid, d["grow"])
            SIZES._manual()
            _TALL.add(tid)
            SIZES._resize(tid, win[0], win[1] + d["cut"] + 4 if d and d["cut"] > 0 else win[1] * 3, TALL_ROWS)
            old, last, end = ansi, None, time.time() + 1.5
            while time.time() < end:  # redrawn: another screen, twice the same
                time.sleep(0.12)
                ansi = _styled(tid)
                if ansi != old and ansi == last:
                    break
                last = ansi
            d = dialog.read(who, ansi)
            if not (d["cut"] if d else dialog.scrolled(ansi)):
                break
    finally:
        lock.release()
    return ansi, d


def _secret(tty):
    """The running command reads something it does not show: a password."""
    try:
        fd = os.open(tty, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        f = termios.tcgetattr(fd)[3]
        return bool(f & termios.ICANON) and not f & termios.ECHO
    except termios.error:
        return False
    finally:
        os.close(fd)


def _shell(tid):
    """What a terminal without agent shows. busy: a command runs in it; full: a program uses the whole screen; secret: it
    asks for a password."""
    f = (tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_pid}\t#{alternate_on}\t#{pane_current_command}\t#{pane_tty}").stdout.rstrip("\n").split("\t") + [""] * 4)[:4]
    full = f[1] == "1"
    r = tmux("capture-pane", "-p", "-J", *([] if full else ["-S", "-300"]), "-t", "=" + tid + ":")
    busy = False
    if host_of(tid) != REMOTE_ID:
        try:
            _, grp, fg = _stat(f[0])
            busy = fg not in (grp, "-1")
        except (OSError, IndexError):
            pass
    return {"text": dialog.text(r.stdout)[-40000:] if r.returncode == 0 else "", "busy": busy, "full": full, "cmd": f[2] if busy else "",
            "secret": host_of(tid) != REMOTE_ID and _secret(f[3])}


def chat_window(tid, screen=False):
    """For the Chat view: the agent's open window ("dlg"), or the shell when no agent runs. screen: add the whole screen
    as text. A screen without message box that could not be read comes as it is ("raw")."""
    if host_of(tid) == REMOTE_ID and not remote_ok():
        return {}
    _roomy(tid)
    who = _live(tid)
    if not who:
        return {"live": "", "dlg": None, "shell": _shell(tid)}
    ansi = _styled(tid)
    ansi, d = _whole(tid, who, ansi, dialog.read(who, ansi))
    out = {"live": who, "dlg": d}
    if who == "agy" and not d and (band := _agy_band(ansi)):
        out["band"] = band
    if d and d["file"]:
        d["plan"] = _plan(tid, d)
    if screen or d and d["text"]:
        out["raw"] = dialog.text(ansi) if screen else d["text"]
    elif not d and not _box_shown(who, ansi):
        out["raw"] = dialog.text(ansi)
        out["lost"] = bool(out["raw"].strip())
    return out


def _plan(tid, d):
    """Whole text of the plan Claude asks to approve, from its file: the window only shows the first lines."""
    home = REMOTE_MOUNT if host_of(tid) == REMOTE_ID else os.path.expanduser("~")
    try:
        folder = os.path.join(home, ".claude", "plans")
        found = [f for f in os.listdir(folder) if f.endswith(d["file"])]
        if len(found) == 1:
            with open(os.path.join(folder, found[0]), encoding="utf-8", errors="replace") as f:
                return f.read(60000)
    except OSError:
        pass
    return ""


_KEYS = re.compile(r"(?:C-End|Enter|Escape|Tab|BTab|Up|Down|Left|Right|Space|BSpace|PPage|NPage|Home|End|C-[a-z]|M-j|[a-z0-9])(?: [a-z])?")
_ANSWER = {}


def press(tid, key):
    """One key from the Chat view."""
    if not isinstance(key, str) or not _KEYS.fullmatch(key):
        return False
    return tmux("send-keys", "-t", "=" + tid + ":", *key.split()).returncode == 0


def _face(d):
    """What a window shows, its cursor and its boxes included."""
    return d and (d["sig"], d["input"], [(o["label"], o["desc"], o["cur"], o["check"]) for o in d["options"]], d["foot"])


def _settle(tid, who, before, wait=2.0):
    """The window once it reacted: a different one, the same with another line or box, or none. Keys sent together may be
    drawn one by one: two reads in a row must agree."""
    old, end = _face(before), time.time() + wait
    d = window(tid, who)
    while time.time() < end:
        time.sleep(0.12)
        last, d = d, window(tid, who)
        if _face(d) != old and _face(d) == _face(last):
            return d
    return d


def _moved(was, now, i):
    """Index of line i in a list that scrolled: the shift for which both screens agree best. None when two lines may be it
    (sessions of the same name)."""
    fit = []
    for j in range(len(now)):
        if now[j][0] == was[i][0]:
            both = [(was[k + i - j], now[k]) for k in range(len(now)) if 0 <= k + i - j < len(was)]
            fit.append((sum((a[0] == b[0]) * 2 + (a == b) for a, b in both), j))
    fit.sort(reverse=True)
    return fit[0][1] if fit and (len(fit) == 1 or fit[0][0] > fit[1][0]) else None


def _point(tid, who, d, i):
    """Bring the cursor of the window onto option i; returns the window, or None if it does not get there."""
    rows = lambda w: [(o["label"], o["desc"]) for o in w["options"]]
    want = rows(d)
    for _ in range(12):
        cur = next((k for k, o in enumerate(d["options"]) if o["cur"]), None)
        if cur == i:
            return d
        if cur is None:
            return None
        k = ("Right" if i > cur else "Left") if d["across"] else ("Down" if i > cur else "Up")
        tmux("send-keys", "-t", "=" + tid + ":", *[k] * abs(i - cur))
        n, end = _settle(tid, who, d, 1.0), time.time() + 1.5
        while n and rows(n) == want and not n["options"][i]["cur"] and time.time() < end:  # a slow screen has not followed yet
            time.sleep(0.12)
            n = window(tid, who)
        if not n or not n["options"]:
            return None
        if rows(n) != want:  # the list scrolled: find the same line again
            j = _moved(want, rows(n), i)
            if j is None and not (len(n["options"]) == len(want) and n["options"][i].get("free") or d["options"][i].get("free")):
                return None
            i, want = (i if j is None else j), rows(n)
        d = n
    return None


def answer(tid, sig="", pick=None, text=None, key=None, page=None, hold=False):
    """Answer the window open in the terminal from the Chat view. pick: option number (hold: only move onto it); text:
    words typed in its field, its "something else" line, or after a "no"; key: one key; page: 1 or -1, next or previous
    lines of a long list. sig: the window the page shows, "raw" for a screen it could not read. Returns {"dlg": window now open},
    with "stale" when it is no longer the one that was shown, "error" when nothing was sent."""
    lock = _ANSWER.setdefault(tid, threading.Lock())
    with lock:
        who = _live(tid)
        d = window(tid, who) if who else None
        if sig.startswith("band:"):  # a sub-agent's request (_agy_band): only its own keys, and only while it is the one shown
            band = _agy_band(_styled(tid)) if who == "agy" and not d else None
            if not band or band["sig"] != sig or key not in (("C-k", "M-j") if band["whole"] else ("M-j",)):
                return {"dlg": d, "stale": True}
            press(tid, key)
            return {"dlg": _settle(tid, who, d, 0.9)}
        if d if sig == "raw" else sig and (not d or d["sig"] != sig):
            return {"dlg": d, "stale": True}
        if key is not None:
            if not press(tid, key):
                return {"dlg": d, "error": "unknown key"}
            n = _settle(tid, who, d, 0.9) if who else None
            return _answered(tid, who, d, n)
        if not d:
            return {"dlg": None, "stale": True}
        if pick is not None:
            if not isinstance(pick, int) or not 0 <= pick < len(d["options"]):
                return {"dlg": d, "error": "unknown option"}
            if d["away"]:
                press(tid, "Down")
                n = _settle(tid, who, d, 0.6)
                d = n if n and n["sig"] == d["sig"] and len(n["options"]) == len(d["options"]) else d
            at = _point(tid, who, d, pick)
            if not at:
                return {"dlg": window(tid, who), "error": "this line could not be selected: use the keys"}
            if hold or at["input"]:
                return {"dlg": at}
            o = next(o for o in at["options"] if o["cur"])
            press(tid, at["toggle"] if o["check"] is not None and not o.get("free") else "Enter")
            n = _settle(tid, who, at)
            return {"dlg": n, "error": "the agent did not react: try again"} if _face(n) == _face(at) else _answered(tid, who, at, n)
        if page is not None:
            n, cur = len(d["options"]), next((i for i, o in enumerate(d["options"]) if o["cur"]), 0)
            if page not in (1, -1) or not n:
                return {"dlg": d, "error": "this window has no list"}
            tmux("send-keys", "-t", "=" + tid + ":", *["Down" if page > 0 else "Up"] * ((n - 1 - cur if page > 0 else cur) + max(1, n - 1)))
            return {"dlg": _settle(tid, who, d)}
        if not isinstance(text, str) or not text.strip():
            return {"dlg": d, "error": "empty answer"}
        text, after = re.sub(r"\s*\n\s*", " ", text.strip()), ""  # one line: these fields send on a line break
        if not d["input"] and not d["filter"]:
            free = next((i for i, o in enumerate(d["options"]) if o.get("free")), None)
            no = next((i for i in range(len(d["options"]) - 1, -1, -1) if dialog._NO.match(d["options"][i]["label"])), None)
            i = free if free is not None else no
            if i is None or free is None and not d["amend"] and not d["across"]:
                return {"dlg": d, "error": "this window does not take text: choose an option"}
            at = _point(tid, who, d, i)
            if not at:
                return {"dlg": window(tid, who), "error": "this line could not be selected: use the keys"}
            if not at["input"]:
                press(tid, "Tab" if free is None and at["amend"] else "Enter")
                n = _settle(tid, who, at)
                if n and n["input"]:
                    at = n
                elif not n and free is None:  # opencode: refused without a reason, which follows as a message
                    after = text
                else:
                    return {"dlg": n, "error": "the text field did not open: nothing was sent"}
            d = at
        if after:
            for _ in range(20):
                if not asking(tid) and say(tid, after):
                    return _answered(tid, who, d, window(tid, who))
                time.sleep(0.25)
            return {"dlg": window(tid, who), "error": "refused, but your message was not sent: send it again"}
        if d["filter"] or who in ("claude", "opencode"):
            press(tid, "C-u")  # replaces the previous search, or what the field already held
        _paste(tid, text)
        time.sleep(0.2)
        if not d["filter"]:
            press(tid, "Enter")
        return _answered(tid, who, d, _settle(tid, who, d))


def _answered(tid, who, before, now):
    """The last window closed: the agent works again, before its hook says so."""
    if before and not now and who in ("claude", "agy"):
        s = read_state(tid)
        if s.get("state") == "wait":
            with _AGY_LOCKED:  # "t" unchanged: refused or cancelled, the turn stops and stopped_at must see it
                _agy_write(tid, s, {**({"agent": "Claude"} if who == "claude" else {}), **s, "state": "busy", "ask": False, "msg": ""})
    return {"dlg": now}


def run(tid, text):
    """Command typed in the Chat view of a terminal without agent. Refused once an agent runs: it would read it as a
    message."""
    if _live(tid) or host_of(tid) == REMOTE_ID and not remote_ok():
        return False
    if not _shell(tid)["busy"]:
        tmux("send-keys", "-t", "=" + tid + ":", "C-e", "C-u")  # what was typed and not run stays out
    _paste(tid, text)
    time.sleep(0.1)
    return tmux("send-keys", "-t", "=" + tid + ":", "Enter").returncode == 0


def launch(tid, kind):
    """Start an agent in the shell of an open terminal, in the folder it is in. Returns why not, else ""."""
    if host_of(tid) == REMOTE_ID and not remote_ok():
        return f"{REMOTE_LABEL} is unreachable (asleep or offline)"
    if _live(tid):
        return "An agent already runs in this terminal"
    sh = _shell(tid)
    if sh["busy"] or sh["full"]:
        return f"{sh['cmd'] or 'A command'} is running in this terminal: stop it first"
    prog = _opencode_cmd(kind) if kind in ("opencode", "opencode-auto") else PROGRAMS[kind]
    return "" if run(tid, prog) else "The terminal did not take the command"


_AGY_RULE = re.compile(r"^─{10,}(?: [^─\n]+ ─{2,})?$")


def agy_screen(text):
    """agy screen. dialog: a window waits for an answer; need: what it asks; bg: background commands and sub-agents; box:
    text of its input (None: no input on screen); idle: not working; queue: queued messages; body: lines above the
    input."""
    lines = [l.rstrip() for l in text.rstrip().split("\n")]
    foot = "\n".join([l for l in lines if l][-4:])
    out = {"dialog": False, "need": "", "bg": False, "box": None, "idle": False, "queue": [], "body": []}
    if dialog.read("agy", lines) or re.search(r"^\s*↑/↓ navigate", foot, re.M | re.I) and "tab complete" not in foot.lower():
        rules = [i for i, l in enumerate(lines) if _AGY_RULE.match(l)]
        ask = [l.strip() for l in lines[rules[-1] + 1 if rules else 0:] if l.strip()]
        want = next((ask[i + 1] for i, l in enumerate(ask[:-1]) if l.startswith("Requesting permission")), "")
        q = next((m[1] for l in ask if (m := re.match(r"Question \d+/\d+: (.+)", l))), "")
        return {**out, "dialog": True, "need": f"Antigravity asks permission: {want}" if want else q}
    rules = [i for i, l in enumerate(lines) if _AGY_RULE.match(l)]
    wide = max((len(lines[i]) for i in rules), default=0)
    rules = [i for i in rules if len(lines[i]) == wide]
    top = next((a for a, b in reversed(list(zip(rules, rules[1:]))) if re.match(r"^[>!]( |$)", lines[a + 1])), None)
    if top is None:
        return out
    end = next(i for i in rules if i > top)
    body, queue = lines[:top], []
    while body and (not body[-1] or body[-1].startswith("▸ ") or re.match(r"^\s+⎿\s+Sending to agent", body[-1])):
        l = body.pop()
        if l.startswith("▸ "):
            queue.insert(0, re.sub(r"\s+\(alt\+m to send immediately\)$", "", l[2:]).strip())
    band = [l[2:].strip() for l in itertools.takewhile(lambda l: not l or l.startswith(" ┃"), reversed(body)) if l]
    need = ""
    if any(l.startswith("ctrl+k approve") for l in band):
        need = "A subagent asks permission: " + next((l[2:] for l in reversed(band) if l.startswith("● ")), "see the terminal")
    busy = "esc to cancel" in foot or "queued messages" in foot
    return {**out, "need": need, **({"band": band[::-1]} if need else {}), "bg": any(re.match(r"^\s+● ", l) for l in lines[end + 1:]), "box":"\n".join([lines[top + 1][2:], *(l[2:] for l in lines[top + 2:end])]).strip(), "idle": not busy,
            "queue": queue if "queued messages" in foot else [], "body": body}


_AGY_LOCKED = threading.Lock()


def _agy_write(tid, old, new):
    """Replace the state if nobody changed it meanwhile (the hook writes the same file)."""
    if read_state(tid) != old:
        return False
    p = os.path.join(STATE, tid + ".json")
    if new is None:
        try:
            os.unlink(p)
        except OSError:
            pass
        return True
    with open(p + ".agy", "w") as f:
        json.dump({"t": time.time(), "agent": "Antigravity", "ask": False, "msg": "", **new}, f, ensure_ascii=False)
    os.replace(p + ".agy", p)
    return True


def agy_sync(tid, pid=""):
    """What no agy event says: waiting for an answer, answered, resumed after a background task, interrupted, stopped on
    an error or quit."""
    pid = agy_pid(tid, pid)
    if not pid and read_state(tid).get("agent") != "Antigravity":
        return
    with _AGY_LOCKED:
        s = read_state(tid)
        st, old = s.get("state"), time.time() - (s.get("t") or 0) > 3
        if not pid:
            if st in ("busy", "wait") and old:
                _agy_write(tid, s, None)
            return
        x = agy_screen(_screen(tid))
        if st != "wait" and (x["need"] or st == "busy" and x["dialog"]):
            msg = x["need"] or "Antigravity is waiting for your answer"
            _agy_write(tid, s, {"state": "wait", "ask": True, "kind": "agy", "msg": msg[:300]})
        elif st == "wait" and s.get("kind") == "agy" and x["box"] is not None and not x["need"]:
            _agy_write(tid, s, {"state": "busy"})
        elif st == "busy" and x["idle"] and not x["bg"] and old:
            _agy_write(tid, s, None)
        elif st not in ("busy", "wait") and old and _agy_tail_spin(x["body"]) is not None:
            _agy_write(tid, s, {"state": "busy"})


def claude_sync(tid, s):
    """No Claude hook says that a prompt was answered (PostToolUse only comes when the tool ends): its input box, which
    a permission prompt or question replaces, is back at the bottom of the screen. Returns the state, "t" unchanged so
    a later interruption is still seen. Not checked for 3 s: the hook may run before the prompt is drawn."""
    if s.get("state") != "wait" or s.get("agent", "Claude") != "Claude" or time.time() - (s.get("t") or 0) <= 3:
        return s
    lines = _screen(tid).split("\n")
    rules = [i for i, l in enumerate(lines) if re.match(r"^─{10,}", l)]
    if len(rules) < 2 or not lines[rules[-2] + 1].startswith("❯"):
        return s
    with _AGY_LOCKED:
        _agy_write(tid, s, {"agent": "Claude", **s, "state": "busy", "ask": False, "msg": ""})
        return read_state(tid)


def agy_loop(every=3):
    """Dashboard page closed: agy requests are still noticed."""
    while True:
        try:
            for x in _list():
                agy_sync(x["id"], x["pid"])
        except Exception:
            pass
        time.sleep(every)


def _agy_tail_spin(body):
    """Index of the active spinner at the bottom of body, or None."""
    i = len(body) - 1
    while i >= 0 and (not body[i] or body[i].startswith("└ Tip:")):
        i -= 1
    j = i
    while j >= 0 and (not body[j] or body[j].startswith("     ")):
        j -= 1
    if j >= 0 and re.match(r"^\s+⎿", body[j]):
        j -= 1
        while j >= 0 and not body[j]:
            j -= 1
        if j >= 0 and re.match(r"^[\u2800-\u28ff] ", body[j]):
            return j
    return i if i >= 0 and re.match(r"^[\u2800-\u28ff] ", body[i]) else None


def _agy_draft(screen, asked=""):
    """agy answer being written: the indented block above the "Generating" spinner. asked: the last user message, whose
    continuation is indented the same way."""
    scr = agy_screen(screen)
    if scr["queue"]:
        return ""  # a message is queued: the block being generated is still the previous turn's answer
    body, block = scr["body"], []
    spin = _agy_tail_spin(body)
    if spin is not None:
        body = body[:spin]
    while body and (not body[-1] or re.match(r"^([\u2800-\u28ff]|└ Tip:)", body[-1])):
        body.pop()
    while body and (not body[-1] or body[-1].startswith((" ", "\t"))) and not re.match(r"^\s+(⎿|▸|┃)", body[-1]):
        block.append(body.pop()[2:])
    if body and re.match(r"^\s+(⎿|▸|┃)", body[-1]):
        blank = False
        while block and (not blank or not block[-1].strip() or block[-1].startswith("   ")):
            if not block.pop().strip():
                blank = True
    elif body and re.match(r"^[▸▾○●]\s+Thought\b", body[-1]):
        while block and not block[-1].strip():
            block.pop()
        while block and block[-1].strip():
            block.pop()
    elif body and re.match(r"^[○●]\s+", body[-1]) and body[-1].count("(") > body[-1].count(")"):
        while block and block[-1].strip():
            block.pop()
    elif body and body[-1].startswith(">"):
        flat = lambda x: re.sub(r"\s+", "", x)
        asked, seen = flat(asked), flat(body[-1][1:])
        if asked and not asked.startswith(seen):
            return ""  # the prompt above the block is an earlier turn's: the block is its answer, still on screen
        while block and asked.startswith(seen + flat(block[-1])):
            seen += flat(block.pop())
    return _unwrap(block)


OC_DB = os.environ.get("DASH_OPENCODE_DB") or os.path.expanduser("~/.local/share/opencode/opencode.db")


def _oc_items(mid, typ, d, parts, closed):
    """Items of an opencode message. closed: nothing will be added; otherwise only its finished parts."""
    t = d.get("text")
    if typ == "user":
        n = sum(1 for f in d.get("files") or [] if isinstance(f, dict))
        tx = (str(t or "").strip() + ("\n[image]" * n if n else "")).strip()
        return [{"id": mid, "role": "user", "text": _cut(tx, 60000)}] if tx else []
    if typ == "idle":
        return [{"id": mid, "role": "system", "text": "Interrupted"}] if d.get("outcome") == "interrupted" else []
    if typ == "compaction":
        return [{"id": mid, "role": "system", "text": "Conversation summarized to free up space"}] if d.get("status") == "completed" else []
    if typ == "synthetic" and isinstance(d.get("metadata"), dict) and d["metadata"].get("source") == "subagent":
        return [{"id": mid, "role": "system", "text": "Sub-agent finished"}]
    if typ == "synthetic" and isinstance(d.get("metadata"), dict) and d["metadata"].get("source") == "goal":
        m = re.search(r"<untrusted_objective>\s*(.*?)\s*</untrusted_objective>", str(t or ""), re.S)
        return [{"id": mid, "role": "user", "text": _cut("/goal " + m.group(1), 60000)}] if m else []
    if typ == "model-switched":
        return [{"id": mid, "role": "system", "text": "Model: " + str((d.get("model") or {}).get("id", ""))}]
    if typ == "shell":
        out = [_tool_item(mid, mid, "bash", {"command": str(d.get("command", ""))})]
        if d.get("status") not in ("running", "pending"):
            out.append({"id": mid + ".r", "role": "result", "tool": mid, "text": _cut(_ANSI.sub("", str((d.get("output") or {}).get("output", ""))), 6000),
                        "error": bool(d.get("exit"))})
        return out
    if typ != "assistant":
        return []
    out = []
    for j, b in enumerate(parts):
        bid, bt, last = f"{mid}.{j}", b.get("type"), j == len(parts) - 1
        done = closed or not last or bool((b.get("time") or {}).get("completed"))
        if bt in ("text", "reasoning") and done and str(b.get("text", "")).strip():
            x = {"id": bid, "role": "assistant" if bt == "text" else "thinking", "text": _cut(str(b["text"]).strip(), 60000 if bt == "text" else 20000)}
            out.append({**x, "fold": True} if bt == "reasoning" else x)
        elif bt == "tool":
            st = b.get("state") if isinstance(b.get("state"), dict) else {}
            s = st.get("status")
            if not (closed or s in ("running", "completed", "error")):
                continue
            out.append(_tool_item(bid, b.get("id"), b.get("name"), st.get("input")))
            if s in ("completed", "error") or closed:
                e = st.get("error")
                tx = _blocks_text(st.get("content")) or (str(e.get("message", "")) if isinstance(e, dict) else str(e or ""))
                out.append({"id": bid + ".r", "role": "result", "tool": str(b.get("id") or bid), "text": _cut(_ANSI.sub("", tx), 6000), "error": s == "error"})
    e = d.get("error")
    if closed and e and "interrupted" not in json.dumps(e).lower():
        out.append({"id": mid + ".x", "role": "out", "text": _cut(str(e.get("message") or e.get("type") or e) if isinstance(e, dict) else str(e), 2000)})
    return out


def _oc_db(host=""):
    return REMOTE_MOUNT + "/.local/share/opencode/opencode.db" if host == REMOTE_ID else OC_DB


def _oc_read(sid, frm, before=None, db_path=None):
    """opencode conversation: its database, read only. The cursor is the seq of the first unfinished message.
    cost: dollars spent on OpenRouter messages of this conversation (other providers are subscription or free)."""
    none = {"session": "", "items": [], "next": None, "cost": 0.0}
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(db_path or OC_DB) + "?mode=ro", uri=True, timeout=3)
    except sqlite3.Error:
        return none
    try:
        top = db.execute("select max(seq) from session_message where session_id=?", (sid,)).fetchone()[0]
        if top is None:
            return none
        try:
            cost = float(db.execute(
                "select coalesce(sum(json_extract(data,'$.cost')),0) from session_message "
                "where session_id=? and type='assistant' and json_extract(data,'$.model.providerID')='openrouter'",
                (sid,)).fetchone()[0] or 0)
        except (sqlite3.Error, ValueError, TypeError):
            cost = 0.0
        first = before is None and (frm is None or frm > top + 1)
        if before is not None:
            rows = db.execute("select id,type,seq,data from session_message where session_id=? and seq<? order by seq desc limit ?", (sid, before, CHAT_OLD)).fetchall()[::-1]
        elif first:
            rows = db.execute("select id,type,seq,data from session_message where session_id=? order by seq desc limit ?", (sid, CHAT_MAX)).fetchall()[::-1]
        else:
            rows = db.execute("select id,type,seq,data from session_message where session_id=? and seq>=? order by seq", (sid, frm)).fetchall()
        parts = {}
        if rows:
            q = ",".join("?" * len(rows))
            for mid, d in db.execute(f"select message_id,data from session_part where session_id=? and message_id in ({q}) order by message_id,ordinal",
                                     (sid, *[x[0] for x in rows])):
                parts.setdefault(mid, []).append(json.loads(d))
        items, nxt = [], None
        stop = max((x[2] for x in rows if x[1] in ("idle", "user", "assistant")), default=-1)
        for mid, typ, seq, data in rows:
            d = json.loads(data)
            tm = d.get("time") or {}
            closed = typ not in ("assistant", "shell", "compaction") or bool(tm.get("completed")) or d.get("status") == "completed" or seq < stop or before is not None
            if not closed and nxt is None:
                nxt = seq
            items += [{**x, "p": seq} for x in _oc_items(mid, typ, d, parts.get(mid) or [b for b in d.get("content") or [] if isinstance(b, dict)], closed)]
        prev = rows[0][2] if rows and len(rows) >= (CHAT_OLD if before is not None else CHAT_MAX) else None
        if first and len(items) > CHAT_MAX:
            prev = items[-CHAT_MAX]["p"]
            items = [x for x in items if x["p"] >= prev]
        if before is not None:
            return {"session": sid, "items": items, "prev": prev, "cost": cost}
        return {"session": sid, "items": items, "prev": prev if first else None, "next": nxt if nxt is not None else top + 1, "reset": first and frm is not None, "cost": cost}
    except (sqlite3.Error, ValueError):
        return none
    finally:
        db.close()


def agent_live(root):
    return _agent(root)[0]


def _agent(root):
    """(name, pid) of the agent holding this terminal: the first found under its shell. A pi or opencode started by
    Claude does not count."""
    level = [str(root)]
    for _ in range(12):
        nxt = []
        for pid in level:
            try:
                with open(f"/proc/{pid}/comm") as f:
                    c = f.read().strip()
                if c in ("claude", "pi", "opencode", "agy") and _stat(pid)[0] not in ("T", "t", "Z"):
                    return c, pid
                with open(f"/proc/{pid}/task/{pid}/children") as f:
                    nxt += f.read().split()
            except (OSError, IndexError):
                pass
        level = nxt[:200]
        if not level:
            break
    return "", ""


def chat_agent(tid, pid="", kind=""):
    """Which agent's conversation this terminal shows. The one holding it; else the one of its kind; else the latest
    note."""
    notes = {}
    for ext, who in ((".claude.json", "claude"), (".pi.json", "pi"), (".opencode.json", "opencode"), (".agy.json", "agy")):
        p = os.path.join(STATE, tid + ext)
        try:
            with open(p) as f:
                d = json.load(f)
            t = os.path.getmtime(p)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or who == "pi" and not d.get("session"):
            continue
        if who == "claude" and re.fullmatch(r"ses_[0-9a-zA-Z]{6,40}", str(d.get("session") or "")):
            who = "opencode"
        notes[who] = max(t, notes.get(who, 0))
    host = host_of(tid)
    if host == REMOTE_ID:
        live, p = "", ""
        if remote_ok():
            live = str(proc_info(tid).get("agent") or "")
        if live == "agy":
            return live if agy_session(tid, host=REMOTE_ID) or agy_screen(_screen(tid))["box"] is not None else ""
        if live:
            return live if live in notes else ""
    else:
        if not pid:
            pid, _, kind = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_pid}\t#{@kind}").stdout.strip().partition("\t")
        live, p = _agent(pid) if str(pid).isdigit() else ("", "")
        if live == "agy":
            return live if agy_session(tid, p) or agy_screen(_screen(tid))["box"] is not None else ""
        if live:
            return live if live in notes else ""
    if not notes:
        return ""
    own = AGENTS.get(kind, "").lower().replace("antigravity", "agy")
    return own if own in notes else max(notes, key=notes.get)


MEDIA = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif", "avif": "image/avif", "bmp": "image/bmp",
         "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
         "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg", "m4a": "audio/mp4",
         "flac": "audio/flac", "aac": "audio/aac"}


TEXT = ("txt log csv tsv json jsonc json5 ndjson ipynb yaml yml toml ini cfg conf properties env xml xsl plist html htm xhtml svg "
        "md markdown mdx mdown mkd py pyi js mjs cjs jsx ts tsx rs go java kt kts c h cc cpp cxx hpp cs rb php swift lua pl r dart "
        "ex exs scala clj hs ml vue svelte sh bash zsh fish ps1 bat cmd sql css scss sass less graphql gql proto tf hcl tex rst adoc "
        "diff patch").split()
HTML = {"html": "text/html", "htm": "text/html", "xhtml": "application/xhtml+xml"}
DOCS = {"pdf": "application/pdf", **{e: "text/plain" for e in TEXT}, **HTML, "csv": "text/csv", "tsv": "text/tab-separated-values",
        "json": "application/json",
        "docx": "application/octet-stream", "xlsx": "application/octet-stream", "pptx": "application/octet-stream",
        "odt": "application/octet-stream", "ods": "application/octet-stream", "odp": "application/octet-stream",
        "zip": "application/zip", "gz": "application/gzip", "tar": "application/x-tar"}

_FKINDS = (("image", ("png", "jpg", "jpeg", "webp", "gif", "avif", "bmp")), ("video", ("mp4", "m4v", "webm", "mov")),
           ("audio", ("mp3", "wav", "ogg", "oga", "opus", "m4a", "flac", "aac")), ("pdf", ("pdf",)),
           ("html", ("html", "htm", "xhtml")),
           ("markdown", ("md", "markdown", "mdx", "mdown", "mkd")),
           ("word", ("docx", "odt")), ("sheet", ("xlsx", "ods")), ("slides", ("pptx", "odp")),
           ("archive", ("zip", "tar", "tgz", "tbz2", "txz")))


def file_kind(path):
    """Short kind of a file for the page: image, video, audio, pdf, markdown, word, sheet, slides, archive, text or file."""
    raw = str(path or "")
    if re.search(r"\.(?:tar\.(?:gz|bz2|xz)|tgz|tbz2|txz)$", raw, re.I):
        return "archive"
    ext = raw.rsplit(".", 1)[-1].lower() if "." in raw.rsplit("/", 1)[-1] else ""
    for k, exts in _FKINDS:
        if ext in exts:
            return k
    return "text" if DOCS.get(ext, "").startswith("text/") or DOCS.get(ext) == "application/json" else "file"


_CHAT_SKIP = frozenset({"node_modules", "__pycache__", "dist", "build", "target", "vendor", ".git", ".venv", "venv"})


def _chat_broad(d):
    n = os.path.normpath(d)
    broad = {"/", "/tmp", os.path.normpath(LOCAL_HOME), os.path.normpath(os.path.join(LOCAL_HOME, "repos"))}
    if REMOTE_MOUNT:
        broad.add(os.path.normpath(REMOTE_MOUNT))
        broad.add(os.path.normpath(os.path.join(REMOTE_MOUNT, "repos")))
    return n in broad


def _chat_file(tid, p, dirs, table):
    host = host_of(tid)
    raw = str(p or "").strip()
    if host == REMOTE_ID and raw.startswith("~/"):
        raw = LOCAL_HOME + raw[1:]
    else:
        raw = os.path.expanduser(raw)
    ct = table.get(raw.rsplit(".", 1)[-1].lower()) if "." in raw else None
    if not ct or "\0" in raw or len(raw) > 1024:
        return None
    bases = []
    if os.path.isabs(raw):
        if host == REMOTE_ID:
            mp = _remote_local(raw)
            cands = [mp] if mp else []
        else:
            cands = [raw]
    else:
        r = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_current_path}\t#{pane_start_path}").stdout.strip().split("\t")
        extra = []
        for x in dirs[:12]:
            d = str(x or "").strip()
            if host == REMOTE_ID:
                if d.startswith("~/"):
                    d = LOCAL_HOME + d[1:]
                d = _remote_local(d) if d else ""
            else:
                d = os.path.expanduser(d)
            if os.path.isabs(d) and "\0" not in d and len(d) <= 1024:
                if os.path.isfile(d):
                    d = os.path.dirname(d)
                if d:
                    extra.append(d)
        r += extra
        bases = list(dict.fromkeys(r))
        for d in dict.fromkeys(extra):
            par = os.path.dirname(d.rstrip("/"))
            if par and par not in bases and par != "/":
                bases.append(par)
        cands = [os.path.join(d, raw) for d in bases if d]
    for c in cands:
        if host == REMOTE_ID and c.startswith(REMOTE_MOUNT) and not remote_ok():
            continue
        c = os.path.realpath(c)
        if os.path.isfile(c) and table.get(c.rsplit(".", 1)[-1].lower()) == ct:
            return c, ct
    if not os.path.isabs(raw) and not raw.startswith("..") and bases:
        # Bounded shallow search under cited folders for bare/relative filenames in subdirectories. Each base gets
        # its own budget so a large first folder (a repo root) cannot starve the other cited folders.
        from collections import deque
        total = 0
        for base in bases:
            if not base or _chat_broad(base) or total >= 600:
                continue
            if host == REMOTE_ID and base.startswith(REMOTE_MOUNT) and not remote_ok():
                continue
            if not os.path.isdir(base):
                continue
            seen = {base}
            q = deque([(base, 0)])
            visited = 0
            while q and visited < 120 and total < 600:
                cur, depth = q.popleft()
                if depth >= 3:
                    continue
                try:
                    entries = sorted(os.scandir(cur), key=lambda e: e.name)
                except OSError:
                    continue
                for ent in entries:
                    if ent.name.startswith(".") or ent.name in _CHAT_SKIP:
                        continue
                    try:
                        if not ent.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    sub = ent.path
                    if sub in seen:
                        continue
                    seen.add(sub)
                    visited += 1
                    total += 1
                    cand = os.path.realpath(os.path.join(sub, raw))
                    if os.path.isfile(cand) and table.get(cand.rsplit(".", 1)[-1].lower()) == ct:
                        return cand, ct
                    if depth + 1 < 3 and visited < 120 and total < 600:
                        q.append((sub, depth + 1))
    return None


def media_path(tid, p, dirs=()):
    """Image, sound or video cited in this terminal's conversation: (real path, type) or None. A relative path starts
    from the agent's folder, else the terminal's, else folders cited in the same message. Never SVG or HTML."""
    return _chat_file(tid, p, dirs, MEDIA)


_MEDIA_SHA = {}
_MEDIA_FULL_HASH_MAX = 16 * 1024 * 1024
_MEDIA_SAMPLE_CHUNK = 512 * 1024


def media_sha(path):
    """Content digest of a media file (image, video or audio), cached by real path, size and modification time:
    two identical copies cited in a message or across turns are shown once. Files over 16 MiB hash size plus
    head, middle and tail samples so large videos stay instant."""
    rp = os.path.realpath(path)
    st = os.stat(rp)
    key = (rp, st.st_size, st.st_mtime_ns)
    h = _MEDIA_SHA.get(key)
    if not h:
        d = hashlib.sha1()
        if st.st_size <= _MEDIA_FULL_HASH_MAX:
            with open(rp, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    d.update(chunk)
        else:
            d.update(f"s:{st.st_size}:".encode())
            with open(rp, "rb") as f:
                d.update(f.read(_MEDIA_SAMPLE_CHUNK))
                f.seek(max(0, (st.st_size - _MEDIA_SAMPLE_CHUNK) // 2))
                d.update(f.read(_MEDIA_SAMPLE_CHUNK))
                f.seek(max(0, st.st_size - _MEDIA_SAMPLE_CHUNK))
                d.update(f.read(_MEDIA_SAMPLE_CHUNK))
        h = d.hexdigest()
        if len(_MEDIA_SHA) > 512:
            _MEDIA_SHA.clear()
        _MEDIA_SHA[key] = h
    return h


def doc_path(tid, p, dirs=()):
    """Document (PDF, Markdown, text, code, office file, HTML page) cited in this terminal's conversation:
    (real path, type) or None, resolved like media_path. HTML keeps its page type and is sandboxed by the server."""
    return _chat_file(tid, p, dirs, DOCS)


def chat_dir(tid, p, dirs=()):
    """Files of a folder cited in this terminal's conversation, as the Chat view can preview them (media and
    documents): {"path": cited, "files": [{name, kind, size}], "total": N} or None when the folder is missing, too
    broad, or resolved nowhere. Direct children only, sorted, hidden and build folders skipped."""
    host = host_of(tid)
    raw = str(p or "").strip()
    if host == REMOTE_ID and raw.startswith("~/"):
        raw = LOCAL_HOME + raw[1:]
    else:
        raw = os.path.expanduser(raw)
    if not raw or "\0" in raw or len(raw) > 1024:
        return None
    if os.path.isabs(raw):
        mp = _remote_local(raw) if host == REMOTE_ID else raw
        cands = [mp] if mp else []
    else:
        r = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_current_path}\t#{pane_start_path}").stdout.strip().split("\t")
        extra = []
        for x in dirs[:12]:
            d = str(x or "").strip()
            if host == REMOTE_ID:
                if d.startswith("~/"):
                    d = LOCAL_HOME + d[1:]
                d = _remote_local(d) if d else ""
            else:
                d = os.path.expanduser(d)
            if os.path.isabs(d) and "\0" not in d and len(d) <= 1024:
                if os.path.isfile(d):
                    d = os.path.dirname(d)
                if d:
                    extra.append(d)
        bases = list(dict.fromkeys([*r, *extra]))
        cands = [os.path.join(d, raw) for d in bases if d]
    for c in cands:
        if host == REMOTE_ID and c.startswith(REMOTE_MOUNT) and not remote_ok():
            continue
        c = os.path.realpath(c)
        if not os.path.isdir(c) or _chat_broad(c):
            continue
        try:
            ents = sorted(os.scandir(c), key=lambda e: e.name.casefold())
        except OSError:
            continue
        out, total = [], 0
        for ent in ents:
            name = ent.name
            if name.startswith(".") or name in _CHAT_SKIP:
                continue
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in MEDIA and ext not in DOCS:
                continue
            try:
                if not ent.is_file():
                    continue
                size = ent.stat().st_size
            except OSError:
                continue
            total += 1
            if len(out) < 80:
                out.append({"n": name, "k": file_kind(name), "s": size})
        return {"path": str(p or ""), "files": out, "total": total}
    return None


def chat_read(tid, frm=None, before=None):
    """Conversation of this terminal from byte frm (None: end of file). Only complete lines are read; next is where to
    resume. before: what precedes that byte."""
    who, conv, host = chat_agent(tid), _items, host_of(tid)
    if who == "opencode":
        opencode_home(tid)
        if host == REMOTE_ID and not remote_ok():
            return {"session": "", "items": [], "next": None, "agent": who}
        return {**_oc_read(opencode_session(tid), frm, before, _oc_db(host)), "agent": who}
    out = _chat_file_read(tid, who, frm, before, host)
    if before is None and out.get("session"):
        out["draft"] = draft_read(tid, who, out["session"])
    return out


def _chat_file_read(tid, who, frm, before, host=""):
    conv = _items
    if who == "pi":
        p, conv = pi_session(tid), _pi_items
        sid = os.path.basename(p)
    elif who == "agy":
        sid, conv = agy_session(tid, host=host), _agy_items
        if host == REMOTE_ID and not remote_ok():
            return {"session": sid, "items": [], "next": None, "agent": who}
        p = agy_file(sid, host) if sid else ""
        if not os.path.isfile(p):
            return {"session": sid, "items": [], "next": 0 if sid else None, "agent": who}
    else:
        p, sid = chat_file(tid, host)
        if host == REMOTE_ID:
            conv = _remote_items
    if not p:
        return {"session": "", "items": [], "next": None}
    size = os.path.getsize(p)
    if before is not None:
        items, prev = _back(p, min(before, size), conv, CHAT_OLD)
        return {"session": sid, "items": items, "prev": prev}
    first = frm is None or frm > size or frm < 0 or size - frm > CHAT_TAIL
    start = max(0, size - CHAT_TAIL) if first else frm
    with open(p, "rb") as f:
        f.seek(start)
        data = f.read(size - start)
    end = start + data.rfind(b"\n") + 1
    res = {"session": sid, "next": end, "reset": first and frm is not None, "agent": who}
    if first:
        items, prev = _back(p, end, conv, CHAT_MAX)
        return {**res, "items": items, "prev": prev}
    return {**res, "items": _lines(data[:end - start], start, conv)}


def _tail_items(p, conv, span=256 << 10):
    """Last items written in the conversation file."""
    try:
        size = os.path.getsize(p)
        start = max(0, size - span)
        with open(p, "rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:
        return []
    if start:
        data = data[data.find(b"\n") + 1:]
    items = [x for x in _lines(data[:data.rfind(b"\n") + 1], 0, conv) if x.get("role") != "turn"]
    if start and span < 4 << 20 and not any(x.get("role") in ("assistant", "user") for x in items):
        return _tail_items(p, conv, span * 4)
    return items


def _tool_open(items):
    """A tool of the current turn has not returned yet."""
    wait = set()
    for x in items:
        if x.get("role") == "user":
            wait.clear()
        elif x.get("role") == "tool":
            wait.add(x.get("tool"))
        elif x.get("role") == "result":
            wait.discard(x.get("tool"))
    return bool(wait)


def _same_start(text, said):
    a = re.sub(r"[\W_]+", "", re.sub(r"\]\([^)\s]*\)", "", said))[:60]
    return bool(a) and re.sub(r"[\W_]+", "", text).startswith(a)


def _written(text, items):
    """The text read on screen starts with the last message of this turn already in the file."""
    last = next((x for x in reversed(items) if x.get("role") in ("assistant", "user")), None)
    return _same_start(text, last["text"] if last and last["role"] == "assistant" else "")


_SPIN = re.compile(r"^\s*[✻✽✶✳✢·*∗] ")


def _screen_draft(screen):
    """Text of Claude's answer being written, read on screen above the status bar; the transcript only holds finished
    blocks."""
    lines = screen.split("\n")
    borders = [i for i, l in enumerate(lines) if re.match(r"^─{10,}", l)]
    if not borders:
        return ""
    top = borders[-2] if len(borders) > 1 else borders[-1]
    i = top - 1
    while i >= 0 and (not lines[i].strip() or _SPIN.match(lines[i]) or re.match(r"^\s*⎿\s+Tip:", lines[i])):
        i -= 1
    block = []
    while i >= 0:
        l = lines[i]
        if l.startswith("● "):
            block.append(l[2:])
            break
        if l.strip() and not l.startswith("  "):
            return ""
        if "⎿" in l:
            return ""
        block.append(l[2:] if l.startswith("  ") else l)
        i -= 1
    else:
        return ""
    if re.search(r"·\s+summary\s*(\n|$)", "\n".join(reversed(block))):
        return ""
    if re.match(r'^Background command "', block[-1]):
        return ""
    if re.match(r"^[A-Za-z_:.-]+\(", block[-1]):
        return ""
    if len([x for x in block if x.strip()]) == 1 and re.match(r"^(Running|Reading|Searching|Fetching|Listing|Writing|Editing|Waiting|Searched|Read|Listed|Wrote|Ran|Fetched|Update|Explor|Advising)", block[-1]):
        return ""
    return _unwrap(block)


def _unwrap(block):
    """Text of a screen block (lines bottom up)."""
    text = ""
    for l in reversed(block):
        if text and l.strip() and not text.endswith("\n") and not re.match(r"^\s*([-*•#|>]|\d+[.)]|```)|.*[│┼]", l):
            text += " " + l.strip()
        else:
            text += ("\n" if text else "") + l.rstrip()
    return text.strip()


def draft_read(tid, who, session):
    """Answer being written (draft) while the agent works and its last block is not in the file yet."""
    if read_state(tid).get("state") != "busy":
        return ""
    if who == "pi":
        try:
            with open(os.path.join(STATE, tid + ".draft.json")) as f:
                d = json.load(f)
            text = str(d.get("text") or "").strip() if time.time() - float(d.get("t") or 0) < 120 else ""
        except (OSError, ValueError, AttributeError):
            return ""
        conv = _pi_items
        p = pi_session(tid)
    elif who == "agy":
        host = host_of(tid)
        if host == REMOTE_ID and not remote_ok():
            return ""
        conv, p = _agy_items, agy_file(session, host)
        asked = next((x["text"] for x in reversed(_tail_items(p, conv)) if x["role"] == "user"), "")
        text = _agy_draft(_screen(tid, 200), asked)
    else:
        r = tmux("capture-pane", "-p", "-S", "-200", "-t", "=" + tid + ":")
        text = _screen_draft(r.stdout) if r.returncode == 0 else ""
        conv = _items
        p, _ = chat_file(tid)
    if not text or not p:
        return ""
    items = _tail_items(p, conv)
    if items and items[-1].get("role") == "assistant":
        return ""
    if who == "agy":
        # The new user message is already in the file but agy has not redrawn the prompt yet: the block above the
        # spinner is still the previous turn's answer. It must not be shown again as the new draft.
        said = next((x.get("text", "") for x in reversed(items) if x.get("role") == "assistant"), "")
        if _same_start(text, said):
            return ""
        # The screen block can also start mid-answer (its first paragraph already written, a later assistant block
        # being generated): suppress the draft when its start already appears in a written assistant text.
        norm = lambda s: re.sub(r"[\W_]+", "", re.sub(r"\]\([^)\s]*\)", "", s))
        probe = norm(text)[:60]
        if len(probe) >= 20 and probe in norm("\n".join(x.get("text", "") for x in items if x.get("role") == "assistant")):
            return ""
    if who != "pi" and (_tool_open(items) or _written(text, items)):
        return ""
    return _cut(text, 60000)


def _lines(data, base, conv):
    """Items of the complete lines of data, read at byte base of the file; p is the byte of their line."""
    items = []
    for line in data.split(b"\n"):
        if line.strip() and not line.startswith(b'{"type":"api-request'):
            try:
                items += [{**x, "p": base} for x in conv(json.loads(line), str(base))]
            except ValueError:
                pass
        base += len(line) + 1
    return items


def _back(p, end, conv, want):
    """Last items written before byte end, and where to continue upwards."""
    items, pos, tail = [], end, b""
    with open(p, "rb") as f:
        while pos > 0 and len(items) < want and end - pos < CHAT_BACK:
            n = min(2 << 20, pos)
            pos -= n
            f.seek(pos)
            data = f.read(n) + tail
            cut = data.find(b"\n") + 1 if pos else 0
            if pos and (not cut or cut == len(data)):
                tail = data
                continue
            tail = data[:cut]
            items = _lines(data[cut:], pos + cut, conv) + items
    prev = pos + len(tail)
    if tail and prev >= end:
        prev = pos
    if len(items) > want:
        prev = items[-want]["p"]
        items = [x for x in items if x["p"] >= prev]
    return items, prev or None


CMDS_TTL = 600
_CMDS, _CMDS_LOCK = {}, threading.Lock()
RESUMES = os.environ.get("DASH_SKILL_SUMMARIES", "")
BUILTIN = {
    "model": ("Switch model (also becomes the default for future sessions)", "tui"),
    "effort": ("Change the thinking effort (also becomes the default for future sessions)", "tui"),
    "mcp": ("MCP servers: status, connection, authentication", "tui"),
    "plugin": ("Plugins: install, enable, disable", "tui"),
    "clear": ("New conversation (context starts from zero)", ""),
    "compact": ("Summarize the conversation to free up space", ""),
    "context": ("Space used in the context", ""),
    "config": ("Claude Code settings", "tui"),
    "agents": ("Sub-agents: list, create, edit", "tui"),
    "hooks": ("Hooks in place", "tui"),
    "permissions": ("Tool permission rules", "tui"),
    "resume": ("Resume an earlier conversation", "tui"),
    "memory": ("Open the memory files (CLAUDE.md)", "tui"),
    "status": ("Version, model, account, connections", "tui"),
    "help": ("Claude Code help", "tui"),
    "login": ("Sign in or switch account", "tui"),
    "theme": ("Terminal colors", "tui"),
    "skills": ("Available skills", "tui"),
    "usage": ("Plan usage and limits", "tui"),
    "cost": ("Cost of the session", "tui"),
    "doctor": ("Installation diagnostics", "tui"),
    "init": ("Write the project's CLAUDE.md", ""),
    "output-style": ("Response style", "tui"),
    "fast": ("Fast mode (on, off)", ""),
    "goal": ("Set a goal that Claude pursues to the end", ""),
    "route": ("Model routing: auto, off, or force haiku, sonnet, opus, max", ""),
    "rename": ("Rename the conversation", ""),
    "recap": ("Summary of the session", ""),
    "insights": ("Review of your sessions", ""),
    "export": ("Export the conversation", "tui"),
    "rewind": ("Go back to an earlier point in the conversation", "tui"),
    "add-dir": ("Add a working folder", ""),
    "ide": ("Editor connection (VS Code…)", "tui"),
    "voice": ("Voice dictation", "tui"),
    "color": ("Color of the input bar", "tui"),
    "focus": ("Focus mode", ""),
    "reload-plugins": ("Reload the plugins", ""),
    "reload-skills": ("Reload the skills", ""),
    "advisor": ("Advisor: a stronger model reviews the work", ""),
    "autocompact": ("Automatic context summary", ""),
    "auto-mode-setup": ("Set up auto mode", "tui"),
    "code-review": ("Review the changed code", ""),
    "security-review": ("Security review of the changes", ""),
    "ultrareview": ("In-depth multi-agent review in the cloud (billed)", ""),
    "simplify": ("Simplify the changed code", ""),
    "loop": ("Re-run a prompt at a regular interval", ""),
    "schedule": ("Schedule an agent in the cloud", ""),
    "debug": ("Debugging help", ""),
    "verify": ("Check that a change works", ""),
    "update-config": ("Edit settings.json (hooks, permissions, variables)", ""),
    "fewer-permission-prompts": ("Fewer permission prompts", ""),
    "usage-credits": ("Usage credits", "tui"),
    "extra-usage": ("Extra usage", "tui"),
    "run": ("Run the project's app to see a change", ""),
    "claude-api": ("Claude API reference", ""),
    "batch": ("Large change split into parallel batches", ""),
    "list-agents": ("Reachable agents", ""),
}
EXTRA = ("plugin", "resume", "login", "permissions", "hooks", "memory", "status", "help", "theme", "voice", "skills",
         "export", "rewind", "add-dir", "ide", "cost")
HIDDEN = {"__remote-workflow", "workflow-launch-exec", "heapdump", "design-consent", "design-revoke"}
MODELS = ("opus", "sonnet", "haiku", "claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")


def session_dir(tid):
    r = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{session_path}")
    d = r.stdout.strip()
    return d if not r.returncode and os.path.isdir(d) else ""


def _probe(d, conf="", host=""):
    """The "init" message of Claude Code in folder d (None if it does not answer)."""
    if host == REMOTE_ID:
        if not REMOTE_HOST or not remote_ok():
            return None
        try:
            rdir = _to_remote_view(d)
        except ValueError:
            return None
        cmd = "cd " + shlex.quote(rdir) + " && env -u CLAUDE_ROUTE "
        if conf:
            cmd += "CLAUDE_CONFIG_DIR=" + shlex.quote(_unmap_remote_local(conf)) + " "
        cmd += "claude -p --no-session-persistence --output-format stream-json --verbose /cost"
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", REMOTE_HOST, cmd],
                               capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
    else:
        exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
        env = {k: v for k, v in os.environ.items() if k not in SERVICE_ENV and not k.startswith("DASH_") and k != "CLAUDE_ROUTE"}
        env["PATH"] = os.path.dirname(exe) + os.pathsep + env.get("PATH", "")
        if conf:
            env["CLAUDE_CONFIG_DIR"] = conf
        try:
            r = subprocess.run([exe, "-p", "--no-session-persistence", "--output-format", "stream-json", "--verbose", "/cost"],
                               cwd=d, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
    for line in r.stdout.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("type") == "system" and o.get("subtype") == "init":
            return o
    return None


def _model_name(m):
    x = re.match(r"^claude-([a-z]+)-(\d+)(?:-(\d+))?$", m)
    return (x.group(1).capitalize() + " " + x.group(2) + ("." + x.group(3) if x.group(3) else "")) if x else m


def _cmd_list(o):
    try:
        with open(RESUMES) as f:
            en = json.load(f).get("en") or {}
    except (OSError, ValueError, AttributeError):
        en = {}
    plugins = {p.get("name") for p in o.get("plugins") or [] if isinstance(p, dict)}
    skills = set(o.get("skills") or [])
    names = [n for n in dict.fromkeys([*(o.get("slash_commands") or []), *(o.get("terminal_slash_commands") or []), *EXTRA])
             if isinstance(n, str) and n and n not in HIDDEN]
    out = []
    for n in names:
        d, ui = BUILTIN.get(n, ("", ""))
        label = n
        if n.startswith("mcp__"):
            _, srv, pr = (n.split("__", 2) + ["", ""])[:3]
            srv = srv[len("claude_ai_"):] + " (claude.ai)" if srv.startswith("claude_ai_") else srv
            k, label = "MCP " + srv, srv.split(" ")[0] + ":" + pr
        elif ":" in n:
            p = n.split(":")[0]
            k = "Skill claude.ai" if p == "anthropic-skills" else "Plugin " + p if p in plugins else "Skill"
        elif n in BUILTIN or n in EXTRA:
            k = "Command"
        else:
            k = "Skill" if n in skills else "Command"
        d = d or str(en.get(n.split(":")[-1] if k.startswith("Skill claude") else n, "") or "")
        out.append({"n": n, "l": label, "d": re.sub(r"`", "", d), "k": k, "ui": ui})
    rank, first = {"Command": 0, "Skill": 1}, list(BUILTIN)
    out.sort(key=lambda c: (rank.get(c["k"], 2 if c["k"].startswith(("Plugin", "Skill")) else 3),
                            first.index(c["n"]) if c["n"] in first else len(first), c["n"]))
    return out


def _cmds_refresh(key, d, conf="", host=""):
    o = _probe(d, conf, host)
    with _CMDS_LOCK:
        e = _CMDS.setdefault(key, {})
        e["busy"] = False
        if o:
            e.update(t=time.time(), init=o)
        else:
            e["t"] = e.get("t") or time.time() - CMDS_TTL + 60


# The other agents give no list: their own commands that make sense from a page (opencode 2.7, Antigravity 1.6, Pi 1.10).
# Anything else typed after "/" is sent as it is.
OTHER_CMDS = {
    "opencode": {
        "models": "Switch model", "variants": "Switch model variant", "agents": "Switch agent", "sessions": "Switch session", "new": "New session",
        "compact": "Compact session", "undo": "Undo previous message", "fork": "Fork session", "timeline": "Jump to message",
        "review": "Review changes [commit|branch|pr], defaults to uncommitted", "init": "Guided AGENTS.md setup",
        "goal": "Keep working until an objective is met [pause|resume|clear]", "btw": "Ask in a side thread, without adding to the conversation",
        "mcps": "MCP servers", "connect": "Connect an integration", "skills": "Skills", "plugins": "Plugins", "status": "View status",
        "stats": "Usage statistics", "usage": "View usage", "settings": "Open settings", "rename": "Rename session", "reload": "Reload configuration",
        "help": "Help"},
    "agy": {
        "model": "Set a model, or run a single prompt on another model", "effort": "Set the reasoning effort", "resume": "Browse and resume past conversations",
        "clear": "Clear conversation and start a new one", "compact": "Summarize the conversation to free up space", "rewind": "Rewind to a previous message",
        "fork": "Create a branch of the current conversation", "plan": "Plan carefully before executing a task",
        "goal": "Run until the specified goal is completely finished", "btw": "Ask a side question without interrupting the current task",
        "tasks": "View background tasks", "agents": "Inspect subagents and list custom agents", "diff": "View uncommitted changes and per-turn diffs",
        "context": "Visualize current context usage", "usage": "View model quota usage", "credits": "Show remaining credits",
        "permissions": "Manage tool permissions", "mcp": "Manage MCP servers", "skills": "List available skills", "config": "Open settings panel",
        "rename": "Rename the current conversation", "help": "Show available commands"},
    "pi": {
        "model": "Select model", "thinking": "Set thinking level", "resume": "Resume another session", "new": "Start a new session",
        "compact": "Compact the session context", "tree": "Navigate session tree (switch branches)", "fork": "Fork from a previous message",
        "clone": "Duplicate the current session", "session": "Show session info and stats", "name": "Set session display name",
        "scoped-models": "Enable or disable models for cycling", "mcp": "Manage MCP servers", "login": "Configure provider authentication",
        "settings": "Open settings menu", "trust": "Save project trust decision for future sessions",
        "reload": "Reload extensions, skills, prompts and context files", "changelog": "Show changelog entries"},
}


def commands(tid):
    """The "/" menu: commands, models, efforts, MCP servers for this terminal's folder. Last list at once, refreshed in
    the background."""
    host = host_of(tid)
    if host == REMOTE_ID and not remote_ok():
        return {"cmds": [], "models": [], "efforts": [], "mcp": [], "model": "", "loading": False}
    d = session_dir(tid)
    if not d:
        return None
    who = chat_agent(tid) or _live(tid)
    if who in OTHER_CMDS:
        return {"cmds": [{"n": n, "l": n, "d": t, "k": "Command", "ui": ""} for n, t in OTHER_CMDS[who].items()],
                "models": [], "efforts": [], "mcp": [], "model": "", "loading": False}
    p = chat_file(tid)[0] or ""
    if host == REMOTE_ID:
        other = re.compile("^" + re.escape(REMOTE_MOUNT) + r"/\.local/share/claude-[A-Za-z0-9_.-]+/projects/")
        conf = p.split("/projects/")[0] if other.match(p) else ""
    else:
        conf = p.split("/projects/")[0] if OTHER_PROJECTS.match(p) else ""
    key = (host, d, conf)
    with _CMDS_LOCK:
        e = _CMDS.setdefault(key, {})
        stale = not e.get("busy") and time.time() - e.get("t", 0) > CMDS_TTL
        first = stale and "init" not in e
        if stale:
            e["busy"] = True
    if first:
        _cmds_refresh(key, d, conf, host)
    elif stale:
        threading.Thread(target=_cmds_refresh, args=(key, d, conf, host), daemon=True).start()
    with _CMDS_LOCK:
        o = _CMDS[key].get("init")
        loading = _CMDS[key].get("busy", False)
    if not o:
        return {"cmds": [{"n": n, "l": n, "d": BUILTIN[n][0], "k": "Command", "ui": BUILTIN[n][1]} for n in sorted(BUILTIN)],
                "models": [], "efforts": [], "mcp": [], "model": "", "loading": loading}
    try:
        settings = REMOTE_MOUNT + "/.claude/settings.json" if host == REMOTE_ID else os.path.expanduser("~/.claude/settings.json")
        with open(settings) as f:
            extra = list((json.load(f).get("modelSettings") or {}).keys())
    except (OSError, ValueError, AttributeError):
        extra = []
    cur = str(o.get("model") or "")
    models = [m for m in dict.fromkeys([*MODELS, cur, *extra]) if m]
    return {"cmds": _cmd_list(o), "model": cur, "loading": loading,
            "models": [{"id": m, "name": _model_name(m)} for m in models],
            "efforts": ["low", "medium", "high", "xhigh", "max"],
            "mcp": [{"name": str(m.get("name", "")), "status": str(m.get("status", ""))} for m in o.get("mcp_servers") or [] if isinstance(m, dict)]}


def _stat(pid):
    """(state, process group, foreground group) from /proc/<pid>/stat."""
    with open(f"/proc/{pid}/stat") as f:
        x = f.read().rsplit(")", 1)[1].split()
    return x[0], x[2], x[5]


def agent_running(tid, names=("claude", "pi", "opencode", "agy")):
    """An agent holds this terminal's keyboard: a process under its shell, in the foreground and not suspended (after
    Ctrl+Z the shell would run pasted text)."""
    if host_of(tid) == REMOTE_ID:
        if not remote_ok():
            return False
        info = proc_info(tid)
        return bool(info.get("fg") and info.get("agent") in names)
    r = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_pid}")
    root = r.stdout.strip()
    if r.returncode or not root.isdigit():
        return False
    try:
        fg = _stat(root)[2]
    except OSError:
        return False
    todo = [root]
    for _ in range(200):
        if not todo:
            return False
        pid = todo.pop()
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip() in names:
                    st, grp, _ = _stat(pid)
                    if grp == fg and st not in ("T", "t", "Z"):
                        return True
            with open(f"/proc/{pid}/task/{pid}/children") as f:
                todo += f.read().split()
        except OSError:
            pass
    return False


claude_running = agent_running


def pi_session(tid):
    """Conversation file of this pi terminal, noted by the status extension."""
    try:
        with open(os.path.join(STATE, tid + ".pi.json")) as f:
            p = os.path.realpath(str(json.load(f).get("session") or ""))
    except (OSError, ValueError, AttributeError):
        return ""
    return p if p.endswith(".jsonl") and os.path.isfile(p) else ""


def opencode_session(tid):
    """opencode conversation of this terminal: the displayed tab as noted by the UI plugin, else by the status extension."""
    for ext in (".opencode.json", ".claude.json"):
        try:
            with open(os.path.join(STATE, tid + ext)) as f:
                s = str(json.load(f).get("session") or "")
        except (OSError, ValueError, AttributeError):
            continue
        if re.fullmatch(r"ses_[0-9a-zA-Z]{6,40}", s):
            return s
        if ext == ".opencode.json":
            return ""
    return ""


_OC_HOME = re.compile(r"^\s*┃\s+Ask anything…", re.M)


def opencode_home(tid):
    """opencode shows its home screen: no conversation and no event says so; the note is cleared."""
    p = os.path.join(STATE, tid + ".opencode.json")
    try:
        if time.time() - os.path.getmtime(p) < 5:
            return
        with open(p) as f:
            n = json.load(f)
        if not n.get("session") or n.get("src") == "tui":
            return
    except (OSError, ValueError, AttributeError):
        return
    r = tmux("capture-pane", "-p", "-t", "=" + tid + ":")
    if r.returncode == 0 and _OC_HOME.search(r.stdout):
        with open(p + ".tmp", "w") as f:
            json.dump({"session": "", "t": time.time()}, f)
        os.replace(p + ".tmp", p)


def _paste(tid, text):
    buf = "chat-" + tid
    subprocess.run(["tmux", "-L", SOCK, "-f", CONF, "load-buffer", "-b", buf, "-"], input=text.encode(), capture_output=True, timeout=10)
    tmux("paste-buffer", "-p", "-d", "-b", buf, "-t", "=" + tid + ":")


_CMD = re.compile(r"(/[\w:.-]+)\s+(?=\S)")
GOAL_MAX = 4000


def too_long(tid, text):
    """Reason not to send this message (it stays in the page input), else ""."""
    if len(text) > SAY_MAX:
        return f"This message is too long: {len(text):,} characters, {SAY_MAX:,} at most. Put it in a file and give its path"
    m = re.match(r"/goal\s+(?=\S)", text)
    n = len(text) - m.end() if m else 0
    if n > GOAL_MAX and agent_running(tid, ("claude",)):
        return f"Claude limits /goal to {GOAL_MAX:,} characters (yours: {n:,}). Shorten it, or send the details first as a normal message"
    return ""


SAY_MAX = 200000


def say(tid, text, images=()):
    """Message typed in the Chat view: bracketed paste then Enter. Refused if no agent runs, since the shell would
    execute it."""
    if not agent_running(tid) or asking(tid):
        return False
    host = host_of(tid) if images else ""
    for p in images:
        if host == REMOTE_ID:
            try:
                p = _to_remote_view(p)
            except ValueError:
                return False
        _paste(tid, p + " ")
        time.sleep(0.5)
    if images and not text and agy_pid(tid):
        text = "Here is a file."
    if text:
        m = _CMD.match(text) if agent_running(tid, ("claude", "agy")) and (len(text) > 500 or "\n" in text) else None
        if m:
            tmux("send-keys", "-l", "-t", "=" + tid + ":", m[1] + " ")
            time.sleep(0.15)
        _paste(tid, text[m.end():] if m else text)
    time.sleep(0.15)
    if asking(tid):
        return False
    tmux("send-keys", "-t", "=" + tid + ":", "Enter")
    _SAID[tid] = text
    _SENT[tid] = [*_SENT.get(tid, []), text][-10:]
    return True


_SAID = {}
_SENT = {}


def _input_box(tid):
    """Text of Claude's input on screen, without spaces."""
    r = tmux("capture-pane", "-p", "-t", "=" + tid + ":")
    m = re.findall(r"^─{10,}.*\n❯((?:.*\n)*?)─{10,}", r.stdout, re.M) if r.returncode == 0 else []
    return re.sub(r"\s+", "", m[-1]) if m else ""


def _same_box(box, want):
    """Claude's input holds this message, as is or collapsed to "[Pasted text ...]"."""
    parts = re.split(r"\[Pastedtext#\d+(?:\+\d+lines)?\]", box)
    return bool(box and want) and re.fullmatch(".+".join(map(re.escape, parts)), want, re.S) is not None


def _returned(tid):
    """Claude stopped before its first answer puts the message back in its input: clear it, reset the state and return
    the text to the page."""
    text = _SAID.get(tid) or ""
    want = re.sub(r"\s+", "", text)
    for _ in range(8):
        time.sleep(0.25)
        box = _input_box(tid)
        if _same_box(box, want):
            break
    else:
        return ""
    for _ in range(2):
        tmux("send-keys", "-t", "=" + tid + ":", "Escape")
        time.sleep(0.3)
    try:
        os.unlink(os.path.join(STATE, tid + ".json"))
    except OSError:
        pass
    return text


def _agy_returned(tid):
    """A stopped agy puts queued messages back in its input: return those from the Chat and clear it with Ctrl+U (never
    Ctrl+C, which quits)."""
    for _ in range(12):
        time.sleep(0.25)
        x = agy_screen(_screen(tid))
        if x["idle"]:
            break
    else:
        return ""
    s = read_state(tid)
    if s.get("state") == "busy":
        _agy_write(tid, s, None)
    box, sent = re.sub(r"\s+", "", x["box"]), _SENT.get(tid, [])
    for n in range(1, len(sent) + 1):
        if _same_box(box, re.sub(r"\s+", "", "".join(sent[-n:]))):
            break
    else:
        return ""
    for _ in range(20):
        tmux("send-keys", "-t", "=" + tid + ":", *["C-u"] * 10)
        time.sleep(0.2)
        left = re.sub(r"\s+", "", agy_screen(_screen(tid))["box"] or "")
        if not left or not box.startswith(left):
            break
    return "\n\n".join(sent[-n:])


def _clear_busy(tid):
    """An interrupted turn is over: remove the busy state even if the harness sends no completion event."""
    s = read_state(tid)
    if s.get("state") == "busy":
        _agy_write(tid, s, None)


def interrupt(tid):
    """Interrupt button: Escape, only if an agent runs."""
    if not agent_running(tid):
        return False
    who, busy = chat_agent(tid), read_state(tid).get("state") == "busy"
    tmux("send-keys", "-t", "=" + tid + ":", "Escape")
    if busy:
        _clear_busy(tid)
    if who == "opencode":
        time.sleep(0.9)
        tmux("send-keys", "-t", "=" + tid + ":", "Escape")
    elif who == "claude" and busy:
        return {"returned": _returned(tid)}
    elif who == "agy" and busy:
        return {"returned": _agy_returned(tid)}
    return True


_QUEUE = {}
_PI_QUEUE = re.compile(r"^ ?(?:Steering|Follow-up): (.*)$", re.M)
_BOT = re.compile(r"<(?:task-notification|agent-message|cross-session-message)\b")


def _claude_queue(p):
    """Claude's queue from its "queue-operation" lines, read incrementally."""
    size = os.path.getsize(p)
    pos, q = _QUEUE.get(p) or (max(0, size - (4 << 20)), [])
    if pos > size:
        pos, q = 0, []
    with open(p, "rb") as f:
        f.seek(pos)
        data = f.read(size - pos)
    end = data.rfind(b"\n") + 1
    for line in data[:end].split(b"\n"):
        if b'"queue-operation"' not in line[:60]:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        op, t = o.get("operation"), str(o.get("content") or "")
        if op == "enqueue":
            q = q + [t]
        elif op == "popAll":
            q = []
        elif op == "remove" and (t in q or "" in q):
            i = q.index(t if t in q else "")
            q = q[:i] + q[i + 1:]
        elif op == "dequeue" and q:
            i = next((i for i, x in enumerate(q) if not _BOT.match(x)), 0)
            q = q[:i] + q[i + 1:]
    _QUEUE[p] = (pos + end, q)
    return [x for x in q if not _BOT.match(x)]


def queued(tid, who):
    """Queued user messages of this terminal, whatever the agent."""
    try:
        if who == "claude":
            p, _ = chat_file(tid)
            return _claude_queue(p) if p else []
        if who == "opencode":
            sid = opencode_session(tid)
            host = host_of(tid)
            if not sid or (host == REMOTE_ID and not remote_ok()):
                return []
            db = sqlite3.connect("file:" + urllib.parse.quote(_oc_db(host)) + "?mode=ro", uri=True, timeout=1)
            try:
                return [str(json.loads(x[0]).get("text") or "") for x in db.execute(
                    "select payload from session_inbox where session_id=? and type='user' and delivery='steer' order by enqueued_seq", (sid,))]
            finally:
                db.close()
        if who == "agy":
            return agy_screen(_screen(tid))["queue"]
        if who == "pi":
            r = tmux("capture-pane", "-p", "-t", "=" + tid + ":")
            tail = r.stdout.rstrip().split("\n")[-60:] if r.returncode == 0 else []
            if not any("to edit all queued messages" in x for x in tail):
                return []
            return [m.strip() for m in _PI_QUEUE.findall("\n".join(tail))]
    except (OSError, ValueError, sqlite3.Error, AttributeError):
        pass
    return []


_QUEUE_SEEN = {}


def _queue_view(tid, who):
    """Queued messages shown in the page, once still queued on a later reading: a message just sent to an idle agent
    goes through the queue for a moment and must not flash "Send now"."""
    q = [x[:200] for x in queued(tid, who)[:20]]
    if not q:
        _QUEUE_SEEN.pop(tid, None)
        return []
    now = time.time()
    prev, since, shown = _QUEUE_SEEN.get(tid, (None, now, False))
    if shown and q[:len(prev)] == prev:
        _QUEUE_SEEN[tid] = (q, now, True)
        return q
    if prev == q:
        if now - since >= 0.8:
            _QUEUE_SEEN[tid] = (q, since, True)
            return q
        return []
    _QUEUE_SEEN[tid] = (q, now, False)
    return []


def send_now(tid):
    """Send now: queued messages leave at once, with each agent's own key sequence."""
    if not agent_running(tid) or asking(tid):
        return False
    who = chat_agent(tid)
    if not queued(tid, who):
        return False
    key = lambda *k: tmux("send-keys", "-t", "=" + tid + ":", *k)
    if who == "claude":
        key("C-x", "C-s")
    elif who == "agy":
        key("M-m")
    elif who == "opencode":
        key("Escape")
        time.sleep(0.9)
        if queued(tid, who):
            key("Escape")
    else:
        key("Escape")
        for _ in range(20):
            time.sleep(0.15)
            if not queued(tid, who):
                break
        else:
            return False
        time.sleep(0.2)
        if not agent_running(tid):
            return False
        key("Enter")
    return True


_TITLE = re.compile(rb'"type": ?"(ai-title|custom-title)"')
_YOURS = re.compile(r"^(?:à toi|your (?:call|turn|move)|over to you)\b\s*:?\s*", re.I)


def _plain(t):
    """Markdown to the plain text of a notification: no code block, table, link target or emphasis mark."""
    t = re.sub(r"```.*?(?:```|\Z)", "", str(t), flags=re.S)
    t = "\n".join(l for l in t.split("\n") if not re.match(r"\s*(\||[-*_=]{3,}\s*$)", l))
    t = re.sub(r"!?\[([^\]]*)\]\([^)\s]*\)", r"\1", t)
    t = re.sub(r"(\*\*|__|`)", "", t)
    return re.sub(r"^\s*(?:#{1,6}|>|[-*•])\s+", "", t, flags=re.M)


def _short(t, n):
    """At most n characters: whole sentences when they fill a third of it, else cut at a word."""
    t = " ".join(str(t).split())
    if len(t) <= n:
        return t
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", t[:n + 1])]
    if ends and ends[-1] >= n // 3:
        return t[:ends[-1]]
    return t[:n].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def note_text(answer):
    """(result, what is asked of the user) from an agent's answer: its first paragraph, then the first line of its
    "À toi" / "Your call" part, else the question it ends with."""
    lines = [l.strip() for l in _plain(answer).split("\n") if l.strip()]
    if not lines:
        return "", ""
    for i, l in enumerate(lines):
        if _YOURS.match(l):
            rest = _YOURS.sub("", l) or (lines[i + 1] if i + 1 < len(lines) else "")
            return _short(lines[0], 170) if i else "", _short(re.sub(r"^\d+[.)]\s*", "", rest), 140)
    last = re.split(r"(?<=[.!?])\s+", lines[-1])[-1]
    return _short(lines[0], 170), _short(last, 140) if len(lines) > 1 and last.endswith("?") else ""


def _claude_title(p, span=1 << 20):
    """Title Claude Code gave the conversation (the one typed with /rename first), from the end of its file."""
    try:
        with open(p, "rb") as f:
            f.seek(max(0, os.path.getsize(p) - span))
            lines = f.read().split(b"\n")
    except OSError:
        return ""
    found = {}
    for l in reversed(lines):
        if len(l) < 4096 and _TITLE.search(l):
            try:
                o = json.loads(l)
            except ValueError:
                continue
            found.setdefault(o.get("type"), str(o.get("customTitle") or o.get("aiTitle") or ""))
    return found.get("custom-title") or found.get("ai-title") or ""


def _oc_title(sid, db_path):
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(db_path) + "?mode=ro", uri=True, timeout=3)
        try:
            r = db.execute("select title from session where id=?", (sid,)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return ""
    t = str(r[0] or "") if r else ""
    return "" if t.startswith("New session - ") else t


def note(tid, wait=2.0):
    """What a notification says about this terminal: subject (title of the conversation, else the last request), result
    and ask. The hook can run just before the answer is written to the conversation file: waits for it a little."""
    who, host, end = chat_agent(tid), host_of(tid), time.time() + wait
    while True:
        try:
            items = [x for x in chat_read(tid).get("items") or [] if x.get("role") in ("user", "agent", "assistant", "tool", "result")]
        except Exception:
            items = []
        last = items[-1] if items else {}
        answer = str(last.get("text") or "") if last.get("role") == "assistant" else ""
        if answer.strip() or not items or time.time() >= end:
            break
        time.sleep(0.3)
    title = ""
    if who == "claude":
        p, _ = chat_file(tid, host)
        title = _claude_title(p) if p else ""
    elif who == "opencode":
        title = _oc_title(opencode_session(tid), _oc_db(host))
    if not title:
        title = next((_plain(x["text"]) for x in reversed(items) if x.get("role") == "user" and str(x.get("text") or "").strip()), "")
    result, ask = note_text(answer)
    return {"subject": _short(title, 70), "result": result, "ask": ask}


def mark_seen(tid):
    """The terminal was looked at: "done" stops showing as a dot on all devices."""
    if not TID.match(tid):
        return
    os.makedirs(STATE, exist_ok=True)
    p = os.path.join(STATE, tid + ".seen")
    with open(p, "a"):
        pass
    os.utime(p)


class Pages:
    """Open dashboard pages and when each was last used. Only one notifies: the device used last. STATE/pages.json tells
    a hook how many pages can notify."""
    IDLE = 600

    def __init__(self):
        self.lock = threading.Lock()
        self.d = {}
        self.used = {}   # phone that gets pushes: when it was last used, kept once its page is closed
        self.written = None

    def _ok(self, pid):
        return isinstance(pid, str) and re.fullmatch(r"[a-z0-9]{6,16}", pid)

    def connect(self, pid, notif, ip=""):
        if not self._ok(pid):
            return
        with self.lock:
            p = self.d.setdefault(pid, {"conn": 0, "act": 0, "notif": False, "ip": "", "since": time.time()})
            p["conn"] += 1
            p["notif"] = bool(notif)
            p["ip"] = ip or p["ip"]
        self.write()

    def disconnect(self, pid):
        if not self._ok(pid):
            return
        with self.lock:
            p = self.d.get(pid)
            if p:
                p["conn"] -= 1
                if p["conn"] <= 0:
                    del self.d[pid]
        self.write()

    def here(self, pid, notif, act, push=""):
        if not self._ok(pid):
            return False
        with self.lock:
            p = self.d.get(pid)
            if not p:
                return False
            changed, p["notif"] = p["notif"] != bool(notif), bool(notif)
            p["push"] = push if isinstance(push, str) else ""
            if act and p["push"]:
                self.used[p["push"]] = time.time()
            if act:
                changed = changed or self._lead_ip() != p["ip"]
                p["act"] = time.time()
        if changed:
            self.write()
        return True

    def forget(self, push):
        """A phone is no longer subscribed: it counts as any other device."""
        with self.lock:
            self.used.pop(push, None)
            for p in self.d.values():
                if p.get("push") == push:
                    p["push"] = ""

    def lead(self, pid):
        """Should this page notify? Unknown page: yes, twice is better than never."""
        with self.lock:
            if pid not in self.d:
                return True
            best = max(self.d, key=lambda k: self.d[k]["act"])
            act, phone = max(((t, k) for k, t in self.used.items()), default=(0, ""))
            if act > self.d[best]["act"] and time.time() - act <= self.IDLE:
                return self.d[pid].get("push") == phone   # a phone used last, its page closed since: it gets a push
            return time.time() - self.d[best]["act"] > self.IDLE or best == pid

    def phones(self, ids):
        """Subscribed phones to push to: the one used last; none while another device in use notifies by itself; all
        when nothing was used for a while."""
        with self.lock:
            seen = [(p["act"], p.get("push") or "", p["notif"]) for p in self.d.values()]
            seen += [(t, k, True) for k, t in self.used.items() if k in ids]
            act, phone, notif = max(seen, default=(0, "", False))
            if time.time() - act > self.IDLE:
                return list(ids)
            return [phone] if phone in ids else [] if notif else list(ids)

    def _lead_ip(self):
        """Device used last among the open pages."""
        return max(self.d.values(), key=lambda x: (x["act"], x["since"]))["ip"] if self.d else ""

    def write(self):
        """pages.json: open pages, how many notify, and the device used last (lead)."""
        with self.lock:
            n = (len(self.d), sum(1 for x in self.d.values() if x["notif"]), self._lead_ip())
        p = os.path.join(STATE, "pages.json")
        try:
            if n != self.written or not os.path.exists(p):
                os.makedirs(STATE, exist_ok=True)
                with open(p + ".tmp", "w") as f:
                    json.dump({"pages": n[0], "notif": n[1], "lead": n[2]}, f)
                os.replace(p + ".tmp", p)
                self.written = n
            else:
                os.utime(p)
        except OSError:
            pass


PAGES = Pages()


class Watch:
    """Reread terminals every 1.5 s while a page listens, and wake pages on change."""

    def __init__(self):
        self.cv = threading.Condition()
        self.read = threading.Lock()
        self.snap, self.ver, self.listeners, self.running = "[]", 0, 0, False
        self.at = 0   # when snap was last checked

    def _publish(self, fallback=False):
        with self.read:
            try:
                s = json.dumps(sessions(), ensure_ascii=False)
            except Exception:
                if not fallback:
                    raise
                return
            with self.cv:
                self.at = time.time()
                if s != self.snap:
                    self.snap, self.ver = s, self.ver + 1
                    self.cv.notify_all()

    def _loop(self):
        while True:
            with self.cv:
                if not self.listeners:
                    self.running = False
                    return
            PAGES.write()
            self._publish(fallback=True)
            time.sleep(1.5)

    def poke(self):
        """After a create, close, reorder or rename: reread at once."""
        self._publish()

    def listen(self):
        with self.cv:
            self.listeners += 1
            if not self.running:
                self.running = True
                threading.Thread(target=self._loop, daemon=True).start()

    def leave(self):
        with self.cv:
            self.listeners -= 1

    def wait(self, ver, timeout=25):
        """(version, snapshot) as soon as it differs from ver, or after timeout to keep the connection alive."""
        with self.cv:
            self.cv.wait_for(lambda: self.ver != ver, timeout)
            return self.ver, self.snap


WATCH = Watch()


def clip_env():
    """Environment for wl-copy: the service needs the Wayland socket."""
    e = dict(os.environ)
    e.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    e.setdefault("WAYLAND_DISPLAY", "wayland-0")
    e.setdefault("DISPLAY", ":0")
    return e


class Clip:
    """Clipboard shared between dashboard pages and the host: a copy in a terminal is written to the host clipboard and
    offered to the other pages."""
    MAX = 200000

    def __init__(self):
        self.lock = threading.Lock()
        self.clients = {}
        self.last = ""
        self.cmd = shutil.which("wl-copy")

    def listen(self, page):
        q = queue.Queue(maxsize=16)
        with self.lock:
            self.clients[q] = page
        return q

    def leave(self, q):
        with self.lock:
            self.clients.pop(q, None)

    def set(self, text, origin=""):
        if not isinstance(text, str) or not text:
            return False
        text = text[:self.MAX]
        with self.lock:
            if text == self.last:
                return False
            self.last = text
            for q, page in self.clients.items():
                if page == origin:
                    continue
                try:
                    q.put_nowait(text)
                except queue.Full:
                    pass
        threading.Thread(target=self._copy, args=(text,), daemon=True).start()
        return True

    def _copy(self, text):
        if not self.cmd:
            return
        try:
            subprocess.run([self.cmd], input=text.encode(), env=clip_env(), capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


CLIP = Clip()


# ---------- WebSocket ----------

def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


class WS:
    """WebSocket frames on the HTTP handler's connection (text = JSON command, binary = terminal bytes)."""

    def __init__(self, rfile, wfile, sock=None):
        self.r, self.w, self.sock, self.lock, self.closed, self.heard = rfile, wfile, sock, threading.Lock(), False, time.time()

    def send(self, data, op=2):
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536 else bytes([127]) + struct.pack(">Q", n))
        with self.lock:
            if self.closed:
                return
            try:
                self.w.write(head + data)
                self.w.flush()
            except OSError:
                self.closed = True

    def _read(self, n):
        b = self.r.read(n)
        if len(b) < n:
            raise EOFError
        return b

    def recv(self):
        """(opcode, data) of a complete message; (8, b"") on close."""
        op, buf = None, b""
        while True:
            b1, b2 = self._read(2)
            self.heard = time.time()
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n > 8 << 20 or len(buf) + n > 8 << 20:
                raise EOFError
            mask = self._read(4) if b2 & 0x80 else b"\0\0\0\0"
            data = self._read(n) if n else b""
            if n and mask != b"\0\0\0\0":
                data = (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
            o = b1 & 0x0F
            if o == 8:
                return 8, b""
            if o == 9:
                self.send(data, 10)
                continue
            if o == 10:
                continue
            if o:
                op = o
            buf += data
            if b1 & 0x80:
                return op, buf

    def close(self):
        self.send(b"", 8)
        with self.lock:
            self.closed = True

    def cut(self):
        """Cut the connection: unblocks a read or write pending in another thread."""
        self.closed = True
        try:
            self.sock and self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def setsize(fd, cols, rows):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(2, min(rows, 500)), max(2, min(cols, 1000)), 0, 0))


class Sizes:
    """Size of each terminal: that of the page that types (the owner). A program has one pty, hence one size; other pages
    show an exact scaled copy. tmux uses window-size manual, so opening a page or a phone keyboard does not resize.
    Ownership is taken on real input or an explicit claim, never on connect, because xterm.js replies to tmux use the
    same channel as typing."""

    def __init__(self):
        self.lock = threading.Lock()
        self.owner = {}  # tid -> page
        self.conns = {}  # tid -> {id(ws): [page, ws, cols, rows]}
        self.tlocks = {}
        self.manual = False

    def _tlock(self, tid):
        with self.lock:
            return self.tlocks.setdefault(tid, threading.Lock())

    def _manual(self):
        if not self.manual:
            try:
                self.manual = tmux("set-option", "-g", "window-size", "manual").returncode == 0
            except (OSError, subprocess.SubprocessError):
                pass

    def _win(self, tid):
        try:
            c, w = tmux("display-message", "-p", "-t", "=" + tid + ":", "#{window_width} #{window_height}").stdout.split()
            return [int(c), int(w)]
        except (ValueError, OSError, subprocess.SubprocessError):
            return None

    def _push(self, tid):
        """Window size and owner, sent to each page of this terminal."""
        win = self._win(tid)
        if not win:
            return
        with self.lock:
            conns, own = list(self.conns.get(tid, {}).values()), self.owner.get(tid)
        for page, ws, _, _ in conns:
            ws.send(json.dumps({"win": win, "own": bool(page) and page == own}).encode(), 1)

    def _resize(self, tid, cols, rows, most=500):
        try:
            tmux("resize-window", "-t", "=" + tid + ":", "-x", str(max(2, min(cols, 1000))), "-y", str(max(2, min(rows, most))))
        except (OSError, subprocess.SubprocessError):
            pass

    def attach(self, tid, ws, page, cols, rows, claim):
        self._manual()
        with self._tlock(tid):
            self._attach(tid, ws, page, cols, rows, claim)

    def _attach(self, tid, ws, page, cols, rows, claim):
        with self.lock:
            self.conns.setdefault(tid, {})[id(ws)] = [page, ws, cols, rows]
            if claim and page:
                self.owner[tid] = page
            mine = bool(page) and self.owner.get(tid) == page or not page
        if mine:
            self._resize(tid, cols, rows)
        self._push(tid)

    def detach(self, tid, ws):
        with self.lock:
            self.conns.get(tid, {}).pop(id(ws), None)
            if not self.conns.get(tid):
                self.conns.pop(tid, None)
                self.tlocks.pop(tid, None)

    def size(self, tid, ws, cols, rows, claim=False):
        """A page reports its display size; the window follows the owner."""
        with self._tlock(tid):
            self._size(tid, ws, cols, rows, claim)

    def _size(self, tid, ws, cols, rows, claim):
        with self.lock:
            c = self.conns.get(tid, {}).get(id(ws))
            if not c:
                return
            c[2], c[3] = cols, rows
            if claim and c[0]:
                changed = self.owner.get(tid) != c[0]
                self.owner[tid] = c[0]
            else:
                changed = False
            mine = bool(c[0]) and self.owner.get(tid) == c[0] or not c[0]
        if mine:
            win = self._win(tid)
            if win != [cols, rows]:
                self._resize(tid, cols, rows)
                changed = True
        if changed:
            self._push(tid)


SIZES = Sizes()

WHEEL_UP = re.compile(rb"\x1b\[<64;|\x1b\[M`")


def typed(data):
    """Typed or pasted text (not a navigation key, Escape, Ctrl+C, mouse or focus event)."""
    if data.startswith(b"\x1b[200~"):
        return True
    if data == b"q":
        return False
    return not data.startswith(b"\x1b") and any(c >= 0x20 and c != 0x7f or c == 0x0d for c in data)


def bridge(ws, tid, cols, rows, env, page="", claim=False):
    """A tmux client attached to the session in a pty, relayed over the WebSocket until the page closes or the session
    ends."""
    m, s = os.openpty()
    try:
        setsize(s, cols, rows)
        p = subprocess.Popen(["setsid", "-c", "tmux", "-L", SOCK, "-f", CONF, "attach-session", "-t", "=" + tid],
                             stdin=s, stdout=s, stderr=s, env={**env, "TERM": "xterm-256color"}, close_fds=True)
    except OSError:
        os.close(m)
        return
    finally:
        os.close(s)

    def out():
        try:
            while True:
                b = os.read(m, 65536)
                if not b:
                    break
                ws.send(b)
        except OSError:
            pass
        ws.close()
        ws.cut()

    def alive():
        """Ping every 25 s; cut after 80 s of silence."""
        while not ws.closed:
            time.sleep(25)
            if time.time() - ws.heard > 80:
                return ws.cut()
            ws.send(b"", 9)

    t = threading.Thread(target=out, daemon=True)
    t.start()
    threading.Thread(target=alive, daemon=True).start()
    scrolled = False
    try:
        SIZES.attach(tid, ws, page, cols, rows, claim)
        while not ws.closed:
            op, data = ws.recv()
            if op == 8:
                break
            if op == 2:
                if WHEEL_UP.search(data):
                    scrolled = True
                elif scrolled and typed(data):
                    scrolled = False
                    try:
                        if tmux("display-message", "-p", "-t", "=" + tid + ":", "#{pane_in_mode}").stdout.strip() == "1":
                            tmux("send-keys", "-t", "=" + tid + ":", "-X", "cancel")
                    except (OSError, subprocess.SubprocessError):
                        pass
                os.write(m, data)
            elif op == 1:
                try:
                    c = json.loads(data)
                    cc, rr = int(c["cols"]), int(c["rows"])
                    setsize(m, cc, rr)
                    SIZES.size(tid, ws, cc, rr, bool(c.get("claim")))
                except (ValueError, KeyError, TypeError):
                    pass
    except (EOFError, OSError):
        pass
    finally:
        SIZES.detach(tid, ws)
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
        ws.cut()
        t.join(5)
        if not t.is_alive():
            os.close(m)


def attach_cmd(tid):
    """Command to type on the host to attach the same session."""
    return shlex.join(["tmux", "-L", SOCK, "attach", "-t", tid])


_GH_URL = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def repo_of(d):
    """GitHub owner/name of the repository holding d, else HOME_REPOS."""
    try:
        url = subprocess.run(["git", "-C", d, "remote", "get-url", "origin"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    m = _GH_URL.search(url)
    if not m:
        return HOME_REPOS
    full = m.group(1) + "/" + m.group(2)
    try:
        cache = os.environ.get("DASH_GH_CACHE") or config.path("DASH_GH_CACHE", "gh-cache.json")
        with open(cache) as f:
            tree = json.load(f).get("tree") or {}
        for o in tree.get("owners", []):
            for r in o.get("repos", []):
                if r.get("full", "").lower() == full.lower():
                    return r["full"]
    except (OSError, ValueError, AttributeError):
        pass
    return full


LIVE_SESSIONS = os.path.expanduser("~/.claude/sessions")  # <pid>.json per live Claude session


def live_sessions():
    """Conversation ids held open by a live Claude process."""
    out = set()
    try:
        names = os.listdir(LIVE_SESSIONS)
    except OSError:
        return out
    for n in names:
        if not re.fullmatch(r"\d+\.json", n) or not os.path.isdir("/proc/" + n[:-5]):
            continue
        try:
            with open(os.path.join(LIVE_SESSIONS, n)) as f:
                out.add(str(json.load(f).get("sessionId") or ""))
        except (OSError, ValueError, AttributeError):
            pass
    return out


def resumable(d):
    """Latest conversation of folder d that nobody has open (id or None). Never --continue, which can share a file with a
    live session."""
    pd = os.path.join(PROJECTS, re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(d)))
    try:
        files = sorted((os.path.join(pd, n) for n in os.listdir(pd) if n.endswith(".jsonl")), key=os.path.getmtime, reverse=True)
    except OSError:
        return None
    live = live_sessions()
    for f in files:
        sid = os.path.basename(f)[:-6]
        if re.fullmatch(r"[0-9a-f-]{36}", sid) and sid not in live:
            return sid
    return None


def agent_chain():
    """Ordered agents for a task launched from outside the page (alert repairs): DASH_AGENT_CHAIN, comma separated
    entries `agy[:<model>[:<thinking>]]`, `opencode[:<provider/model[#thinking]>]` or a bare
    `<provider/model[#thinking]>` (OpenCode). Unset: Antigravity alone, as before. Returns (kind, model, thinking)."""
    out = []
    for e in os.environ.get("DASH_AGENT_CHAIN", "").split(","):
        e = e.strip()
        if e == "agy" or e.startswith("agy:"):
            model, _, effort = e[4:].partition(":")  # agy:<model>[:<thinking>]
            out.append(("agy", model, effort))
        elif e == "opencode" or e.startswith("opencode:"):
            out.append(("opencode", e[len("opencode:"):] or "", ""))
        elif "/" in e:  # bare provider/model[#thinking]: an OpenCode entry
            out.append(("opencode", e, ""))
    return out


def agy_quota_exhausted():
    """True when Antigravity reports a limit at 100% whose reset is still ahead (agy_usage, cached)."""
    res = agy_usage.usage(fresh=True)
    if not res or res.get("error"):
        return False
    for lim in res.get("limits") or []:
        if (lim.get("percent") or 0) >= 100 and not agy_usage._reset_passed({"limits": [lim]}):
            return True
    five = res.get("five_hour") or {}
    return (five.get("percent") or 0) >= 100 and not agy_usage._reset_passed({"limits": [{"resets_at": five.get("resets_at") or ""}]})


def opencode_replies(model):
    """Availability probe for a chain entry: one tiny `opencode run` (subscription models cost nothing, a paid model
    a fraction of a cent). An unreachable or rate-limited model answers nothing readable."""
    cmd = [shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode"), "run", "--standalone", "--format", "json"]
    if model:
        cmd += ["-m", model]
    cmd += ["Reply with exactly: ok"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode:
        return False
    for l in r.stdout.splitlines():
        try:
            part = json.loads(l).get("part") or {}
        except ValueError:
            continue
        if part.get("type") == "text" and (part.get("text") or "").strip():
            return True
    return False


def opencode_task(d, prompt, name="", model="", auto=False):
    """Interactive OpenCode terminal in d (`mini --standalone`, same as Talk's open_terminal): it stays open and keeps
    the agent in the foreground so the user can reply in the Chat view. `opencode run` would exit to a shell.
    `auto` is accepted for symmetry with agy_task and ignored: resume-after-limit nudges only Antigravity and Claude
    terminals."""
    d = os.path.realpath(os.path.expanduser(d))
    if not os.path.isdir(d):
        raise RuntimeError("no such folder: " + d)
    cmd = [shutil.which("opencode") or os.path.expanduser("~/.local/bin/opencode"), "mini", "--standalone"]
    if model:
        cmd += ["-m", model]
    if prompt:
        cmd += ["--prompt", prompt]
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = create(repo_of(d), d, "opencode", env, cmd)
    if name:
        rename(tid, name)
    return tid


def agy_task(d, prompt, name="", model="", effort="", auto=False):
    """Antigravity terminal in d with instructions already given; returns the id. When DASH_AGENT_CHAIN names fallbacks
    and Antigravity's quota is exhausted (or an earlier opencode entry does not answer), the first answering entry of
    the chain opens instead: the alert repair must not wait for the Antigravity reset."""
    d = os.path.realpath(os.path.expanduser(d))
    if not os.path.isdir(d):
        raise RuntimeError("no such folder: " + d)
    for kind, entry_model, entry_thinking in agent_chain():
        if kind == "agy":
            if agy_quota_exhausted():
                continue
            model = model or entry_model
            effort = effort or entry_thinking
            break
        if opencode_replies(entry_model):
            return opencode_task(d, prompt, name, entry_model)
    else:
        kind = "agy"
    cmd = [shutil.which("agy") or os.path.expanduser("~/.local/bin/agy"),
           *bypass_args(),
           "--settings", json.dumps({"trustedWorkspaces": [d]})]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    cmd += ["-i", prompt]
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = create(repo_of(d), d, "agy-auto", env, cmd)
    if auto:
        set_auto(tid)
        snapshot()
    if name:
        rename(tid, name)
    return tid


def claude_task(d, prompt, name="", model="", effort="", cont=False, auto=False):
    """Claude terminal in d with instructions already given; returns the id. cont: resume the folder's latest free
    conversation."""
    d = os.path.realpath(os.path.expanduser(d))
    if not os.path.isdir(d):
        raise RuntimeError("no such folder: " + d)
    cmd = ["env", "CLAUDE_ROUTE=auto", shutil.which("claude") or os.path.expanduser("~/.local/bin/claude"), *bypass_args()]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    sid = resumable(d) if cont else None
    if sid:
        cmd += ["--resume", sid]
    env = dict(os.environ)
    for k in ("TMUX", "TMUX_PANE", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    tid = create(repo_of(d), d, "claude", env, cmd + [prompt])
    if auto:
        set_auto(tid)
        snapshot()
    if name:
        rename(tid, name)
    return tid


LIMIT_SCRIPT = os.environ.get("DASH_LIMIT_SCRIPT", "")  # optional: Python file defining detect(result, exit_code, now=), see docs/instance.md
RESUME_MSG = os.environ.get("DASH_RESUME_MESSAGE") or "The usage limit has reset: carry on where you stopped."
_LIM = []


def _auto_path(tid):
    return os.path.join(STATE, tid + ".auto")


def is_auto(tid):
    return os.path.isfile(_auto_path(tid))


def set_auto(tid, data=None):
    os.makedirs(STATE, exist_ok=True)
    with open(_auto_path(tid), "w", encoding="utf-8") as f:
        json.dump(data or {}, f)


def _limit_reader():
    if not _LIM:
        import importlib.machinery, importlib.util
        ld = importlib.machinery.SourceFileLoader("limit_script", LIMIT_SCRIPT)
        m = importlib.util.module_from_spec(importlib.util.spec_from_loader(ld.name, ld))
        ld.exec_module(m)
        _LIM.append(m)
    return _LIM[0]


def last_turn(path, tail=1 << 20):
    """Last user or assistant entry of the main conversation, or None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - tail))
            lines = f.read().splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        if not _TURN.search(raw):
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("type") in ("user", "assistant") and not o.get("isSidechain") and not o.get("isMeta"):
            return o
    return None


def limit_of(o):
    """{"uuid", "resume_at", "label", "message"} if the entry is the usage limit error, else None."""
    if not o or o.get("type") != "assistant" or not o.get("isApiErrorMessage") or o.get("error") != "rate_limit":
        return None
    c = (o.get("message") or {}).get("content")
    text = c if isinstance(c, str) else "".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
    try:
        at = datetime.datetime.fromisoformat(str(o.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        at = time.time()
    lim = _limit_reader().detect({"type": "result", "is_error": True, "result": text}, 1, now=at)
    if not lim:
        return None
    return {"uuid": str(o.get("uuid") or ""), "resume_at": lim["resume_at"], "label": lim["label"], "message": lim["message"]}


def agy_last_step(path, tail=1 << 20):
    """Last meaningful step of an agy conversation, or None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - tail))
            lines = f.read().splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        if not raw.strip().startswith(b"{"):
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if isinstance(o, dict) and isinstance(o.get("step_index"), int) and o.get("type") != "SYSTEM_MESSAGE":
            return o
    return None


def agy_limit_of(o, conv=""):
    """{"uuid", "resume_at", "label", "message"} if the agy step is a usage limit error, else None."""
    if not o or o.get("source") == "MODEL":
        return None
    if "ERROR" not in str(o.get("type") or "") and o.get("status") != "ERROR":
        return None
    text = str(o.get("content") or "").strip()
    if not text:
        return None
    try:
        at = datetime.datetime.fromisoformat(str(o.get("created_at") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        at = time.time()
    lim = _limit_reader().detect({"type": "result", "is_error": True, "result": text}, 1, now=at)
    if not lim:
        return None
    uid = f"agy:{conv}:{o.get('step_index')}"
    return {"uuid": uid, "resume_at": lim["resume_at"], "label": lim["label"], "message": lim["message"]}


def auto_resume(now=None):
    """One resume round: returns [(id, error uuid)] of the terminals restarted."""
    now = now if now is not None else time.time()
    done = []
    for x in _list():
        tid, host = x["id"], x.get("host", "")
        if not is_auto(tid):
            continue
        if host == REMOTE_ID and not remote_ok():
            continue
        p, _ = chat_file(tid, host)
        if p:
            lim = limit_of(last_turn(p))
        else:
            conv = agy_session(tid, host=host)
            ap = agy_file(conv, host) if conv else ""
            lim = agy_limit_of(agy_last_step(ap), conv) if ap and os.path.isfile(ap) else None
        if not lim or now < lim["resume_at"]:
            continue
        try:
            with open(_auto_path(tid), encoding="utf-8") as f:
                mark = json.load(f)
        except (OSError, ValueError):
            mark = {}
        if not isinstance(mark, dict) or mark.get("nudged") == lim["uuid"]:
            continue
        if say(tid, RESUME_MSG):
            set_auto(tid, {"nudged": lim["uuid"], "at": now})
            done.append((tid, lim["uuid"]))
    return done


def auto_resume_loop(every=60):
    while LIMIT_SCRIPT:
        try:
            auto_resume()
        except Exception:
            pass
        time.sleep(every)


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 4 and sys.argv[1] == "agy":
        try:
            tid = agy_task(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "",
                           os.environ.get("MODEL", ""), os.environ.get("EFFORT", ""),
                           os.environ.get("DASH_AUTO_RESUME") == "1")
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            sys.exit("agy_tmux: " + str(e))
        print(tid)
    elif len(sys.argv) >= 4 and sys.argv[1] == "claude":
        try:
            tid = claude_task(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "",
                              os.environ.get("MODEL", ""), os.environ.get("EFFORT", ""), os.environ.get("NEW", "0") != "1",
                              os.environ.get("DASH_AUTO_RESUME") == "1")
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            sys.exit("claude_tmux: " + str(e))
        print(tid)
    elif len(sys.argv) >= 4 and sys.argv[1] == "opencode":
        try:
            tid = opencode_task(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "",
                                os.environ.get("MODEL", ""))
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            sys.exit("opencode_tmux: " + str(e))
        print(tid)
    else:
        sys.exit('usage: term.py agy|claude|opencode <folder> "<instructions>" [tab name]')
