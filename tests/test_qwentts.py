"""qwentts lane — sidecar lifecycle, voice registry, synth cache."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from agents_voice import qwentts


def _mk_wav_bytes(sr: int = 24000, n: int = 4800) -> bytes:
    import io
    import struct

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(struct.pack(f"<{n}h", *([0] * n)))
    return buf.getvalue()


def _mk_pack(root: Path) -> Path:
    d = root / qwentts.PACK
    d.mkdir(parents=True, exist_ok=True)
    (d / "qwen-talker-0.6b-base-Q8_0.gguf").write_bytes(b"gguf-talk")
    (d / "qwen-tokenizer-12hz-Q8_0.gguf").write_bytes(b"gguf-codec")
    return d


def _mk_voicepack(root: Path, name: str = "zoe") -> Path:
    d = root / "voicepacks" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "prompt.txt").write_text("the exact transcript", encoding="utf-8")
    (d / "ref.spk").write_bytes(b"spk-bytes")
    (d / "ref.rvq").write_bytes(b"rvq-bytes")
    return d


class TestGgufs(unittest.TestCase):
    def test_finds_talker_and_codec(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_pack(root)
            talker, codec = qwentts._ggufs(root)
            self.assertIn("talker", talker.name)
            self.assertIn("tokenizer", codec.name)

    def test_missing_weights_is_honest_error(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError) as ctx:
                qwentts._ggufs(Path(td))
            self.assertIn("models fetch", str(ctx.exception))


class TestEnsureVoice(unittest.TestCase):
    def test_skips_when_already_registered(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(qwentts, "_get", return_value={"voices": [{"name": "zoe"}]}), \
                 mock.patch.object(qwentts, "_post") as post:
                qwentts.ensure_voice("http://x/v1", Path(td), "zoe")
                post.assert_not_called()

    def test_registers_from_latents(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_voicepack(root)
            posted = {}
            with mock.patch.object(qwentts, "_get", return_value={"voices": []}), \
                 mock.patch.object(qwentts, "_post", side_effect=lambda u, p, **kw: posted.update(p) or b"{}") :
                qwentts.ensure_voice("http://x/v1", root, "zoe")
            self.assertEqual(posted["name"], "zoe")
            self.assertEqual(posted["ref_text"], "the exact transcript")
            self.assertEqual(base64.b64decode(posted["spk_b64"]), b"spk-bytes")
            self.assertEqual(base64.b64decode(posted["rvq_b64"]), b"rvq-bytes")

    def test_unknown_voice_without_latents_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(qwentts, "_get", return_value={"voices": []}):
                with self.assertRaises(RuntimeError) as ctx:
                    qwentts.ensure_voice("http://x/v1", Path(td), "ghost")
                self.assertIn("latents", str(ctx.exception))


class TestSynthesize(unittest.TestCase):
    def setUp(self):
        qwentts._PROC = None

    def test_roundtrip_caches_and_posts(self):
        wav = _mk_wav_bytes()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_pack(root)
            _mk_voicepack(root)
            with mock.patch.object(qwentts, "ensure_server", return_value="http://x/v1"), \
                 mock.patch.object(qwentts, "ensure_voice"), \
                 mock.patch.object(qwentts, "_post", return_value=wav) as post:
                a = qwentts.synthesize_qwentts("hello there", root, voice="zoe")
                b = qwentts.synthesize_qwentts("hello there", root, voice="zoe")
            self.assertEqual(a, wav)
            self.assertEqual(b, wav)
            post.assert_called_once()  # second call served from tts-cache

    def test_cache_invalidates_on_latent_change(self):
        wav = _mk_wav_bytes()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_pack(root)
            d = _mk_voicepack(root)
            with mock.patch.object(qwentts, "ensure_server", return_value="http://x/v1"), \
                 mock.patch.object(qwentts, "ensure_voice"), \
                 mock.patch.object(qwentts, "_post", return_value=wav) as post:
                qwentts.synthesize_qwentts("same line", root, voice="zoe")
                (d / "ref.spk").write_bytes(b"spk-bytes-changed")
                qwentts.synthesize_qwentts("same line", root, voice="zoe")
            self.assertEqual(post.call_count, 2)

    def test_non_wav_payload_raises(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_pack(root)
            with mock.patch.object(qwentts, "ensure_server", return_value="http://x/v1"), \
                 mock.patch.object(qwentts, "_post", return_value=b'{"error":"x"}'):
                with self.assertRaises(RuntimeError):
                    qwentts.synthesize_qwentts("x", root, voice="")

    def test_request_shape(self):
        wav = _mk_wav_bytes()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _mk_pack(root)
            captured = {}

            def fake_post(url, payload, timeout=0):
                captured["url"] = url
                captured["payload"] = payload
                return wav

            with mock.patch.object(qwentts, "ensure_server", return_value="http://x/v1"), \
                 mock.patch.object(qwentts, "_post", side_effect=fake_post):
                qwentts.synthesize_qwentts("hi", root, voice="ghostname")
            self.assertEqual(captured["url"], "http://x/v1/audio/speech")
            self.assertEqual(captured["payload"]["voice"], "ghostname")
            self.assertEqual(captured["payload"]["response_format"], "wav")


class TestEnsureServer(unittest.TestCase):
    def setUp(self):
        qwentts._PROC = None

    def test_reuses_running_server(self):
        with mock.patch.object(qwentts, "_get", return_value={"data": []}):
            self.assertEqual(qwentts.ensure_server(Path("/nonexistent"), "http://x/v1"), "http://x/v1")

    def test_spawn_failure_surfaces(self):
        with tempfile.TemporaryDirectory() as td:
            _mk_pack(Path(td))
            with mock.patch.object(qwentts, "_get", side_effect=OSError("down")), \
                 mock.patch.object(qwentts, "_exe", side_effect=RuntimeError("no exe")), \
                 self.assertRaises(RuntimeError):
                    qwentts.ensure_server(Path(td), "http://x/v1")


if __name__ == "__main__":
    unittest.main()
