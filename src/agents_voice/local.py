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


_TTS_CACHE: dict = {}


def _cache_path(
    models_dir: Path, pack: str, sid: int, voicepack: str,
    text: str, speed: float, num_steps: int,
) -> Path:
    """Synthesis wav cache — identical (pack, voice, text, speed, steps)
    replays are byte-identical anyway (or near enough that regeneration
    buys nothing), so repeated lines are ~free. Includes prompt file
    fingerprints so editing prompt.txt/wav invalidates correctly."""
    import hashlib

    key = f"{pack}|{sid}|{voicepack}|{speed}|{num_steps}|{text}"
    if voicepack:
        d = models_dir / "voicepacks" / voicepack
        for f in ("prompt.wav", "prompt.txt"):
            p = d / f
            if p.is_file():
                st = p.stat()
                key += f"|{f}:{st.st_size}:{st.st_mtime_ns}"
    return models_dir / "tts-cache" / (hashlib.sha256(key.encode()).hexdigest() + ".wav")


def _build_tts(pack: Path, name: str, models_dir: Path, num_threads: int = 4):
    """Engine instances are cached per (pack, threads) — ONNX model load is
    the dominant cost (~seconds); repeat invocations must not pay it."""
    key = (name, str(pack), num_threads)
    if key in _TTS_CACHE:
        return _TTS_CACHE[key]
    import sherpa_onnx

    if name == "tts-zipvoice":
        voc = models_dir / "vocoder" / "vocos_24khz.onnx"
        lex_en = models_dir / "lexicon-en" / "lexicon-en-us.txt"
        missing = [p for p in (voc, lex_en) if not p.is_file()]
        if missing:
            # en-us lexicon is NOT optional: uncovered words tokenize to
            # nothing and generate() returns a silent 0s wav — loud error
            # instead of silent failure.
            raise RuntimeError(
                f"zipvoice needs {missing} (agents-voice models fetch vocoder lexicon-en)"
            )
        lexicons = f"{pack / 'lexicon.txt'},{lex_en}"
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                zipvoice=sherpa_onnx.OfflineTtsZipvoiceModelConfig(
                    tokens=str(pack / "tokens.txt"),
                    encoder=str(pack / "encoder.int8.onnx"),
                    decoder=str(pack / "decoder.int8.onnx"),
                    lexicon=lexicons,
                    vocoder=str(voc),
                ),
                num_threads=num_threads,
                provider="cpu",
            )
        )
    elif name == "tts-kokoro-en":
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
    _TTS_CACHE[key] = sherpa_onnx.OfflineTts(cfg)
    return _TTS_CACHE[key]


def synthesize_local(
    text: str,
    models_dir: Path,
    pack: str = "tts-melo",
    sid: int = 0,
    speed: float = 1.0,
    num_threads: int = 4,
    voicepack: str = "",
    num_steps: int = 4,
) -> bytes:
    """Synthesize text with a local sherpa pack; returns wav bytes.

    ``voicepack`` names a cached clone under <models_dir>/voicepacks/<name>
    — only meaningful for zero-shot packs (tts-zipvoice). ``num_steps`` is
    the zipvoice decoder step count: ~linear cost, measured 2.1s@2 vs
    3.6s@4 for a 7-word sentence with a 4.6s prompt on CPU.
    """
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        raise RuntimeError(
            "sherpa-onnx is not installed (pip install sherpa-onnx — "
            "the local lane is an opt-in extra, core stays stdlib-only)"
        )
    if pack not in PACKS:
        raise ValueError(f"unknown local tts pack {pack!r} — known: {sorted(PACKS)}")
    models_dir = Path(models_dir)
    d = pack_dir(models_dir, pack)
    missing = [f for f in PACKS[pack]["required"] if not any(d.glob(f))]
    if missing:
        raise RuntimeError(
            f"local tts pack {pack} missing files {missing} under {d} "
            f"(agents-voice models fetch {pack})"
        )
    cached = _cache_path(models_dir, pack, sid, voicepack, text, speed, num_steps)
    if cached.is_file():
        return cached.read_bytes()
    tts = _build_tts(d, pack, models_dir, num_threads)
    if voicepack:
        if pack != "tts-zipvoice":
            raise ValueError(f"voicepack cloning needs a zero-shot pack (tts-zipvoice), got {pack}")
        from .voicepacks import resolve

        prompt_text, prompt_samples, prompt_sr = resolve(models_dir, voicepack)
        audio = tts.generate(
            text, prompt_text, prompt_samples, prompt_sr,
            speed=speed, num_steps=num_steps,
        )
    else:
        audio = tts.generate(text, sid=sid, speed=speed)
    if len(audio.samples) < audio.sample_rate // 4:
        raise RuntimeError(
            f"tts produced {len(audio.samples)} samples — lexicon miss or "
            "empty text (zipvoice drops untokenizable words silently)"
        )
    wav = _wav_bytes(audio.samples, audio.sample_rate)
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(wav)
    except OSError:
        pass  # cache is best-effort — a read-only models_dir must not break synth
    return wav
