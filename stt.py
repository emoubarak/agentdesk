"""Terminal dictation: WebSocket relay between the page (microphone of the viewing device) and a local streaming
transcription server (DASH_STT). The page sends 16 kHz mono PCM16 and {"type":"stop"}; it receives ready, delta and
done (or error). The transcription server has no TLS, hence the relay on the same origin with the same access check as
terminals."""
import base64, json, os, re, secrets, socket, struct, threading, time, urllib.parse

import term

URL = os.environ.get("DASH_STT") or "ws://127.0.0.1:8093/v1/audio/transcriptions/realtime"
MAX_S = 600
SLOTS = threading.BoundedSemaphore(2)
NON_LATIN = re.compile(r"[Ͱ-ϿЀ-ԯ֐-ۿऀ-෿฀-࿿぀-ヿ㐀-鿿가-힯]")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Upstream(term.WS):
    """Client side of the WebSocket to the transcription server: client frames are masked."""

    def send(self, data, op=2):
        n, mask = len(data), secrets.token_bytes(4)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        body = (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big") if n else b""
        with self.lock:
            if self.closed:
                return
            try:
                self.w.write(head + mask + body)
                self.w.flush()
            except OSError:
                self.closed = True


def connect(url=None, timeout=3):
    u = urllib.parse.urlparse(url or URL)
    s = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
    key = base64.b64encode(secrets.token_bytes(16)).decode()
    s.sendall((f"GET {u.path or '/'}{'?' + u.query if u.query else ''} HTTP/1.1\r\nHost: {u.hostname}:{u.port or 80}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    r = s.makefile("rb")
    status = r.readline()
    if b" 101 " not in status:
        s.close()
        raise OSError("response " + status.decode("latin-1").strip())
    while r.readline() not in (b"\r\n", b"\n", b""):
        pass
    s.settimeout(None)
    return Upstream(r, s.makefile("wb"), s)


def clean(txt):
    txt = CONTROL.sub(" ", txt or "")
    return "" if NON_LATIN.search(txt) else txt


def bridge(page, url=None):
    """Relay one dictation to the end. page: the page's WebSocket (term.WS)."""
    def tell(**m):
        page.send(json.dumps(m, ensure_ascii=False).encode(), 1)

    if not SLOTS.acquire(blocking=False):
        tell(type="error", message="Two dictations are already running on other devices: try again in a moment.")
        page.close()
        return
    try:
        _bridge(page, url, tell)
    finally:
        SLOTS.release()


def _bridge(page, url, tell):
    try:
        up = connect(url)
        up.recv()  # session.created
        up.send(json.dumps({"type": "session.update", "session": {"sample_rate": 16000}}).encode(), 1)
    except Exception:
        tell(type="error", message="The dictation server is not responding (DASH_STT).")
        page.close()
        return
    tell(type="ready")
    done, stopping, heard = threading.Event(), threading.Event(), {"skipped": 0}
    start = time.time()

    def watch():
        """Cut a silent page or a dictation that is too long, otherwise the transcription slot stays taken."""
        while not done.wait(25):
            if time.time() - page.heard > 80 or time.time() - start > MAX_S + 30:
                page.cut()
                up.cut()
                return
            page.send(b"", 9)

    threading.Thread(target=watch, daemon=True).start()

    def from_upstream():
        try:
            while True:
                op, data = up.recv()
                if op == 8:
                    break
                try:
                    e = json.loads(data)
                except ValueError:
                    continue
                t = e.get("type", "")
                if t.endswith(".delta"):
                    txt = clean(e.get("delta", ""))
                    if txt:
                        tell(type="delta", text=txt)
                    elif e.get("delta"):
                        heard["skipped"] += 1
                elif t == "input_audio_buffer.committed":
                    break
                elif t == "error":
                    tell(type="error", message="Dictation server error: " + str(e.get("error", {}).get("message", e))[:200])
        except Exception:
            pass
        finally:
            done.set()
            if not stopping.is_set():
                page.cut()

    threading.Thread(target=from_upstream, daemon=True).start()
    try:
        while not done.is_set():
            op, data = page.recv()
            if op == 8:
                break
            if op == 2:
                if time.time() - start > MAX_S:
                    tell(type="error", message="Dictation stopped after 10 minutes.")
                    break
                up.send(data)
            elif op == 1:
                try:
                    m = json.loads(data)
                except ValueError:
                    continue
                if m.get("type") == "stop":
                    stopping.set()
                    up.send(json.dumps({"type": "input_audio_buffer.commit"}).encode(), 1)
                    done.wait(8)
                    break
    except (EOFError, OSError):
        pass
    if heard["skipped"]:
        tell(type="note", message="Part of it was not recognized as French or English and was not written.")
    tell(type="done")
    done.set()
    for w in (page, up):
        try:
            w.close()
        except Exception:
            pass
    up.cut()
