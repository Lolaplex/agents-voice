"""Tests for the public synth.synthesize/status entry points."""

import os
import tempfile
import unittest
from unittest.mock import patch

from agents_voice.config import VoiceConfig
from agents_voice.synth import VoiceUnavailable, status, synthesize

KEY_ENVS = (
    "AZURE_SPEECH_KEY",
    "AZURE_TTS_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ELEVENLABS_API_KEY",
    "XI_API_KEY",
    "CUSTOM_TTS_KEY",
    "GROQ_API_KEY",
)

WAV_BYTES = b"RIFF" + b"\x00" * 40
MP3_BYTES = b"ID3" + b"\x00" * 10
MP3_FRAME_BYTES = bytes([0xFF, 0xFB]) + b"\x00" * 10
BIN_BYTES = b"\x01\x02\x03\x04"


class SynthTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self._tmp.write(b"{}")
        self._tmp.close()
        self._env_patcher = patch.dict(os.environ, {}, clear=False)
        env = {k: "" for k in KEY_ENVS}
        env["AGENTS_VOICE_CONFIG"] = self._tmp.name
        self._env_patcher = patch.dict(os.environ, env)
        self._env_patcher.start()
        for key in KEY_ENVS:
            os.environ.pop(key, None)

    def tearDown(self):
        self._env_patcher.stop()
        os.unlink(self._tmp.name)


class TestFormatDetection(SynthTestCase):
    def _run(self, payload):
        with patch("agents_voice.synth.synthesize_azure", return_value=payload):
            cfg = VoiceConfig(provider="azure", keys={"azure": "k"})
            return synthesize("hello", config=cfg)

    def test_wav_detected(self):
        audio, fmt = self._run(WAV_BYTES)
        self.assertEqual(fmt, "wav")
        self.assertEqual(audio, WAV_BYTES)

    def test_mp3_id3_detected(self):
        _, fmt = self._run(MP3_BYTES)
        self.assertEqual(fmt, "mp3")

    def test_mp3_frame_detected(self):
        _, fmt = self._run(MP3_FRAME_BYTES)
        self.assertEqual(fmt, "mp3")

    def test_bin_fallback(self):
        _, fmt = self._run(BIN_BYTES)
        self.assertEqual(fmt, "bin")


class TestProviderSelection(SynthTestCase):
    @patch("agents_voice.synth.synthesize_openai_compatible", return_value=WAV_BYTES)
    def test_provider_override_takes_defaults(self, mock_synth):
        cfg = VoiceConfig(provider="azure", keys={"azure": "k", "groq": "g"})
        synthesize("hi", provider="groq", config=cfg)
        passed_cfg = mock_synth.call_args[0][1]
        self.assertEqual(mock_synth.call_args[1].get("provider_override"), "groq")
        self.assertEqual(passed_cfg.model, "playai-tts")
        self.assertEqual(passed_cfg.voice, "Fritz-PlayAI")
        self.assertEqual(passed_cfg.base_url, "https://api.groq.com/openai/v1")

    @patch("agents_voice.synth.synthesize_openai_compatible", return_value=WAV_BYTES)
    def test_explicit_voice_wins(self, mock_synth):
        cfg = VoiceConfig(provider="azure", keys={"azure": "k", "groq": "g"})
        synthesize("hi", provider="groq", voice="Custom-Voice", config=cfg)
        passed_cfg = mock_synth.call_args[0][1]
        self.assertEqual(passed_cfg.voice, "Custom-Voice")
        self.assertEqual(passed_cfg.model, "playai-tts")

    @patch("agents_voice.synth.synthesize_openai_compatible", return_value=MP3_BYTES)
    def test_fallback_to_groq(self, mock_synth):
        os.environ["GROQ_API_KEY"] = "groq-key"
        cfg = VoiceConfig(provider="azure")  # no azure key anywhere
        audio, fmt = synthesize("hi", config=cfg)
        self.assertEqual(fmt, "mp3")
        passed_cfg = mock_synth.call_args[0][1]
        self.assertEqual(passed_cfg.provider, "groq")
        self.assertEqual(passed_cfg.model, "playai-tts")


class TestSavedSettings(SynthTestCase):
    @patch("agents_voice.synth.synthesize_openai_compatible", return_value=WAV_BYTES)
    def test_naming_the_saved_provider_keeps_its_address(self, mock_synth):
        cfg = VoiceConfig(provider="local", voice="mine", base_url="http://127.0.0.1:9/v1")
        synthesize("hi", provider="custom", config=cfg)
        used = mock_synth.call_args[0][1]
        self.assertEqual((used.voice, used.base_url), ("mine", "http://127.0.0.1:9/v1"))


class TestMissingKey(SynthTestCase):
    def test_missing_key_raises(self):
        cfg = VoiceConfig(provider="azure")
        with self.assertRaises(VoiceUnavailable) as ctx:
            synthesize("hi", config=cfg)
        self.assertIn("azure", str(ctx.exception))

    def test_empty_text_raises(self):
        with self.assertRaises(VoiceUnavailable):
            synthesize("   ", config=VoiceConfig(provider="custom"))

    def test_unknown_provider_raises(self):
        with self.assertRaises(VoiceUnavailable):
            synthesize("hi", provider="not-a-provider", config=VoiceConfig())

    @patch("agents_voice.synth.synthesize_openai_compatible", return_value=WAV_BYTES)
    def test_text_truncated_to_4000(self, mock_synth):
        cfg = VoiceConfig(provider="custom")
        synthesize("x" * 5000, config=cfg)
        self.assertEqual(len(mock_synth.call_args[0][0]), 4000)


class TestStatus(SynthTestCase):
    def test_status_ready(self):
        cfg = VoiceConfig(provider="azure", keys={"azure": "k"})
        result = status(cfg)
        self.assertEqual(result, {"ready": True, "provider": "azure", "reason": ""})

    def test_status_not_ready_missing_key(self):
        cfg = VoiceConfig(provider="azure")
        result = status(cfg)
        self.assertFalse(result["ready"])
        self.assertEqual(result["provider"], "azure")
        self.assertIn("azure", result["reason"])

    def test_status_ready_custom_without_key(self):
        result = status(VoiceConfig(provider="custom"))
        self.assertTrue(result["ready"])

    def test_status_groq_fallback(self):
        os.environ["GROQ_API_KEY"] = "groq-key"
        result = status(VoiceConfig(provider="azure"))
        self.assertTrue(result["ready"])
        self.assertEqual(result["provider"], "groq")


if __name__ == "__main__":
    unittest.main()
