"""llbspeak lane — voice cloning via the native eureka-protocol worker.

Provider name ``llbspeak``. Same GGUF pack + voicepack latents as the
``qwentts`` HTTP lane, but instead of a tts-server sidecar it keeps ONE
resident ``llb-speak`` subprocess and speaks eureka's stdin/stdout
JSON-line contract directly — the same wire ``llb-serve --tts`` uses:

    > {"op":"speak","text":"...","voice":"qwentts:zoe","format":"wav"}
    < {"ok":true,"bytes":N,...}
    < N raw payload bytes

No HTTP, no port. The worker scans ``voicepacks/`` itself on every
``voices`` call, so a pack's ``ref.spk``/``ref.rvq``/``prompt.txt`` are
picked up live — no registration step. Missing binary or GGUFs are an
honest error, never a silent fallback.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from .qwentts import PACK, _cache_path, _ggufs, _exe, _HEALTH_TIMEOUT_S

_PROC = None
_LOCK = threading.Lock()
_REQ_TIMEOUT_S = 120.0


def _worker_exe() -> Path:
    raw = os.environ.get("AGENTS_LLBSPEAK_BIN", "").strip()
    if raw:
        p = Path(raw).expanduser()
        if p.is_file():
            return p
    name = "llb-speak.exe" if sys.platform == "win32" else "llb-speak"
    try:
        return _exe(name)
    except RuntimeError:
        raise RuntimeError(
            f"{name} not found — build qwentts.cpp (cmake -DGGML_CUDA=ON) and set "
            "AGENTS_QWENTTS_BIN to its build dir, or AGENTS_LLBSPEAK_BIN to the exe"
        )


def _send(req: dict, timeout: float) -> tuple[dict, bytes]:
    """Serialize a request: JSON line on stdin, header line + bytes on stdout.
    The read runs in a daemon thread so a loading/hung worker can't wedge us —
    on timeout the process is killed and the next call respawns."""
    global _PROC
    if _PROC is None or _PROC.poll() is not None:
        raise RuntimeError("llb-speak worker is not running")
    assert _LOCK.locked()
    _PROC.stdin.write((json.dumps(req) + "\n").encode())
    _PROC.stdin.flush()
    proc = _PROC

    out: queue.Queue = queue.Queue(maxsize=1)

    def rd():
        try:
            line = proc.stdout.readline()
            if not line:
                out.put((None, "eof"))
                return
            header = json.loads(line)
            n = header.get("bytes") or 0
            payload = proc.stdout.read(n) if n else b""
            if len(payload) != n:
                out.put((None, "short-read"))
                return
            out.put((header, payload))
        except Exception as e:  # noqa: BLE001 — transport failure -> caller respawns
            out.put((None, str(e)))

    threading.Thread(target=rd, daemon=True).start()
    try:
        header, payload = out.get(timeout=timeout)
    except queue.Empty:
        proc.kill()
        if _PROC is proc:
            _PROC = None
        raise RuntimeError(f"llb-speak worker timed out after {timeout:.0f}s")
    if header is None:
        if _PROC is proc:
            _PROC = None
        raise RuntimeError(f"llb-speak worker went away ({payload[:80]!r})")
    return header, payload


def ensure_worker(models_dir: Path) -> None:
    """Spawn the resident worker if absent; a voices probe doubles as the
    ready check — the worker queues it until model load + warm complete."""
    global _PROC
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None:
            return
        talker, codec = _ggufs(Path(models_dir))
        exe = _worker_exe()
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        _PROC = subprocess.Popen(
            [
                str(exe), "--model", str(talker), "--codec", str(codec),
                "--dir", str(Path(models_dir) / "voicepacks"),
            ],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=flags,
        )
        try:
            _send({"op": "voices"}, timeout=_HEALTH_TIMEOUT_S)
        except Exception:
            if _PROC is not None:
                _PROC.kill()
            _PROC = None
            raise


def _known_voices() -> list[str]:
    header, _ = _send({"op": "voices"}, timeout=_REQ_TIMEOUT_S)
    return [v.get("name", "") for v in header.get("voices", [])]


def synthesize_llbspeak(text: str, models_dir: Path, voice: str = "") -> bytes:
    """Speak via the worker protocol. Voicepack latents are discovered from
    the pack dir — a pack added since spawn is picked up by the rescan."""
    cache = _cache_path(models_dir, voice or "-", text)
    if voice and cache.is_file():
        return cache.read_bytes()

    ensure_worker(models_dir)
    with _LOCK:
        if voice:
            try:
                names = _known_voices()  # also re-scans the pack dir inside the worker
            except RuntimeError:
                ensure_worker(models_dir)
                names = _known_voices()
            if voice not in names:
                raise RuntimeError(
                    f"voice {voice!r} unknown to llb-speak — known: {names or '[]'} "
                    f"(needs ref.spk + ref.rvq + prompt.txt under {Path(models_dir) / 'voicepacks' / voice})"
                )
        req = {"op": "speak", "text": text, "format": "wav"}
        if voice:
            req["voice"] = f"qwentts:{voice}"
        header, payload = _send(req, timeout=_REQ_TIMEOUT_S)
    if not header.get("ok"):
        raise RuntimeError(f"llb-speak speak failed: {header.get('error', header)}")
    if voice:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(payload)
    return payload
