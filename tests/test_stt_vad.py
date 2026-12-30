"""stt.py: end-of-speech detection (VAD/endpointing) for dictation."""
import json, os, queue, struct, sys, threading, time, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import stt  # noqa: E402

SPEECH = struct.pack("<h", 3000) * 2560
SILENCE = b"\0\0" * 2560


class FakeWS:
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
    def send(self, data, op=2):
        super().send(data, op)
        if op == 1 and b"input_audio_buffer.commit" in data:
            self.q.put((1, b'{"type":"input_audio_buffer.committed"}'))


def msgs(ws):
    return [json.loads(d) for op, d in ws.sent if op == 1]


class Endpointing(unittest.TestCase):
    def run_bridge(self, page_in):
        page, up = FakeWS(page_in), FakeUp([(1, b'{"type":"session.created"}')])
        with mock.patch.object(stt, "connect", return_value=up):
            t = threading.Thread(target=stt.bridge, args=(page,), daemon=True)
            t.start()
            t.join(5)
        self.assertFalse(t.is_alive(), "the relay did not end")
        return page, up

    def test_speech_then_silence_ends_without_manual_stop(self):
        page_in = [(2, SPEECH)] + [(2, SILENCE)] * 8
        page, up = self.run_bridge(page_in)
        m = msgs(page)
        self.assertEqual(m[0], {"type": "ready"})
        self.assertEqual([x["type"] for x in m][-1], "done")
        sent = [json.loads(d) for op, d in up.sent if op == 1]
        self.assertEqual(sent.count({"type": "input_audio_buffer.commit"}), 1,
                         "silence after speech commits the utterance automatically")
        self.assertIn((2, SPEECH), up.sent)

    def test_pause_mid_sentence_is_not_cut(self):
        ep = stt.Endpoint()
        self.assertFalse(ep.feed(SPEECH))
        for _ in range(3):  # 480 ms pause: below the default 1 s hangover
            self.assertFalse(ep.feed(SILENCE))
        self.assertFalse(ep.feed(SPEECH), "speech resumes before the silence threshold")
        for _ in range(6):  # 960 ms
            self.assertFalse(ep.feed(SILENCE))
        self.assertTrue(ep.feed(SILENCE), "1 s of continuous silence after speech ends it")

    def test_threshold_is_configurable(self):
        ep = stt.Endpoint(silence_ms=320)
        self.assertFalse(ep.feed(SPEECH))
        self.assertFalse(ep.feed(SILENCE))
        self.assertTrue(ep.feed(SILENCE))

    def test_initial_silence_waits_for_speech_and_manual_stop_still_works(self):
        page_in = [(2, SILENCE)] * 10 + [(1, b'{"type":"stop"}')]
        page, up = self.run_bridge(page_in)
        m = msgs(page)
        self.assertEqual([x["type"] for x in m][-1], "done")
        sent = [json.loads(d) for op, d in up.sent if op == 1]
        self.assertEqual(sent[-1], {"type": "input_audio_buffer.commit"})


if __name__ == "__main__":
    unittest.main()
