"""Local TTS model pack registry — `agents-voice models list|fetch`.

Each pack lands under ``models_dir/<name>``; URLs are pinned upstream
sherpa-onnx release assets — no republishing, no implicit latest.
`synthesize_local` resolves packs by canonical name; `list_packs` is what
status/probe reports.
"""

from __future__ import annotations

import tarfile
import urllib.request
from pathlib import Path

_GH = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

PACKS = {
    "tts-melo": {
        "url": f"{_GH}/tts-models/vits-melo-tts-zh_en.tar.bz2",
        "kind": "tarbz2",
        "dest": "vits-melo-tts-zh_en",
        "required": ("model.onnx", "lexicon.txt", "tokens.txt", "dict"),
        "note": "melo zh+en — proven on the Windows sherpa wheel (piper fails: no espeak frontend)",
    },
    "tts-kokoro-en": {
        "url": f"{_GH}/tts-models/kokoro-en-v0_19.tar.bz2",
        "kind": "tarbz2",
        "dest": "kokoro-en-v0_19",
        "required": ("model.onnx", "voices.bin", "tokens.txt", "espeak-ng-data"),
        "note": "kokoro en — higher-quality English; espeak data ships inside the pack",
    },
    "tts-zipvoice": {
        "url": f"{_GH}/tts-models/sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2",
        "kind": "tarbz2",
        "dest": "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia",
        "required": ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt", "lexicon.txt", "espeak-ng-data"),
        "note": "zipvoice zh+en — zero-shot voice cloning from a cached prompt.wav+prompt.txt voicepack (no training)",
    },
    "vocoder": {
        "url": f"{_GH}/vocoder-models/vocos_24khz.onnx",
        "kind": "file",
        "dest": "vocoder",
        "required": ("vocos_24khz.onnx",),
        "note": "vocos vocoder — required by tts-zipvoice",
    },
    "lexicon-en": {
        "url": f"{_GH}/tts-models/lexicon-en-us.txt",
        "kind": "file",
        "dest": "lexicon-en",
        "required": ("lexicon-en-us.txt",),
        "note": "extra en-US lexicon — extends zipvoice coverage beyond the in-pack lexicon",
    },
    "tts-qwentts": {
        "files": {
            "qwen-talker-0.6b-base-Q8_0.gguf": "https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/resolve/main/qwen-talker-0.6b-base-Q8_0.gguf",
            "qwen-tokenizer-12hz-Q8_0.gguf": "https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/resolve/main/qwen-tokenizer-12hz-Q8_0.gguf",
        },
        "kind": "files",
        "dest": "tts-qwentts",
        "required": ("qwen-talker-0.6b-base-Q8_0.gguf", "qwen-tokenizer-12hz-Q8_0.gguf"),
        "note": "qwen3-tts 0.6B GGML talker + codec (Q8_0, 1.3GB) — provider qwentts, needs AGENTS_QWENTTS_BIN exes; ~50ms TTFA voice clones",
    },
}


def pack_dir(models_dir: Path, name: str) -> Path:
    return models_dir / PACKS[name]["dest"]


def _present(models_dir: Path, name: str) -> bool:
    d = pack_dir(models_dir, name)
    if not d.is_dir():
        return False
    return all(any(d.glob(pat)) for pat in PACKS[name]["required"])


def list_packs(models_dir: Path) -> dict:
    """name -> {present, note} — what `voice status` would resolve."""
    return {
        name: {"present": _present(models_dir, name), "note": p["note"]}
        for name, p in PACKS.items()
    }


def fetch(name: str, models_dir: Path) -> dict:
    if name not in PACKS:
        return {"ok": False, "error": f"unknown pack {name!r} — known: {sorted(PACKS)}"}
    p = PACKS[name]
    if _present(models_dir, name):
        return {"ok": True, "pack": name, "already": True, "path": str(pack_dir(models_dir, name))}
    dest = pack_dir(models_dir, name)
    tmp = models_dir / f".fetch-{name}"
    try:
        models_dir.mkdir(parents=True, exist_ok=True)
        if p["kind"] == "files":
            dest.mkdir(parents=True, exist_ok=True)
            for fname, furl in p["files"].items():
                urllib.request.urlretrieve(furl, str(dest / fname))
            return _finish_fetch(name, models_dir, dest)
        urllib.request.urlretrieve(p["url"], str(tmp))
        if p["kind"] == "file":
            dest.mkdir(parents=True, exist_ok=True)
            tmp.replace(dest / p["required"][0])
        else:
            dest.mkdir(parents=True, exist_ok=True)
            with tarfile.open(tmp) as tf:
                tf.extractall(dest)
            tmp.unlink()
            _flatten(dest)
    except Exception as e:  # noqa: BLE001 — network/extract failure is the honest error
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "pack": name, "error": f"{type(e).__name__}: {e}"}
    return _finish_fetch(name, models_dir, dest)


def _finish_fetch(name: str, models_dir: Path, dest: Path) -> dict:
    if not _present(models_dir, name):
        return {"ok": False, "pack": name, "error": f"fetched but {dest} lacks {PACKS[name]['required']}"}
    return {"ok": True, "pack": name, "path": str(dest)}


def _flatten(dest: Path) -> None:
    """tar.bz2 packs unpack into a nested <model-dir>/ — hoist contents up."""
    subs = [d for d in dest.iterdir() if d.is_dir()]
    files = [f for f in dest.iterdir() if f.is_file()]
    if len(subs) == 1 and not files:
        inner = subs[0]
        for f in inner.iterdir():
            f.rename(dest / f.name)
        inner.rmdir()
