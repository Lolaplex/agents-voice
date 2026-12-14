"""llbspeak lane — native worker protocol, cache, voice discovery."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_voice import llbspeak


def _mk_pack(root: Path) -> Path:
    d = root / llbspeak.PACK
    d.mkdir(parents=True, exist_ok=True)
    (d / "qwen-talker-0.6b-base-Q8_0.gguf").write_bytes(b"gguf-talk")
    (d / "qwen-tokenizer-12hz-Q8_0.gguf").write_bytes(b"gguf-codec")
    return d


def _mk_voicepack(root: Path, name: str = "zoe") -> Path:
    d = root / "voicepacks" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "prompt.txt").write_text("the exact transcript", encoding="utf-8")
    (d / "ref.spk").write_bytes(b"\x00" * 4096)
    (d / "ref.rvq").write_bytes(b"\x01" * 256)
    return d


def _wire(*replies: tuple[dict, bytes]) -> io.BytesIO:
    buf = io.BytesIO()
    for header, payload in replies:
        h = dict(header, bytes=len(payload))
        buf.write(json.dumps(h).encode() + b"\n" + payload)
    buf.seek(0)
    return buf


def _fake_proc(stdout: io.BytesIO) -> mock.MagicMock:
    p = mock.MagicMock()
    p.poll.return_value = None
    p.stdin = io.BytesIO()
    p.stdout = stdout
    return p


class SendTests(unittest.TestCase):
    def tearDown(self):
        llbspeak._PROC = None

    def test_send_parses_header_and_payload(self):
        wav = b"RIFF" + b"\x00" * 100
        proc = _fake_proc(_wire(({"ok": True, "format": "wav"}, wav)))
        llbspeak._PROC = proc
        with llbspeak._LOCK:
            header, payload = llbspeak._send({"op": "speak", "text": "hi"}, timeout=10)
        self.assertTrue(header["ok"])
        self.assertEqual(payload, wav)
        req = json.loads(proc.stdin.getvalue().decode().strip())
        self.assertEqual(req["op"], "speak")

    def test_send_dead_process_raises(self):
        proc = _fake_proc(_wire())
        llbspeak._PROC = proc
        with llbspeak._LOCK:
            with self.assertRaises(RuntimeError):
                llbspeak._send({"op": "voices"}, timeout=10)

    def test_send_no_worker_raises(self):
        llbspeak._PROC = None
        with llbspeak._LOCK:
            with self.assertRaises(RuntimeError):
                llbspeak._send({"op": "voices"}, timeout=10)


class SynthesizeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        _mk_pack(self.root)
        _mk_voicepack(self.root)

    def tearDown(self):
        self.td.cleanup()
        llbspeak._PROC = None

    def _proc(self, *replies):
        proc = _fake_proc(_wire(*replies))
        llbspeak._PROC = proc
        return proc

    def test_speak_returns_wav_and_caches(self):
        wav = b"RIFF-fake-audio"
        self._proc(
            ({"ok": True, "voices": [{"name": "zoe"}]}, b""),
            ({"ok": True, "format": "wav"}, wav),
        )
        out = llbspeak.synthesize_llbspeak("hello", self.root, voice="zoe")
        self.assertEqual(out, wav)
        cached = list((self.root / "tts-cache").glob("*.wav"))
        self.assertEqual(len(cached), 1)
        # second call replays the cache without touching the worker
        llbspeak._PROC = _fake_proc(_wire())
        self.assertEqual(llbspeak.synthesize_llbspeak("hello", self.root, voice="zoe"), wav)

    def test_unknown_voice_errors_with_known_list(self):
        self._proc(({"ok": True, "voices": [{"name": "zoe"}]}, b""))
        with self.assertRaises(RuntimeError) as ctx:
            llbspeak.synthesize_llbspeak("hi", self.root, voice="ghost")
        self.assertIn("zoe", str(ctx.exception))

    def test_engine_error_propagates(self):
        self._proc(
            ({"ok": True, "voices": [{"name": "zoe"}]}, b""),
            ({"ok": False, "status": 400, "error": "boom"}, b""),
        )
        with self.assertRaises(RuntimeError) as ctx:
            llbspeak.synthesize_llbspeak("hi", self.root, voice="zoe")
        self.assertIn("boom", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
