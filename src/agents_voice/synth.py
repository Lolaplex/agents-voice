"""Text to audio for every caller."""

from __future__ import annotations

import copy
from typing import Optional

from .azure import synthesize_azure
from .config import PROVIDER_DEFAULTS, VoiceConfig, load_config
from .providers import (
    synthesize_elevenlabs,
    synthesize_gemini,
    synthesize_openai_compatible,
)

MAX_TEXT = 4000
_LOCAL_NAMES = ("local", "kokoro", "custom")


class VoiceUnavailable(RuntimeError):
    """Speech is not set up; the message says what is missing."""


def audio_format(data: bytes) -> str:
    if data[:4] == b"RIFF":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    return "bin"


def _name(provider: str) -> str:
    clean = (provider or "").strip().lower()
    return "custom" if clean in _LOCAL_NAMES else clean


def prepare(
    config: Optional[VoiceConfig] = None, provider: str = "", model: str = "", voice: str = ""
) -> VoiceConfig:
    """The settings one request runs with. Raises when speech is not set up."""
    cfg = copy.deepcopy(config or load_config())
    saved = _name(cfg.provider)
    chosen = _name(provider)
    if not chosen:
        chosen = saved
        # Without a key for the saved provider, a Groq key is enough to speak.
        if chosen != "custom" and not cfg.get_key(chosen) and cfg.get_key("groq"):
            chosen = "groq"
    if chosen not in PROVIDER_DEFAULTS:
        raise VoiceUnavailable(
            f"Unknown voice provider '{chosen}'. Known: {', '.join(PROVIDER_DEFAULTS)}")
    if chosen != saved:
        # Saved model, voice and address belong to the other provider.
        defaults = PROVIDER_DEFAULTS[chosen]
        cfg.model, cfg.voice, cfg.base_url = (
            defaults["model"], defaults["voice"], defaults["base_url"])
    cfg.provider = chosen
    cfg.model = (model or "").strip() or cfg.model
    cfg.voice = (voice or "").strip() or cfg.voice
    if chosen not in ("custom", "sherpa", "qwentts", "llbspeak") and not cfg.get_key(chosen):
        raise VoiceUnavailable(f"The voice provider '{chosen}' has no API key")
    return cfg


def synthesize(
    text: str,
    *,
    provider: str = "",
    model: str = "",
    voice: str = "",
    config: Optional[VoiceConfig] = None,
) -> tuple[bytes, str]:
    """Return the spoken text as (audio, format); format is mp3, wav or bin."""
    clean = (text or "").strip()[:MAX_TEXT]
    if not clean:
        raise VoiceUnavailable("There is no text to speak")
    cfg = prepare(config, provider, model, voice)
    if cfg.provider == "sherpa":
        from .config import resolve_models_dir
        from .local import synthesize_local

        models = resolve_models_dir(cfg)
        if models is None:
            raise VoiceUnavailable(
                "models_dir is not configured (agents-voice models fetch tts-melo)")
        try:
            sid = int(cfg.voice)
            voicepack = ""
        except ValueError:
            sid = 0
            voicepack = cfg.voice  # a cached clone name under voicepacks/
        audio = synthesize_local(
            clean, models, pack=cfg.model or "tts-melo", sid=sid,
            speed=cfg.speed, voicepack=voicepack)
    elif cfg.provider == "qwentts":
        from .config import resolve_models_dir
        from .qwentts import synthesize_qwentts

        models = resolve_models_dir(cfg)
        if models is None:
            raise VoiceUnavailable(
                "models_dir is not configured (agents-voice models fetch tts-qwentts)")
        audio = synthesize_qwentts(
            clean, models, voice=cfg.voice, base_url=cfg.base_url, model=cfg.model)
    elif cfg.provider == "llbspeak":
        from .config import resolve_models_dir
        from .llbspeak import synthesize_llbspeak

        models = resolve_models_dir(cfg)
        if models is None:
            raise VoiceUnavailable(
                "models_dir is not configured (agents-voice models fetch tts-qwentts)")
        audio = synthesize_llbspeak(clean, models, voice=cfg.voice)
    elif cfg.provider == "azure":
        audio = synthesize_azure(clean, cfg)
    elif cfg.provider == "gemini":
        audio = synthesize_gemini(clean, cfg)
    elif cfg.provider == "elevenlabs":
        audio = synthesize_elevenlabs(clean, cfg)
    else:
        audio = synthesize_openai_compatible(clean, cfg, provider_override=cfg.provider)
    return audio, audio_format(audio)


def status(config: Optional[VoiceConfig] = None) -> dict:
    """Whether speech is set up. Asks no server."""
    saved = config or load_config()
    try:
        cfg = prepare(saved)
    except VoiceUnavailable as exc:
        return {"ready": False, "provider": _name(saved.provider), "reason": str(exc)}
    return {"ready": True, "provider": cfg.provider, "reason": ""}
