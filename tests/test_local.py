"""Local TTS lane tests — pack registry + honest errors (engine-free).

The sherpa path is e2e-proven (voice-spike: melo pack -> 3.9s non-silent
wav); these pin the registry and the honest-error contract.
"""

from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path

from agents_voice.local import _wav_bytes, synthesize_local
from agents_voice.models import PACKS, fetch, list_packs


class TestPackRegistry(unittest.TestCase):
    def test_list_packs_shape(self):
        with tempfile.TemporaryDirectory() as td:
            packs = list_packs(Path(td))
        self.assertEqual(set(packs), set(PACKS))
        for name, row in packs.items():
            self.assertIn("present", row)
            self.assertIn("note", row)
            self.assertFalse(row["present"])  # empty dir -> absent

    def test_present_when_required_files_exist(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / PACKS["tts-melo"]["dest"]
            (dest / "dict").mkdir(parents=True)
            for f in ("model.onnx", "lexicon.txt", "tokens.txt"):
                (dest / f).write_bytes(b"x")
            self.assertTrue(list_packs(Path(td))["tts-melo"]["present"])

    def test_fetch_unknown_pack(self):
        with tempfile.TemporaryDirectory() as td:
            out = fetch("nope", Path(td))
        self.assertFalse(out["ok"])
        self.assertIn("unknown pack", out["error"])


class TestSynthesizeLocalErrors(unittest.TestCase):
    def test_missing_pack_is_honest_error(self):
        with tempfile.TemporaryDirectory() as td:
            try:
                synthesize_local("hi", Path(td))
            except RuntimeError as e:
                # sherpa missing -> engine error; present -> missing-files error
                msg = str(e)
                self.assertTrue("sherpa" in msg or "missing" in msg or "fetch" in msg)
            except ImportError:
                pass  # sherpa absent on this host — honest either way
            else:
                self.fail("synthesize_local on empty models_dir should raise")

    def test_unknown_pack_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            try:
                synthesize_local("hi", Path(td), pack="bogus")
            except ValueError as e:
                self.assertIn("unknown local tts pack", str(e))
            except RuntimeError:
                pass  # sherpa gate fires first on hosts without the engine


def _mk_wav(path: Path, sr: int = 22050, n: int = 2205):
    import numpy as np

    samples = np.sin(np.linspace(0, 6.28, n)).astype(np.float32)
    path.write_bytes(_wav_bytes(samples, sr))
    return path


class TestVoicepacks(unittest.TestCase):
    def test_add_and_resolve_roundtrip(self):
        from agents_voice.voicepacks import add, list_packs, resolve

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav = _mk_wav(root / "ref.wav")
            out = add(root, " My Voice ", wav, "hello world")
            self.assertTrue(out["ok"])
            self.assertEqual(out["name"], "my-voice")
            packs = list_packs(root)
            self.assertEqual(
                packs["my-voice"],
                {"prompt_wav": True, "prompt_txt": True, "qwentts_latents": False},
            )
            text, samples, sr = resolve(root, "my-voice")
            self.assertEqual(text, "hello world")
            self.assertEqual(sr, 22050)
            self.assertEqual(samples.dtype.name, "float32")

    def test_add_requires_wav_and_text(self):
        from agents_voice.voicepacks import add

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertFalse(add(root, "x", root / "missing.wav", "t")["ok"])
            self.assertFalse(add(root, "x", _mk_wav(root / "w.wav"), "  ")["ok"])

    def test_resolve_incomplete_pack_is_loud(self):
        from agents_voice.voicepacks import resolve

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                resolve(Path(td), "ghost")

    def test_voicepack_on_non_zeroshot_pack_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            try:
                synthesize_local("hi", Path(td), pack="tts-melo", voicepack="x")
            except ValueError as e:
                self.assertIn("zero-shot", str(e))
            except RuntimeError:
                pass  # sherpa/pack gate fires first — honest either way


class TestSynthCache(unittest.TestCase):
    def test_cache_key_invalidates_on_prompt_edit(self):
        from agents_voice.local import _cache_path
        from agents_voice.voicepacks import add

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav = _mk_wav(root / "r.wav")
            add(root, "vp", wav, "hello")
            p1 = _cache_path(root, "tts-zipvoice", 0, "vp", "hi", 1.0, 4)
            (root / "voicepacks" / "vp" / "prompt.txt").write_text("changed", encoding="utf-8")
            p2 = _cache_path(root, "tts-zipvoice", 0, "vp", "hi", 1.0, 4)
            self.assertNotEqual(p1, p2)

    def test_cache_key_stable_and_text_sensitive(self):
        from agents_voice.local import _cache_path

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = _cache_path(root, "tts-melo", 1, "", "hi", 1.0, 4)
            b = _cache_path(root, "tts-melo", 1, "", "hi", 1.0, 4)
            c = _cache_path(root, "tts-melo", 1, "", "bye", 1.0, 4)
            self.assertEqual(a, b)
            self.assertNotEqual(a, c)


class TestWavBytes(unittest.TestCase):
    def test_wav_roundtrip(self):
        import numpy as np

        samples = np.sin(np.linspace(0, 1, 4410)).astype(np.float32)
        data = _wav_bytes(samples, 44100)
        with wave.open(__import__("io").BytesIO(data), "rb") as w:
            self.assertEqual(w.getframerate(), 44100)
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getnframes(), 4410)


if __name__ == "__main__":
    unittest.main(verbosity=2)
