# Roadmap

Phased path to a fast, reliable, memory-efficient Pi 4 voice assistant.
Each phase is shippable on its own.

Legend: ⚡ latency · 🛡 reliability · 🧠 memory · ✨ UX · ✅ done

---

## ✅ Phases 0–3 — Complete

All foundation work is done and lives in the `voice_assistant/` package:

- **Modular architecture** — Strategy + DI; every backend is behind an interface
  and swappable without touching application logic.
- **Config** — `pydantic-settings` / `.env`; no magic numbers in code.
- **VAD** — `WebRtcVad` (webrtcvad) with hangover timer + ambient calibration;
  `RmsVad` as a fallback.
- **Audio recorder** — PyAudio stream opened once and reused across turns.
- **Cloud STT** — `CloudWhisperSTT` → `POST /transcribe` (GPU faster-whisper).
- **Local STT** — `LocalWhisperSTT` → faster-whisper on-device (`[local]` extra).
- **Cloud LLM** — `OllamaHttpLLM` → SSE streaming `POST /chat` to gateway.
- **Local LLM** — `LocalOllamaLLM` → direct Ollama SDK (`[local]` extra).
- **TTS** — `PiperTTS` (offline, Ukrainian); `GttsTTS` (online fallback).
- **Playback** — `PlaybackQueue` (threaded); native CLI per platform (`afplay` /
  `aplay` / `mpg123`); sentence assembler overlaps generation and speech.
- **Backend service** — FastAPI service (`voice_assistant_backend_service`) for the GPU droplet.
- **Structured logging**, `IDLE→LISTENING→THINKING→SPEAKING` state machine.
- **Wi-Fi onboarding (v0.0.2)** — headless setup over a captive portal:
  `wifi_connecting_service/` raises a hotspot when offline, speaks a Ukrainian
  prompt, serves a web form (FastAPI), and connects via NetworkManager. ✨🛡
  See `docs/WIFI_SETUP.md`.

---

## Phase 4 — Reliability & ops (2 days)
- Retries with backoff; SSE reconnect; spoken offline fallback. 🛡
- ✅ `/healthz` checked at startup and logged (gateway down is reported
  distinctly from "no network"). 🛡
- ✅ systemd units for both Pi services (`deploy/*.service`), `Restart=always`,
  `journalctl` logging. 🛡
- ✅ Startup orchestrator (`voice_assistant/startup.py`): boot gate that waits
  for connectivity before starting, greets when ready, and doubles as the
  network-drop recovery path. See `docs/STARTUP.md`. 🛡
- Basic per-stage latency metrics logged for tuning. 🛡⚡

**Done when:** it survives network blips and reboots without manual steps.

---

## Phase 5 — UX: wake word, barge-in (3–4 days)
- **Wake word** with `openWakeWord` so it's not always recording. ✨🧠
- **Barge-in**: VAD interrupts playback when the user starts talking. ✨
- Consider WebSocket transport for continuous duplex audio. ⚡

**Done when:** it behaves like a hands-free assistant, not a push-loop.

---

## Phase 6 — Cloud STT + LLM (2–3 days)
- Stand up the DigitalOcean GPU droplet per `voice_assistant_backend_service/docs/DEPLOY.md`. 🛡
- Switch `USE_LOCAL_STT=false` and `USE_LOCAL_LLM=false` in `.env`. ⚡
- Bind Ollama to localhost; proxy through the gateway; enable TLS. 🛡

**Done when:** the Pi does no heavy compute; first LLM tokens arrive in ~1–2 s.

---

## Phase 7 — Memory & quality (ongoing)
- **History management**: summarize older turns; optional SQLite persistence. 🧠✨
- Benchmark smaller/quantized LLMs and Whisper sizes. ⚡🧠
- End-to-end locale consistency (STT language hint, LLM system prompt, Piper
  voice). ✨

---

## Phase 3 — Incremental TTS + latency tuning (2 days)
- Piper on the Pi behind the `TextToSpeech` interface. ⚡
- **Sentence assembler**: split the token stream on sentence boundaries and feed
  Piper as soon as each sentence completes (Producer/Consumer + playback queue),
  so speech overlaps generation. ⚡✨
- Warm models: `OLLAMA_KEEP_ALIVE`, preloaded Whisper, pre-rendered "thinking"/
  "offline" clips. ⚡🛡

**Done when:** end-of-speech → first spoken word ≈ 2–3 s.

---

## Phase 4 — Reliability & ops (2 days)
- Retries with backoff; SSE reconnect; spoken offline fallback. 🛡
- ✅ `/healthz` checked at startup and logged (gateway down is reported
  distinctly from "no network"). 🛡
- ✅ systemd units for both Pi services (`deploy/*.service`), `Restart=always`,
  `journalctl` logging. 🛡
- ✅ Startup orchestrator (`voice_assistant/startup.py`): boot gate that waits
  for connectivity before starting, greets when ready, and doubles as the
  network-drop recovery path. See `docs/STARTUP.md`. 🛡
- Basic metrics (per-stage latency) logged for tuning. 🛡⚡

**Done when:** it survives network blips and reboots without manual steps.

---

## Phase 5 — UX: wake word, barge-in, state machine (3–4 days)
- Conversation **state machine** (`IDLE → LISTENING → THINKING → SPEAKING`). ✨
- **Wake word** with `openWakeWord` so it's not always recording. ✨🧠
- **Barge-in**: VAD interrupts playback when the user starts talking. ✨
- Consider WebSocket transport if continuous duplex audio is wanted. ⚡

**Done when:** it behaves like a hands-free assistant, not a push-loop.

---

## Phase 6 — Memory & quality (ongoing)
- **History management**: trim conversation to a token/char budget; summarize
  older turns. 🧠⚡
- Optional persistence of history across restarts (SQLite). ✨
- Try smaller/quantized LLMs and Whisper sizes; measure quality vs latency. ⚡🧠
- Reconcile locale handling end to end (STT language, LLM, Piper voice). ✨

---

## Quick reference: target metrics

| Metric | Current (local dev) | Target (Pi + cloud) |
|--------|---------------------|---------------------|
| End-of-speech → first spoken word | ~5–10 s (CPU Whisper) | ~2–3 s (GPU) |
| STT time (per utterance) | ~2–5 s (CPU large-v3) | <1 s (GPU) |
| Pi CPU during a turn | high (Whisper, local dev only) | low (VAD + Piper only) |
| Recovers from network drop | N/A (local) | yes (Phase 4 retries) |
| Conversation memory | bounded (8 k chars) | bounded + SQLite (Phase 7) |
