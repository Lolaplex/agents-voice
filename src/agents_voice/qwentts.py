"""qwentts lane — voice cloning via qwentts.cpp tts-server (GGML).

Provider name ``qwentts``. Shape mirrors the sherpa lane's opt-in
contract: the C++ sidecar and GGUF packs are fetched/installed
separately (``agents-voice models fetch tts-qwentts`` for weights,
``AGENTS_QWENTTS_BIN`` points at the directory holding
``tts-server.exe``/``qwen-codec.exe``) — absence is an honest error,
never a silent fallback.

Unlike sherpa (in-process, reloads per call) the lane keeps ONE
resident ``tts-server`` subprocess and talks plain OpenAI-compatible
HTTP to it — so warm synth costs the model's ~50ms TTFA, not a model
load. Voicepacks register server-side from their ``ref.spk`` /
``ref.rvq`` latents (``qwen-codec`` extracts them in ``voicepack
add``); a pack without latents still works for sherpa, and a voice the
server already registered passes straight through.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8881/v1"
PACK = "tts-qwentts"
_HEALTH_TIMEOUT_S = 45.0  # GGUF load is ~5-15s on CUDA; CPU/Vulkan first-loads slower

_PROC = None  # sidecar we spawned — kept alive as long as this process lives


def _bin_dir() -> Path | None:
    raw = os.environ.get("AGENTS_QWENTTS_BIN", "").strip()
    if raw:
        return Path(raw).expanduser()
    exe = shutil.which("tts-server") or shutil.which("tts-server.exe")
    return Path(exe).parent if exe else None


def _exe(name: str) -> Path:
    d = _bin_dir()
    if d is not None:
        p = d / name
        if p.is_file():
            return p
    found = shutil.which(name)
    if found:
        return Path(found)
    raise RuntimeError(
        f"{name} not found — build qwentts.cpp (cmake -DGGML_CUDA=ON) and set "
        "AGENTS_QWENTTS_BIN to its build dir, or put the exes on PATH"
    )


def _url(base_url: str) -> str:
    return (os.environ.get("AGENTS_QWENTTS_URL") or base_url or DEFAULT_URL).rstrip("/")


def _ggufs(models_dir: Path) -> tuple[Path, Path]:
    """-> (talker, codec) — any qwen-talker-*.gguf + qwen-tokenizer-*.gguf in the pack."""
    d = models_dir / PACK
    talker = sorted(d.glob("qwen-talker-*.gguf"))
    codec = sorted(d.glob("qwen-tokenizer-*.gguf"))
    if not talker or not codec:
        raise RuntimeError(
            f"GGUF weights missing under {d} (agents-voice models fetch {PACK})"
        )
    return talker[0], codec[0]


def _get(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, payload: dict, timeout: float = 120.0) -> bytes:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "agents-voice"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"qwentts HTTP {e.code}: {body}") from e


def ensure_server(models_dir: Path, base_url: str = "") -> str:
    """Sidecar up -> base_url. Already-running (ours or foreign) is reused —
    tts-server holds no state we need beyond the model + voice registry."""
    global _PROC
    url = _url(base_url)
    try:
        _get(f"{url}/models", timeout=2.0)
        return url
    except Exception:
        pass
    talker, codec = _ggufs(Path(models_dir))
    port = url.rsplit(":", 1)[-1].split("/")[0]
    exe = _exe("tts-server.exe" if sys.platform == "win32" else "tts-server")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    _PROC = subprocess.Popen(
        [
            str(exe), "--model", str(talker), "--codec", str(codec),
            "--port", port or "8881", "--alias", "qwen3-tts-gguf",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    deadline = time.monotonic() + _HEALTH_TIMEOUT_S
    while time.monotonic() < deadline:
        if _PROC.poll() is not None:
            raise RuntimeError(f"tts-server exited during load (code {_PROC.returncode})")
        try:
            _get(f"{url}/models", timeout=2.0)
            return url
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"tts-server not healthy after {_HEALTH_TIMEOUT_S:.0f}s")


def extract_latents(models_dir: Path, pack_dir: Path) -> dict:
    """qwen-codec prompt.wav -> ref.spk + ref.rvq inside the voicepack dir."""
    wav = Path(pack_dir) / "prompt.wav"
    if not wav.is_file():
        return {"ok": False, "error": "prompt.wav missing"}
    try:
        _, codec = _ggufs(Path(models_dir))
        talker, _ = _ggufs(Path(models_dir))
        exe = _exe("qwen-codec.exe" if sys.platform == "win32" else "qwen-codec")
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    r = subprocess.run(
        [str(exe), "--model", str(codec), "--talker", str(talker), "-i", str(wav)],
        capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0:
        return {"ok": False, "error": f"qwen-codec: {r.stderr.strip()[-300:]}"}
    # output lands next to input: prompt.wav -> prompt.rvq + prompt.spk
    rvq, spk = wav.with_suffix(".rvq"), wav.with_suffix(".spk")
    out = {}
    for src, dst in ((rvq, "ref.rvq"), (spk, "ref.spk")):
        if src.is_file():
            src.replace(Path(pack_dir) / dst)
            out[dst] = True
    return {"ok": bool(out.get("ref.spk") and out.get("ref.rvq")), **out}


def ensure_voice(url: str, models_dir: Path, name: str) -> None:
    """Register a voicepack's latents server-side if not already known."""
    try:
        voices = _get(f"{url}/audio/voices").get("voices", [])
    except Exception:
        voices = []
    if any(v.get("name") == name for v in voices):
        return
    d = Path(models_dir) / "voicepacks" / name
    spk, rvq, txt = d / "ref.spk", d / "ref.rvq", d / "prompt.txt"
    if not (spk.is_file() and rvq.is_file() and txt.is_file()):
        raise RuntimeError(
            f"voice {name!r} unknown to tts-server and no latents under {d} "
            "(voicepack add re-run extracts ref.spk/ref.rvq via qwen-codec)"
        )
    _post(
        f"{url}/audio/voices",
        {
            "name": name,
            "ref_text": txt.read_text(encoding="utf-8").strip(),
            "spk_b64": base64.b64encode(spk.read_bytes()).decode(),
            "rvq_b64": base64.b64encode(rvq.read_bytes()).decode(),
        },
        timeout=30.0,
    )


def _cache_path(models_dir: Path, voice: str, text: str) -> Path:
    """Same trick as the sherpa lane — a repeated line replays ~free."""
    import hashlib

    key = f"qwentts|{voice}|{text}"
    d = Path(models_dir) / "voicepacks" / voice
    for f in ("ref.spk", "ref.rvq", "prompt.txt"):
        p = d / f
        if p.is_file():
            st = p.stat()
            key += f"|{f}:{st.st_size}:{st.st_mtime_ns}"
    return Path(models_dir) / "tts-cache" / (hashlib.sha256(key.encode()).hexdigest() + ".wav")


def synthesize_qwentts(
    text: str,
    models_dir: Path,
    voice: str = "",
    base_url: str = "",
    model: str = "qwen3-tts-gguf",
) -> bytes:
    """Speak through the tts-server sidecar; returns wav bytes."""
    models_dir = Path(models_dir)
    cached = _cache_path(models_dir, voice, text)
    if cached.is_file():
        return cached.read_bytes()
    url = ensure_server(models_dir, base_url)
    payload: dict = {"input": text.strip(), "response_format": "wav"}
    if model:
        payload["model"] = model
    if voice:
        try:
            ensure_voice(url, models_dir, voice)
        except RuntimeError:
            # not a local voicepack — pass the name through; the server may
            # know it already or reject honestly
            pass
        payload["voice"] = voice
    wav = _post(f"{url}/audio/speech", payload)
    if wav[:4] != b"RIFF":
        raise RuntimeError(f"qwentts returned non-wav payload: {wav[:200]!r}")
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(wav)
    except OSError:
        pass
    return wav
