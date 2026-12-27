"""High-level speech engine coordinating synthesis, playback, and bridges across all providers."""

from __future__ import annotations

from typing import Optional

from .config import VoiceConfig, load_config
from .player import check_dumbo_bridge_alive, play_wav, send_to_dumbo_bridge, stop_playback
from .synth import prepare, synthesize


def speak(
    text: str,
    wait: bool = False,
    config: Optional[VoiceConfig] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    voice: Optional[str] = None,
) -> str:
    """Speaks the given text using the configured or overridden provider/model/voice."""
    clean_text = text.strip()
    if not clean_text:
        return "Empty text, nothing spoken"

    base_cfg = config or load_config()

    # Check if Dumbo HUD bridge is active (only if no explicit provider override requested)
    if base_cfg.use_dumbo_bridge_if_available and not provider and not model and not voice:
        if check_dumbo_bridge_alive(base_cfg.dumbo_bridge_port):
            if send_to_dumbo_bridge(clean_text, base_cfg.dumbo_bridge_port):
                return "Spoken via Dumbo Veadio HUD"

    cfg = prepare(base_cfg, provider or "", model or "", voice or "")
    prov = cfg.provider
    audio_data, _format = synthesize(clean_text, config=cfg)

    # Delivery mode: inbox (silent/chime, play on hotkey) vs direct (immediate playback)
    from .inbox import save_to_inbox

    save_to_inbox(
        audio_data=audio_data,
        text=clean_text,
        provider=prov,
        model=cfg.model,
        voice=cfg.voice,
        play_chime=cfg.chime,
    )

    if cfg.mode == "direct" or wait:
        play_wav(audio_data, wait=wait)
        return f"Spoken directly via {prov} ({cfg.model} / {cfg.voice})"

    return (
        f"In Mailbox gespeichert ({prov} {cfg.model}/{cfg.voice}). "
        f"Drücke {cfg.hotkey.upper()} zum Anhören."
    )


def stop(config: Optional[VoiceConfig] = None) -> str:
    """Stops any currently playing speech."""
    cfg = config or load_config()
    stop_playback(cfg.dumbo_bridge_port)
    return "Speech stopped"
