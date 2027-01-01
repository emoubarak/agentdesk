"""Notifications on a phone while the page is closed (Web Push, RFC 8030, 8291 and 8292).

The text is encrypted for the phone: the push service of its browser only carries it. Needs the Python package
"cryptography"; without it the page does not offer the option. Keys and phones are in DASH_PUSH (readable by the owner only).
"""
import base64
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config
import term

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
except ImportError:
    ec = None

FILE = config.path("DASH_PUSH", "push.json")
# only the push services of the browsers: the server posts to the address a page gives
SERVICES = re.compile(r"^https://(?:fcm\.googleapis\.com|[\w.-]+\.push\.services\.mozilla\.com|[\w.-]*push\.apple\.com|[\w.-]+\.notify\.windows\.com)/")
CONTACT = os.environ.get("DASH_PUSH_CONTACT") or "mailto:push@example.com"   # asked by the protocol; not a real address by default
TTL = 4 * 3600   # a phone that was off longer does not get old news
SEEN = 2   # seconds for a page that shows this terminal to say it was looked at
_LOCK = threading.RLock()


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64(s):
    return base64.urlsafe_b64decode(str(s) + "=" * (-len(str(s)) % 4))


def _point(k):
    return k.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _private(s):
    return ec.derive_private_key(int.from_bytes(unb64(s), "big"), ec.SECP256R1())


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        d = {}
    d.setdefault("subs", [])
    return d


def _save(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    fd = os.open(FILE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(FILE + ".tmp", FILE)


def _key():
    """The server's signing key, made once: a new one would void every subscription."""
    with _LOCK:
        d = _load()
        if not d.get("key"):
            d["key"] = b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))
            _save(d)
        return _private(d["key"])


def public_key():
    """Key the page subscribes with, or "" when push is not available."""
    return b64(_point(_key().public_key())) if ec else ""


def subs():
    return _load()["subs"] if ec and os.path.exists(FILE) else []


def subscribe(s):
    """Remember a phone; returns its id. ValueError: not a subscription."""
    try:
        url, p, a = str(s["endpoint"]), str(s["keys"]["p256dh"]), str(s["keys"]["auth"])
        ok = SERVICES.match(url) and len(url) < 2000 and len(unb64(a)) == 16
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(p))
    except (KeyError, TypeError, ValueError, AttributeError):
        ok = False
    if not ok:
        raise ValueError("not a push subscription")
    sid = hashlib.sha256(url.encode()).hexdigest()[:12]
    row = {"id": sid, "endpoint": url, "p256dh": p, "auth": a}
    with _LOCK:
        d = _load()
        if row not in d["subs"]:
            d["subs"] = [x for x in d["subs"] if x["id"] != sid] + [row]
            _save(d)
    return sid


def unsubscribe(sid):
    term.PAGES.forget(sid)
    with _LOCK:
        d = _load()
        keep = [x for x in d["subs"] if x["id"] != sid]
        if len(keep) != len(d["subs"]):
            _save({**d, "subs": keep})


def _hkdf(salt, info, n, secret):
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)


def encrypt(data, p256dh, auth, eph=None, salt=None):
    """Body of the request (RFC 8291, aes128gcm, one record). eph and salt: fixed by the test only."""
    eph, salt = eph or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    theirs, mine = unb64(p256dh), _point(eph.public_key())
    shared = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ikm = _hkdf(unb64(auth), b"WebPush: info\0" + theirs + mine, 32, shared)
    cek, nonce = _hkdf(salt, b"Content-Encoding: aes128gcm\0", 16, ikm), _hkdf(salt, b"Content-Encoding: nonce\0", 12, ikm)
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(cek).encrypt(nonce, data + b"\x02", None)


def vapid(url):
    """Authorization header: proves to the push service that the message comes from the server the phone subscribed to."""
    u, k = urllib.parse.urlsplit(url), _key()
    part = lambda o: b64(json.dumps(o, separators=(",", ":")).encode())
    head = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT})
    r, s = decode_dss_signature(k.sign(head.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={head}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={b64(_point(k.public_key()))}"


def send(sub, msg):
    """Hand a message to the push service. Returns "" or the reason it failed; a phone that left is forgotten."""
    req = urllib.request.Request(sub["endpoint"], encrypt(json.dumps(msg, ensure_ascii=False).encode(), sub["p256dh"], sub["auth"]), {
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(TTL), "Urgency": "high",
        "Topic": re.sub(r"[^\w-]", "", msg.get("tag", ""))[:32] or "agentdesk", "Authorization": vapid(sub["endpoint"])})
    for attempt in (0, 1):
        try:
            with urllib.request.urlopen(req, timeout=15):
                return ""
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                unsubscribe(sub["id"])
                return "this phone is no longer subscribed"
            why = f"push service: error {e.code} {e.read(200).decode('utf-8', 'replace')}".strip()
            if e.code < 500:
                break
        except OSError as e:
            why = f"push service unreachable: {getattr(e, 'reason', e)}"
        if not attempt:
            time.sleep(2)
    print("push:", why, flush=True)
    return why


def message(s, note, pending=()):
    """What the phone shows for terminal s; same wording as tnotify in the page. pending: terminals whose notification
    is still worth showing, the phone closes the others."""
    wait, home = s["state"] == "wait", s["repo"] == term.HOME_REPOS
    who, name = s.get("agent") or "Agent", s.get("name") or (s["repo"] if home else s["repo"].rsplit("/", 1)[-1])
    if note["subject"]:
        title = ("Needs you" if wait else "Your call" if note["ask"] else "Done") + ": " + note["subject"]
    else:
        title = f"{who} is waiting for you ({name})" if wait else f"{who} has finished ({name})"
    text = [s.get("msg") or who + " is waiting for your answer."] if wait else [x for x in (note["ask"], note["result"]) if x]
    text = (text or ["Open the terminal to see the result."]) + ([f"{who} · {name}"] if note["subject"] else [])
    return {"title": title, "body": "\n".join(text), "tag": s["id"], "t": s["t"], "wait": wait, "pending": list(pending), "hub": os.environ.get("DASH_HUB_OPEN", ""),
            "url": f"/#terminals/{s['id']}" if home else f"/#{s['repo']}/terminal/{s['id']}"}


def _due(s):
    return s["state"] == "wait" or s["state"] == "done" and s["unseen"] and not s.get("hold")


def _tell(s):
    try:
        time.sleep(SEEN)
        note = term.note(s["id"], 2.0 if s["state"] == "done" else 0)
        rows = term.sessions()
        now = next((x for x in rows if x["id"] == s["id"]), None)
        if not now or (now["state"], now["t"]) != (s["state"], s["t"]) or not _due(now):
            return   # read, answered or resumed in the meantime
        all_ = {x["id"]: x for x in subs()}
        msg = message(now, note, [x["id"] for x in rows if _due(x)])
        for sid in term.PAGES.phones(list(all_)):
            send(all_[sid], msg)
    except Exception as e:
        print("push:", repr(e), flush=True)


def changed(prev, rows):
    """Terminals that just finished or started to wait (same rule as the page). An unreachable machine says nothing of
    its terminals: what was known is kept (None: nothing yet). On hold (commands still running): said when it ends."""
    return [s for s in rows if s["state"] in ("wait", "done") and not s.get("offline") and not s.get("hold")
            and prev.get(s["id"], ()) not in (None, _stamp(s))]


def _stamp(s):
    return s["state"], s["t"], bool(s.get("hold"))


def known(prev, rows):
    return {s["id"]: (prev or {}).get(s["id"]) if s.get("offline") else _stamp(s) for s in rows}


def loop(every=3):
    """Watches the terminals while at least one phone is subscribed, page open or not."""
    prev = None
    while True:
        time.sleep(every)
        try:
            if not subs():
                prev = None
                continue
            # what the pages are shown, unless it is old (no page listened until now)
            rows = json.loads(term.WATCH.snap) if time.time() - term.WATCH.at < 5 else term.sessions()
        except Exception:
            continue
        for s in changed(prev, rows) if prev is not None else ():
            threading.Thread(target=_tell, args=(s,), daemon=True).start()
        prev = known(prev, rows)
