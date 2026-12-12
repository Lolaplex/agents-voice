"""In-process local TTS runtime — sherpa-onnx OfflineTts, lazily imported.

Provider name ``sherpa`` (distinct from ``local``/``kokoro`` which are
OpenAI-compatible HTTP servers). The zero-heavy-deps core is preserved:
sherpa_onnx and numpy only import inside this lane — missing engine or
pack is an honest error, never a silent fallback to cloud.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

from .models import PACKS, pack_dir


def _wav_bytes(samples, sample_rate: int) -> bytes:
    """float32 mono samples -> 16-bit PCM wav bytes."""
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _build_tts(pack: Path, name: str, num_threads: int = 4):
    import sherpa_onnx

    if name == "tts-kokoro-en":
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(pack / "model.onnx"),
                    voices=str(pack / "voices.bin"),
                    tokens=str(pack / "tokens.txt"),
                    data_dir=str(pack / "espeak-ng-data"),
                ),
                num_threads=num_threads,
                provider="cpu",
            )
        )
    else:  # tts-melo
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(pack / "model.onnx"),
                    lexicon=str(pack / "lexicon.txt"),
                    tokens=str(pack / "tokens.txt"),
                    dict_dir=str(pack / "dict"),
                ),
                num_threads=num_threads,
                provider="cpu",
            ),
            max_num_sentences=2,
        )
    if not cfg.validate():
        raise RuntimeError(f"tts config invalid for pack {name} at {pack}")
    return sherpa_onnx.OfflineTts(cfg)


def synthesize_local(
    text: str,
    models_dir: Path,
    pack: str = "tts-melo",
    sid: int = 0,
    speed: float = 1.0,
    num_threads: int = 4,
) -> bytes:
    """Synthesize text with a local sherpa pack; returns wav bytes."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        raise RuntimeError(
            "sherpa-onnx is not installed (pip install sherpa-onnx — "
            "the local lane is an opt-in extra, core stays stdlib-only)"
        )
    if pack not in PACKS:
        raise ValueError(f"unknown local tts pack {pack!r} — known: {sorted(PACKS)}")
    d = pack_dir(models_dir, pack)
    missing = [f for f in PACKS[pack]["required"] if not any(d.glob(f))]
    if missing:
        raise RuntimeError(
            f"local tts pack {pack} missing files {missing} under {d} "
            f"(agents-voice models fetch {pack})"
        )
    tts = _build_tts(d, pack, num_threads)
    audio = tts.generate(text, sid=sid, speed=speed)
    return _wav_bytes(audio.samples, audio.sample_rate)
