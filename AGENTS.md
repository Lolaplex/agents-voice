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

## Tools
- `voice_speak(message: str)`: Synthesize speech and store in mailbox (or play directly).
- `voice_play_latest()`: Play the most recent speech message from the mailbox.
- `voice_stop()`: Immediate audio cutoff.
- `voice_status()`: Report readiness, provider, mode, hotkey, and bridge state.
