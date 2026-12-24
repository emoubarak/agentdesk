"""stt.py: dictation relay between the page and the transcription server (both faked)."""
import json, os, queue, sys, threading, time, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
try:
    import stt  # noqa: E402
except ImportError:
    raise unittest.SkipTest("copy without dictation")


class FakeWS:
    """Both ends: recv() reads a queue, send() records; cut() unblocks recv like a network drop."""

    def __init__(self, incoming):
        self.q, self.sent, self.closed, self.heard = queue.Queue(), [], False, time.time()
        for m in incoming:
            self.q.put(m)

    def recv(self):
        m = self.q.get(timeout=5)
        if m is None:
            raise EOFError
        return m

    def send(self, data, op=2):
        if not self.closed:
            self.sent.append((op, data))

    def close(self):
        self.closed = True

    def cut(self):
        self.q.put(None)


class FakeUp(FakeWS):
    """Fake transcription server: "committed" only after the final "commit", like the real one."""

    def send(self, data, op=2):
        super().send(data, op)
        if op == 1 and b"input_audio_buffer.commit" in data:
            self.q.put((1, b'{"type":"input_audio_buffer.committed"}'))


def msgs(ws):
    return [json.loads(d) for op, d in ws.sent if op == 1]


class Relay(unittest.TestCase):
    def run_bridge(self, page_in, up_in):
        page, up = FakeWS(page_in), FakeUp(up_in)
        with mock.patch.object(stt, "connect", return_value=up):
            t = threading.Thread(target=stt.bridge, args=(page,))
            t.start()
            time.sleep(0.3)
            page.q.put((1, b'{"type":"stop"}'))
            t.join(10)
        self.assertFalse(t.is_alive(), "the relay did not end")
        return page, up

    def test_text_streamed_then_noted_and_end(self):
        up_in = [(1, b'{"type":"session.created"}'),
                 (1, json.dumps({"type": "transcript.delta", "delta": "Hello"}).encode()),
                 (1, json.dumps({"type": "transcript.delta", "delta": " Тест"}).encode()),
                 (1, json.dumps({"type": "transcript.delta", "delta": " world\x1b[2J"}).encode())]
        page_in = [(2, b"\0\0" * 2560)]
        page, up = self.run_bridge(page_in, up_in)
        m = msgs(page)
        self.assertEqual(m[0], {"type": "ready"})
        self.assertEqual([x["text"] for x in m if x["type"] == "delta"], ["Hello", " world [2J"])
        self.assertEqual([x["type"] for x in m][-2:], ["note", "done"])
        sent = [json.loads(d) for op, d in up.sent if op == 1]
        self.assertEqual(sent[0], {"type": "session.update", "session": {"sample_rate": 16000}})
        self.assertEqual(sent[-1], {"type": "input_audio_buffer.commit"})
        self.assertIn((2, b"\0\0" * 2560), up.sent)

    def test_server_unreachable(self):
        page = FakeWS([])
        with mock.patch.object(stt, "connect", side_effect=OSError("refused")):
            stt.bridge(page)
        self.assertEqual(msgs(page)[0]["type"], "error")

    def test_two_dictations_at_most(self):
        for _ in range(2):
            self.assertTrue(stt.SLOTS.acquire(blocking=False))
        try:
            page = FakeWS([])
            stt.bridge(page)
            self.assertEqual(msgs(page)[0]["type"], "error")
        finally:
            stt.SLOTS.release()
            stt.SLOTS.release()


if __name__ == "__main__":
    unittest.main()
