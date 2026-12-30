# AGENTS.md — agents-voice Developer Guidelines

## Architecture Principles
- **Mouth for Coding Agents**: Direct speech output MCP server and CLI for AI coding agents (Antigravity, Cursor, Zed, agents-harness).
- **Separation of Concerns**: Diffs, code, and file listings belong on screen in markdown. Voice is exclusively for concise, natural 1-2 sentence spoken summaries (`voice_speak`).
- **Zero Heavy Dependencies**: Pure Python standard library (`urllib.request`, `winsound` on Windows) + `mcp>=1.0.0,<2`. No ffmpeg, no Pygame, no heavy C libraries. **Exception, opt-in only**: the `sherpa` provider lazily imports sherpa-onnx inside `local.py` — absent engine/pack is an honest error, the core never hard-requires it.
- **Standalone with HUD Synergy**: Plays directly through OS audio when standalone. If Dumbo desktop overlay is running (`127.0.0.1:12480`), optionally routes through Dumbo's Veadio HUD for synchronized word highlighting.
- **Local Configuration**: Stored at the host root (`<host>/voice.json`, default `~/.agents/voice.json`) next to `mcp.json`/`secrets.json` — resolved via `agents-workspace`, `AGENTS_VOICE_CONFIG` overrides. The transient speech spool lives under `<host>/run/voice_inbox/` (`AGENTS_VOICE_INBOX` overrides).

## Commands
- Test status: `python -m agents_voice status`
- Configure: `python -m agents_voice config --mode inbox --hotkey alt+v --chime true`
- Play latest message: `python -m agents_voice play`
- Run global hotkey daemon: `python -m agents_voice listen`
- Speak phrase: `python -m agents_voice speak "Voice output ready"`
- Test audio: `python -m agents_voice test`
- Stop playback: `python -m agents_voice stop`
- Start FastMCP: `python -m agents_voice serve`
- Local lane: `agents-voice models fetch tts-melo` then `agents-voice speak --provider sherpa "text"` (in-process sherpa-onnx OfflineTts; `local`/`kokoro` provider names mean an OpenAI-compatible HTTP server on localhost — different thing)
- Voice clones: `agents-voice models fetch tts-zipvoice vocoder lexicon-en`, then `agents-voice voicepack add <name> <ref.wav> --text "<exact transcript>"`, then `agents-voice speak --provider sherpa --model tts-zipvoice --voice <name> "text"`. A voicepack is prompt.wav + prompt.txt — zero-shot (zipvoice), no training.
- GGML clone lane: `agents-voice models fetch tts-qwentts` (1.3GB Q8_0 GGUFs from Serveurperso/Qwen3-TTS-GGUF), point `AGENTS_QWENTTS_BIN` at a qwentts.cpp build dir (tts-server.exe + qwen-codec.exe + ggml DLLs), then `agents-voice speak --provider qwentts --voice <name> "text"`. `voicepack add` auto-extracts `ref.spk`/`ref.rvq` latents via qwen-codec into the pack dir — one voicepack serves sherpa AND qwentts. The lane spawns a resident `tts-server` sidecar (OpenAI-compat :8881, reused if already running), registers voices server-side from latents, caches repeated lines under `tts-cache/`. Measured on RTX 3060: ~55ms TTFA, ~0.6s synth of 2.2s audio, ~1.1s HTTP e2e, ~10s cold incl. GGUF load. `AGENTS_QWENTTS_URL` overrides the endpoint. No Windows binaries ship upstream — build from source (VS2022 + CUDA toolkit) or vendor prebuilt exes. `--provider llbspeak` is the same lane without HTTP: one resident `llb-speak` worker over eureka's stdin/stdout JSON-line contract (`{"op":"speak"|"voices"|"select"|"clone"}` → header + raw bytes); it scans `voicepacks/` itself, needs no server-side registration, and honors `AGENTS_LLBSPEAK_BIN` (exe path) or `AGENTS_QWENTTS_BIN` (dir). Reference clip should be ~5s of clean single-voice audio; `agents-ears capture` can record it. prompt.txt must match the audio word-for-word — a mismatch degrades the clone silently. Multi-speaker packs need the sid-integer `voice` form.
- Measured (voice-spike `out/e2e_clone.py`): SAPI-Hedda prompt → clone cosine vs prompt 0.596, vs melo baseline 0.09 — the clone carries the prompt voice, not the generic TTS voice. `data_dir`/`espeak-ng-data` is deprecated+ignored on sherpa-onnx >= 2.0 — don't wire it back. `lexicon-en` is REQUIRED: uncovered words tokenize to nothing and generate() returns a silent 0s wav (synthesize_local now raises on <0.25s output).
- TTFS measured (`out/bench_zoe_matrix.py`, CPU, int8, 7-word text): engine load is one-time (cached per pack in `_TTS_CACHE`); warm cost is ~linear in prompt seconds + decoder steps. 10.5s prompt + steps=4: ~7.5s; 4.6s prompt + steps=4: ~3.5s; 4.6s prompt + steps=2: **~2.0s**. Steps=2 showed no measurable clone-similarity loss (flow-matching is stochastic per-call; n=1 embedder sims vary ±0.1). `num_threads` 4→8 made no difference. No cached-prompt-embedding API exists in sherpa-onnx 2.0.4 — the prompt is re-encoded every generate; keep prompt.wav ~4-6s.

## Tools
- `voice_speak(message: str)`: Synthesize speech and store in mailbox (or play directly).
- `voice_play_latest()`: Play the most recent speech message from the mailbox.
- `voice_stop()`: Immediate audio cutoff.
- `voice_status()`: Report readiness, provider, mode, hotkey, and bridge state.
