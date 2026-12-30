"""Voicepacks — cached zero-shot voice clones.

A voicepack is just ``<models_dir>/voicepacks/<name>/prompt.wav`` +
``prompt.txt`` — the reference audio and its exact transcript. No
training run: zipvoice reads the pair at synth time, and the qwentts
lane additionally stores ``ref.spk`` + ``ref.rvq`` latents (extracted
by ``qwen-codec`` at add time) for its server-side voice registry.
People make their own by recording a few seconds (``agents-ears
capture`` works for that) and writing what they said. prompt.txt must
match prompt.wav exactly — mismatched text degrades the clone, not the
error message.
"""

from __future__ import annotations

import wave
from pathlib import Path

VOICEPACKS = "voicepacks"


def _pack_dir(models_dir: Path, name: str) -> Path:
    return Path(models_dir) / VOICEPACKS / name


def list_packs(models_dir: Path) -> dict:
    root = Path(models_dir) / VOICEPACKS
    if not root.is_dir():
        return {}
    out = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        out[d.name] = {
            "prompt_wav": (d / "prompt.wav").is_file(),
            "prompt_txt": (d / "prompt.txt").is_file(),
            "qwentts_latents": (d / "ref.spk").is_file() and (d / "ref.rvq").is_file(),
        }
    return out


def add(models_dir: Path, name: str, wav: Path, text: str) -> dict:
    name = name.strip().lower().replace(" ", "-")
    if not name:
        return {"ok": False, "error": "voicepack name required"}
    wav = Path(wav)
    if not wav.is_file():
        return {"ok": False, "error": f"wav not found: {wav}"}
    text = text.strip()
    if not text:
        return {"ok": False, "error": "reference transcript required (prompt.txt must match prompt.wav exactly)"}
    d = _pack_dir(models_dir, name)
    d.mkdir(parents=True, exist_ok=True)
    data = wav.read_bytes()
    (d / "prompt.wav").write_bytes(data)
    (d / "prompt.txt").write_text(text, encoding="utf-8")
    result = {"ok": True, "name": name, "path": str(d), "bytes": len(data)}
    # best-effort: qwentts latents (ref.spk + ref.rvq) when the GGML lane
    # is installed — the pack then serves sherpa AND qwentts.
    try:
        from .qwentts import extract_latents

        lat = extract_latents(Path(models_dir), d)
        result["qwentts_latents"] = lat
    except Exception as e:  # noqa: BLE001 — lane absent is fine, sherpa still works
        result["qwentts_latents"] = {"ok": False, "error": str(e)}
    return result


def resolve(models_dir: Path, name: str):
    """-> (prompt_text, samples float32, sample_rate) or a raise."""
    d = _pack_dir(models_dir, name)
    wav_path = d / "prompt.wav"
    txt_path = d / "prompt.txt"
    if not wav_path.is_file() or not txt_path.is_file():
        raise FileNotFoundError(
            f"voicepack {name!r} incomplete under {d} "
            "(needs prompt.wav + prompt.txt — agents-voice voicepack add)"
        )
    import numpy as np

    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        channels = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        samples = np.frombuffer(raw, dtype=np.float32)
    else:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return txt_path.read_text(encoding="utf-8").strip(), samples, sr
