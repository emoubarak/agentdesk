"""CalDAV calendar access, standard library only. All calendars are read for display; events linked to a project carry
its owner/name in CATEGORIES. Events can be created, edited, moved and deleted (recurring series: title, place, notes
and deletion only). An optional feed command (DASH_FEED_CMD) is copied into its own read-only calendar. Settings:
caldav.env in the secrets folder (CALDAV_URL, CALDAV_USER, CALDAV_PASS, CALDAV_CAL)."""
import base64, datetime as dt, hashlib, json, os, re, shlex, subprocess, time, urllib.error, urllib.request, uuid
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import config

DIR = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(config.path("DASH_SECRETS", "secrets"), "caldav.env")
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "a": "http://apple.com/ns/ical/", "cs": "http://calendarserver.org/ns/"}
TIMEOUT = 15
# optional read-only calendar filled from a command that prints JSON (format in docs/instance.md)
FEED_CMD = shlex.split(os.environ.get("DASH_FEED_CMD", ""))
FEED_CAL = os.environ.get("DASH_FEED_CAL") or "feed"
FEED_STATE = config.path("DASH_FEED_STATE", "feed-state.json")
FEED_EVERY = 600  # seconds


TZ = ZoneInfo(os.environ.get("TZ_DASH", "Europe/Paris"))
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
RRULE = re.compile(r"^FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;(INTERVAL|COUNT|BYMONTHDAY|BYDAY|BYMONTH)=[A-Z0-9,+-]{1,40}|;UNTIL=\d{8}(T\d{6}Z)?)*$")
RENAMES_FILE = os.environ.get("DASH_REPO_RENAMES", "")  # optional: one "old/name new/name" per line
_REN = {"mtime": None, "map": {}}


def repo_renames():
    """{old owner/name in lower case: new owner/name}, reread when the file changes; {} if missing or in another shape."""
    try:
        m = os.stat(RENAMES_FILE).st_mtime
        if _REN["mtime"] != m:
            _REN["map"] = {a.lower(): b for a, b in re.findall(r'^\s*"?([\w.-]+/[\w.-]+)[ \t]+([\w.-]+/[\w.-]+)"?[ \t]*(?:#.*)?$', open(RENAMES_FILE).read(), re.M)}
            _REN["mtime"] = m
    except OSError:
        _REN["map"] = {}
    return _REN["map"]


def resolve_repo(repo):
    """Current name of a repository (follows chains of renames), keeping the case of the given owner."""
    cur, seen = repo, set()
    while cur and cur.lower() in repo_renames() and cur.lower() not in seen:
        seen.add(cur.lower())
        new = repo_renames()[cur.lower()]
        owner = cur.split("/")[0]
        cur = (owner if owner.lower() == new.split("/")[0].lower() else new.split("/")[0]) + "/" + new.split("/")[1]
    return cur


def load_cfg():
    if not os.path.exists(ENV):
        return None
    cfg = dict(l.strip().split("=", 1) for l in open(ENV) if "=" in l and not l.startswith("#"))
    cfg["CALDAV_URL"] = cfg["CALDAV_URL"].rstrip("/") + "/"
    return cfg


class Cal:
    def __init__(self, cfg):
        self.base = cfg["CALDAV_URL"]
        self.cal = self.base + cfg.get("CALDAV_CAL", "dashboard") + "/"
        self.auth = "Basic " + base64.b64encode(f'{cfg["CALDAV_USER"]}:{cfg["CALDAV_PASS"]}'.encode()).decode()
        self.origin = re.match(r"^(https?://[^/]+)", self.base).group(1)

    def req(self, method, url, body=None, headers=None):
        h = {"Authorization": self.auth, **(headers or {})}
        if body is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/xml; charset=utf-8"
        r = urllib.request.Request(url, data=body.encode() if isinstance(body, str) else body, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=TIMEOUT) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def report(self, url, body):
        st, raw, _ = self.req("REPORT", url, body, {"Depth": "1"})
        if st == 404:
            raise FileNotFoundError(url)
        if st != 207:
            raise IOError(f"REPORT {st}")
        out = []
        for r in ET.fromstring(raw).findall("d:response", NS):
            out.append((r.findtext("d:href", "", NS), r.findtext(".//d:getetag", "", NS), r.findtext(".//c:calendar-data", "", NS)))
        return out


# ---------- iCalendar ----------
def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def fold(line):
    b, out = line.encode(), []
    while len(b) > 75:
        cut = 75 if not out else 74
        while cut and (b[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(b[:cut]); b = b[cut:]
    out.append(b)
    return "\r\n ".join(x.decode() for x in out)


def unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def vevents(text):
    """List of dicts {NAME: (parameters, value)} for each VEVENT."""
    evs, cur, depth = [], None, 0
    for l in unfold(text):
        if l == "BEGIN:VEVENT":
            cur, depth = {}, 0
        elif l == "END:VEVENT" and cur is not None:
            evs.append(cur); cur = None
        elif cur is not None and l.startswith("BEGIN:"):
            depth += 1
        elif cur is not None and l.startswith("END:"):
            depth -= 1
        elif cur is not None and depth == 0 and ":" in l:
            m = re.match(r'^((?:[^:"]|"[^"]*")*):(.*)$', l)
            if not m:
                continue
            k, v = m.group(1), m.group(2)
            name, *params = k.split(";")
            cur.setdefault(name.upper(), (params, v))
    return evs


def unesc(s):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), s)


def cats(v):
    """Values of a CATEGORIES line (unescaped commas)."""
    return [unesc(x).strip() for x in re.split(r"(?<!\\),", v) if x.strip()]


KINDS = ("deadline", "move", "check")


def cat_meta(cs):
    return {"kind": next((x[5:] for x in cs if x.startswith("kind:") and x[5:] in KINDS), ""), "done": [x[5:] for x in cs if x.startswith("done:")]}


def ics_date(v):
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}"


def local_date(params, v):
    """Day in the calendar time zone of a DTSTART value: date, UTC, with TZID or floating."""
    if len(v) < 15:
        return ics_date(v)
    t = dt.datetime(int(v[:4]), int(v[4:6]), int(v[6:8]), int(v[9:11]), int(v[11:13]))
    tz = next((p.split("=", 1)[1].strip('"') for p in params if p.upper().startswith("TZID=")), None)
    if v.endswith("Z"):
        t = t.replace(tzinfo=dt.timezone.utc)
    elif tz:
        try:
            t = t.replace(tzinfo=ZoneInfo(tz))
        except Exception:
            return ics_date(v)
    else:
        return ics_date(v)
    return t.astimezone(TZ).date().isoformat()


def utc_key(params, v):
    """Comparable instant of an iCal date."""
    if len(v) < 15:
        return v[:8]
    t = dt.datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
    tz = next((p.split("=", 1)[1].strip('"') for p in params if p.upper().startswith("TZID=")), None)
    if v.endswith("Z"):
        return v[:15] + "Z"
    try:
        t = t.replace(tzinfo=ZoneInfo(tz)) if tz else t.replace(tzinfo=TZ)
    except Exception:
        t = t.replace(tzinfo=TZ)
    return t.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def duration(v):
    m = re.match(r"^P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", v or "")
    if not m:
        return None
    w, d, h, mi, se = (int(x or 0) for x in m.groups())
    return dt.timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=se)


# ---------- synchronization ----------
class Sync:
    def __init__(self):
        self.status = {"ok": None, "at": None, "error": None}
        self.cache = {}
        self.calls = None
        self.feed_at = 0

    def run(self):
        while True:
            cfg = load_cfg()
            if cfg:
                try:
                    c = Cal(cfg)
                    code, _, _ = c.req("PROPFIND", c.base, '<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>', {"Depth": "0"})
                    if code != 207:
                        raise IOError(f"PROPFIND {code}")
                    self.status = {**self.status, "ok": True, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": None}
                except Exception as e:
                    self.status = {"ok": False, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "error": str(e)[:200]}
                if FEED_CMD and time.time() - self.feed_at > FEED_EVERY:
                    self.feed_at = time.time()
                    try:
                        n = self.push_feed(Cal(cfg))
                        self.status = {**self.status, "feed": f"{n} due dates copied at {time.strftime('%H:%M')}"}
                    except Exception as e:  # feed or calendar unreachable: retry soon
                        self.status = {**self.status, "feed": f"error: {str(e)[:200]}"}
                        self.feed_at = time.time() - FEED_EVERY + 120
            time.sleep(60)

    def push_feed(self, c):
        """Copy the feed into its own calendar (one way: an edit made there is overwritten)."""
        p = subprocess.run(FEED_CMD, capture_output=True, text=True, timeout=120)
        if p.returncode:
            raise IOError("reading the feed: " + (p.stderr.strip() or f"code {p.returncode}")[:200])
        items = json.loads(p.stdout)
        if not items:
            raise IOError("the feed returned nothing: nothing is deleted")
        want = {}
        for i in items:
            uid = FEED_CAL + "-" + re.sub(r"[^a-z0-9-]+", "-", i["id"].lower()).strip("-")[:60]
            want[uid] = (i["date"], int(i.get("days") or 1), i["title"], i.get("description") or "", i.get("url") or "")
        try:
            st = json.load(open(FEED_STATE))
        except (OSError, ValueError):
            st = {}
        url = c.base + FEED_CAL + "/"
        for uid, (day, ndays, summary, desc, link) in want.items():
            d0 = dt.date.fromisoformat(day)
            lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//agentdesk//feed//EN", "BEGIN:VEVENT", f"UID:{uid}@{FEED_CAL}",
                     f"DTSTART;VALUE=DATE:{d0:%Y%m%d}", f"DTEND;VALUE=DATE:{d0 + dt.timedelta(days=ndays):%Y%m%d}",
                     "SUMMARY:" + esc(summary), "DESCRIPTION:" + esc(desc), *([f"URL:{link}"] if link else []), "TRANSP:TRANSPARENT"]
            h = hashlib.sha1("\n".join(lines).encode()).hexdigest()
            if st.get(uid) == h:
                continue
            lines += ["DTSTAMP:" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), "END:VEVENT", "END:VCALENDAR"]
            code, _, _ = c.req("PUT", f"{url}{uid}.ics", "\r\n".join(fold(l) for l in lines) + "\r\n", {"Content-Type": "text/calendar; charset=utf-8"})
            if code not in (200, 201, 204):
                raise IOError(f"PUT {uid}: {code}")
            st[uid] = h
        for uid in [u for u in st if u not in want]:
            code, _, _ = c.req("DELETE", f"{url}{uid}.ics")
            if code not in (200, 204, 404):
                raise IOError(f"DELETE {uid}: {code}")
            st.pop(uid)
        os.makedirs(os.path.dirname(FEED_STATE), exist_ok=True)
        json.dump(st, open(FEED_STATE + ".tmp", "w"))
        os.replace(FEED_STATE + ".tmp", FEED_STATE)
        self.cache.clear()
        return len(want)

    def calendars(self, c):
        if self.calls and self.calls[0] > time.time() - 600:
            return self.calls[1]
        body = ('<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:a="http://apple.com/ns/ical/">'
                '<d:prop><d:resourcetype/><d:displayname/><a:calendar-color/><c:supported-calendar-component-set/></d:prop></d:propfind>')
        code, raw, _ = c.req("PROPFIND", c.base, body, {"Depth": "1"})
        if code != 207:
            raise IOError(f"PROPFIND {code}")
        cals = []
        for r in ET.fromstring(raw).findall("d:response", NS):
            if r.find(".//d:resourcetype/c:calendar", NS) is None:
                continue
            comps = [x.get("name") for x in r.findall(".//c:supported-calendar-component-set/c:comp", NS)]
            if comps and "VEVENT" not in comps:
                continue
            href = r.findtext("d:href", "", NS)
            cals.append({"url": c.origin + href, "name": r.findtext(".//d:displayname", "", NS) or href.rstrip("/").rsplit("/", 1)[-1],
                         "color": (r.findtext(".//a:calendar-color", "", NS) or "#0082c9")[:7], "own": c.origin + href == c.cal,
                         "id": href.rstrip("/").rsplit("/", 1)[-1]})
        self.calls = (time.time(), cals)
        return cals

    def events(self, start, end):
        """Events between start and end, recurrences expanded by the server."""
        key = (start, end)
        hit = self.cache.get(key)
        if hit and hit[0] > time.time() - 60:
            return hit[1]
        cfg = load_cfg()
        if not cfg:
            return {"enabled": False, "events": []}
        c = Cal(cfg)
        a = dt.date.fromisoformat(start) - dt.timedelta(days=1)
        b = dt.date.fromisoformat(end) + dt.timedelta(days=1)
        s, e = f"{a:%Y%m%d}T000000Z", f"{b:%Y%m%d}T000000Z"
        body = ('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/><c:calendar-data>'
                f'<c:expand start="{s}" end="{e}"/></c:calendar-data></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
                f'<c:comp-filter name="VEVENT"><c:time-range start="{s}" end="{e}"/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
        out, cals, errs = [], self.calendars(c), []
        for cal in cals:
            try:
                found = c.report(cal["url"], body)
            except FileNotFoundError:
                self.calls = None
                cals = [x for x in cals if x is not cal]
                continue
            except IOError as e:
                errs.append(f"{cal['name']}: {e}")
                continue
            for href, etag, data in found:
                for ev in vevents(data):
                    uid = ev.get("UID", ([], ""))[1]
                    if cal["own"] and uid.endswith("@dashboard"):
                        continue
                    if "DTSTART" not in ev:
                        continue
                    sp, sv = ev["DTSTART"]
                    allday = "VALUE=DATE" in sp or len(sv) == 8
                    endv = ev.get("DTEND", ([], ""))[1]
                    dur = duration(ev.get("DURATION", ([], ""))[1])
                    if not endv and dur:
                        if allday:
                            endv = f"{dt.date.fromisoformat(ics_date(sv)) + dur:%Y%m%d}"
                        elif len(sv) >= 15:
                            endv = (dt.datetime.strptime(sv[:15], "%Y%m%dT%H%M%S") + dur).strftime("%Y%m%dT%H%M%S") + ("Z" if sv.endswith("Z") else "")
                    def iso(v):
                        if len(v) == 8:
                            return ics_date(v)
                        return f"{ics_date(v)}T{v[9:11]}:{v[11:13]}:{v[13:15]}" + ("Z" if v.endswith("Z") else "")
                    out.append({"title": unesc(ev.get("SUMMARY", ([], "(untitled)"))[1]), "start": iso(sv),
                                "end": iso(endv) if endv else None, "allDay": allday, "cal": cal["name"], "color": cal["color"],
                                "where": unesc(ev.get("LOCATION", ([], ""))[1]), "note": unesc(ev.get("DESCRIPTION", ([], ""))[1]),
                                "href": href, "etag": etag, "calId": cal["id"], "rec": "RECURRENCE-ID" in ev or "RRULE" in ev or "RDATE" in ev,
                                "recId": utc_key(*ev["RECURRENCE-ID"]) if "RECURRENCE-ID" in ev else None,
                                **cat_meta(cats(ev.get("CATEGORIES", ([], ""))[1])),
                                "repo": resolve_repo(next((x for x in cats(ev.get("CATEGORIES", ([], ""))[1]) if REPO.match(x)), "")),
                                "shared": "ATTENDEE" in ev, "ro": cal["id"] == FEED_CAL})
        out.sort(key=lambda x: x["start"])
        res = {"enabled": True, "events": out, **({"error": "; ".join(errs)} if errs else {}), "calendars": [{k: x[k] for k in ("id", "name", "color", "own")} for x in cals]}
        self.cache[key] = (time.time(), res)
        return res

    def _href(self, c, href, ro=False):
        """Address of an event, restricted to the user's calendars."""
        m = re.match(r"^(/[A-Za-z0-9._@+=/-]+/)([A-Za-z0-9._@+=%-]+\.ics)$", href or "")
        if not m or ".." in href or not any(x["url"] == c.origin + m.group(1) and (ro or x["id"] != FEED_CAL) for x in self.calendars(c)):
            raise ValueError("event address refused")
        return c.origin + href

    @staticmethod
    def _props(d, dates=True):
        title = str(d.get("title") or "").strip() or "(untitled)"
        p = [f"SUMMARY:{esc(title)}"]
        if str(d.get("where") or "").strip():
            p.append("LOCATION:" + esc(str(d["where"]).strip()))
        if str(d.get("note") or "").strip():
            p.append("DESCRIPTION:" + esc(str(d["note"]).strip()))
        if "repo" in d:
            repo = str(d.get("repo") or "")
            if repo and not REPO.match(repo):
                raise ValueError("invalid project")
            repo = resolve_repo(repo)
            cs = [x for x in d.get("_cats", []) if not REPO.match(x) and not ("kind" in d and x.startswith("kind:"))] + ([repo] if repo else [])
            if d.get("kind"):
                if d["kind"] not in KINDS:
                    raise ValueError("invalid kind")
                cs.append("kind:" + d["kind"])
            if cs:
                p.append("CATEGORIES:" + ",".join(esc(x) for x in cs))
        if dates:
            if d.get("allDay"):
                a, b = dt.date.fromisoformat(d["start"]), dt.date.fromisoformat(d.get("end") or d["start"])
                b = max(b, a + dt.timedelta(days=1))
                p += [f"DTSTART;VALUE=DATE:{a:%Y%m%d}", f"DTEND;VALUE=DATE:{b:%Y%m%d}"]
            else:
                utc = lambda v: dt.datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
                a = utc(d["start"])
                p.append(f"DTSTART:{a:%Y%m%dT%H%M%SZ}")
                if d.get("end"):
                    p.append(f"DTEND:{max(utc(d['end']), a + dt.timedelta(minutes=15)):%Y%m%dT%H%M%SZ}")
            if d.get("rrule"):
                r = str(d["rrule"]).strip().upper()
                if not RRULE.match(r):
                    raise ValueError("invalid repeat rule")
                p.append("RRULE:" + r)
        now = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        return p + [f"DTSTAMP:{now}", f"LAST-MODIFIED:{now}"]

    def save_event(self, d):
        """Create (no href) or update (with href and etag) an event. Returns (HTTP code, message)."""
        cfg = load_cfg()
        if not cfg:
            return 400, "calendar not configured"
        c = Cal(cfg)
        try:
            if not d.get("href"):
                cal = next((x for x in self.calendars(c) if x["id"] == d.get("calId")), None)
                if not cal:
                    return 400, "unknown calendar"
                uid = f"{uuid.uuid4()}@agentdesk-event"
                lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//dashboard//FR", "BEGIN:VEVENT", f"UID:{uid}",
                         *self._props(d), "END:VEVENT", "END:VCALENDAR"]
                code, _, _ = c.req("PUT", f"{cal['url']}{uid}.ics", "\r\n".join(fold(l) for l in lines) + "\r\n",
                                   {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
            else:
                mark = d.get("mark")
                if mark is not None and not (isinstance(mark, dict) and isinstance(mark.get("days", []), list)
                                             and all(isinstance(x, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x) for x in mark.get("days", []))):
                    return 400, "invalid mark"
                url = self._href(c, d["href"], ro=bool(mark))
                code, raw, hd = c.req("GET", url)
                if code != 200:
                    return 409, "event not found (deleted elsewhere?)"
                etag = hd.get("ETag")
                if d.get("etag") and etag and etag != d["etag"]:
                    return 409, "event changed elsewhere in the meantime"
                lines = unfold(raw.decode())
                if not mark and any(l.startswith("ATTENDEE") for l in lines):
                    return 400, "event with attendees: cannot be edited here (everyone would receive an email)"
                parts, block, depth = [], None, 0
                for l in lines:
                    name = re.split(r"[;:]", l, 1)[0].upper()
                    if l == "BEGIN:VEVENT":
                        block, depth = {"lines": [], "rid": None}, 0; continue
                    if block is not None and l == "END:VEVENT":
                        parts.append(block); block = None; continue
                    if block is None:
                        parts.append(l); continue
                    if name == "END":
                        depth -= 1
                    block["lines"].append((l, depth))
                    if depth == 0 and name == "RECURRENCE-ID":
                        k, v = re.match(r'^((?:[^:"]|"[^"]*")*):(.*)$', l).groups()
                        block["rid"] = utc_key(k.split(";")[1:], v)
                    if name == "BEGIN":
                        depth += 1
                blocks = [p for p in parts if isinstance(p, dict)]
                rec = bool(d.get("rec")) or len(blocks) > 1 or any(x.startswith(("RRULE", "RDATE")) for b in blocks for x, dp in b["lines"] if dp == 0)
                target = next((b for b in blocks if d.get("recId") and b["rid"] == d["recId"]), None) or next((b for b in blocks if not b["rid"]), None)
                if not target:
                    return 400, "event unreadable"
                drop = {"SUMMARY", "LOCATION", "DESCRIPTION", "X-ALT-DESC", "DTSTAMP", "LAST-MODIFIED", "SEQUENCE"} | (set() if rec else {"DTSTART", "DTEND", "DURATION"})
                if "repo" in d:
                    drop.add("CATEGORIES")
                    d["_cats"] = [y for x, dp in target["lines"] if dp == 0 and x.upper().startswith("CATEGORIES")
                                  for y in cats(x.split(":", 1)[1])]
                if not mark and not rec and d.get("start"):
                    day = str(d["start"])[:10] if len(str(d["start"])) == 10 else dt.datetime.fromisoformat(d["start"].replace("Z", "+00:00")).astimezone().date().isoformat()
                    if any(x.startswith("done:") for x in d["_cats"]):
                        d["_cats"] = [x for x in d["_cats"] if not x.startswith("done:")] + ["done:" + day]
                if mark:
                    drop = {"CATEGORIES", "LAST-MODIFIED", "DTSTAMP"}
                    cs = [y for x, dp in target["lines"] if dp == 0 and x.upper().startswith("CATEGORIES") for y in cats(x.split(":", 1)[1])]
                    for day in mark.get("days", []):
                        dt.date.fromisoformat(day)
                        cs = [x for x in cs if x != "done:" + day] + (["done:" + day] if mark.get("on") else [])
                    if "kind" in mark:
                        if mark["kind"] not in KINDS:
                            return 400, "invalid kind"
                        cs = [x for x in cs if not x.startswith("kind:")] + ["kind:" + mark["kind"]]
                seq = max([int(re.sub(r"\D", "", x.split(":", 1)[1]) or 0) for x, dp in target["lines"] if dp == 0 and x.upper().startswith("SEQUENCE")] or [0])
                out = []
                for p in parts:
                    if not isinstance(p, dict):
                        out.append(p); continue
                    body = [x for x, dp in p["lines"]]
                    if p is target:
                        body = [x for x, dp in p["lines"] if dp or re.split(r"[;:]", x, 1)[0].upper() not in drop]  # alarms untouched
                        if mark:
                            now = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
                            body += (["CATEGORIES:" + ",".join(esc(x) for x in cs)] if cs else []) + [f"DTSTAMP:{now}", f"LAST-MODIFIED:{now}"]
                        else:
                            body += self._props(d, dates=not rec) + [f"SEQUENCE:{seq + 1}"]
                    out += ["BEGIN:VEVENT", *body, "END:VEVENT"]
                code, _, _ = c.req("PUT", url, "\r\n".join(fold(l) for l in out) + "\r\n",
                                   {"Content-Type": "text/calendar; charset=utf-8", **({"If-Match": etag} if etag else {})})
        except (ValueError, KeyError) as e:
            return 400, str(e)[:200]
        self.cache.clear()
        if code in (200, 201, 204):
            return 200, "ok"
        return (409 if code == 412 else 502), f"the calendar replied {code}"

    def delete_event(self, d):
        cfg = load_cfg()
        if not cfg:
            return 400, "calendar not configured"
        c = Cal(cfg)
        try:
            url = self._href(c, d.get("href"))
        except ValueError as e:
            return 400, str(e)
        code, raw, _ = c.req("GET", url)
        if code == 200 and re.search(rb"^ATTENDEE", raw, re.M):
            return 400, "event with attendees: cannot be deleted here (everyone would receive an email)"
        code, _, _ = c.req("DELETE", url, None, {"If-Match": d["etag"]} if d.get("etag") else {})
        self.cache.clear()
        if code in (200, 204, 404):
            return 200, "ok"
        return (409 if code == 412 else 502), "event changed elsewhere in the meantime" if code == 412 else f"the calendar replied {code}"
