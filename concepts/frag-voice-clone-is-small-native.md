---
type: belief
id: frag-voice-clone-is-small-native
provenance: 2026-12-14 — qwentts lane: measured four clone stacks on the same RTX 3060
ts: 2026-12-14
---

High-quality voice cloning does not require a heavy stack. The prior
default assumption — real cloning means torch + transformers + CUDA
wheels (~5GB pip) or a docker image (11.8GB qwen3-tts-api, plus the
idle-suicide + futex-deadlock ops burden that made it feel broken) —
was measured wrong on the same GPU:

- sherpa zipvoice (CPU, int8): ~2s warm synth, robotic + hiss ceiling
- faster-qwen3-tts (torch + CUDA graphs): ~500ms TTFA, ~1.3s synth
- qwentts.cpp (GGML C++, Q8_0): **~55ms TTFA, ~626ms synth**, from
  ~100MB of binaries + 1.3GB of weights

The winning artifact shape is a *latent voicepack*: `qwen-codec`
extracts `ref.spk` + `ref.rvq` (~7KB total) once, and a resident
`tts-server` registers them as a named voice over its OpenAI-compat
HTTP surface. One `voicepacks/<name>/` dir now carries prompt.wav +
prompt.txt (sherpa zero-shot) plus the latents (qwentts) — the pack is
engine-agnostic; pick the engine by available hardware.

Ruling: for clone lanes, prefer the native/GGML runtime and a resident
sidecar over in-process heavyweight imports or docker. Keep the sherpa
pack as the zero-dependency CPU floor. Repeat-line synthesis belongs in
`tts-cache/` regardless of engine.

Open questions: Windows binary distribution (upstream ships none —
build-from-source today); whether the 1.7B/voice_design GGUFs deserve
pack entries; per-request sampling params (`temperature`, `seed`) are
still unwired in `synthesize_qwentts`.
