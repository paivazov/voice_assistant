# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A voice assistant targeting Raspberry Pi 4: mic → cloud STT (hosted Whisper) →
streaming LLM (hosted, SSE) → local TTS (Piper, Ukrainian) → speaker.
STT and LLM are reached through a thin gateway on a small always-on droplet,
which forwards to hosted APIs (Groq Whisper, OpenRouter) and holds the provider
keys off the device; the Pi handles audio I/O, VAD, and Piper TTS only.

## Commands

This project uses [uv](https://docs.astral.sh/uv/) (see `uv.lock`, `requires-python >=3.13`).

```bash
uv sync                           # install core dependencies
uv sync --extra local             # + faster-whisper + ollama (local dev backends)
uv sync --extra wifi --extra dev  # + fastapi/uvicorn/jinja2 (Wi-Fi service) + pytest
uv run python -m voice_assistant  # run the assistant (cloud mode by default)

# Full local dev mode — no cloud required (needs Ollama running locally):
USE_LOCAL_LLM=true USE_LOCAL_STT=true uv run python -m voice_assistant

uv run pytest                     # tests: startup gate + Wi-Fi onboarding service
```

Copy `.env.example` to `.env` and configure before running.

## Architecture

### `voice_assistant/` package

```
voice_assistant/
  config.py            ← pydantic-settings, reads .env; all config in one place
  audio/
    vad.py             ← WebRtcVad (webrtcvad) + RmsVad fallback
    recorder.py        ← AudioRecorder: stream opened once, hangover timer
    player.py          ← PlaybackQueue: threaded, native CLI playback per platform
  stt/
    base.py            ← SpeechToText ABC
    cloud.py           ← CloudWhisperSTT: POST /transcribe to gateway
    local.py           ← LocalWhisperSTT: faster-whisper on this machine [local extra]
  llm/
    base.py            ← LLMClient ABC
    ollama_http.py     ← OllamaHttpLLM: SSE streaming POST /chat to gateway
    ollama_local.py    ← LocalOllamaLLM: direct Ollama SDK streaming [local extra]
  tts/
    base.py            ← TextToSpeech ABC
    piper.py           ← PiperTTS (offline, Ukrainian) [pi extra]
    gtts.py            ← GttsTTS (online fallback)
  assistant.py         ← orchestrator, IDLE→LISTENING→THINKING→SPEAKING state machine,
                         sentence assembler for incremental TTS
  startup.py           ← boot gate: block (silently) until online, then greet
  __main__.py          ← DI wiring; selects backends from config flags
```

**Boot sequence.** `startup.preflight()` runs before any backend is built and
blocks while the box is offline, so `wifi_connecting_service` can raise its
hotspot and speak its prompt over the shared speaker without being overspoken;
`startup.greet()` then says "Привіт! Про що поговоримо?" once everything is
loaded. The systemd unit (`deploy/voice-assistant.service`) therefore orders on
`network.target`, **not** `network-online.target` — a box that has never been
onboarded never reaches the latter. See `docs/STARTUP.md`.

**STT / LLM backend selection** (configured via `.env` or environment variables):

| `USE_LOCAL_STT` | `USE_LOCAL_LLM` | STT backend | LLM backend |
|---|---|---|---|
| false (default) | false (default) | CloudWhisperSTT | OllamaHttpLLM |
| true | false | LocalWhisperSTT | OllamaHttpLLM |
| false | true | CloudWhisperSTT | LocalOllamaLLM |
| true | true | LocalWhisperSTT | LocalOllamaLLM |

`CLOUD_URL` and `API_TOKEN` are only required when at least one cloud backend is active.

The cloud backend lives in the separate `voice_assistant_backend_service` project.
It runs no models of its own — it proxies hosted APIs — so it needs no GPU. The
SSE envelope it speaks is Ollama-shaped for historical reasons and is treated as
a fixed contract, which is why `OllamaHttpLLM` keeps its name and why the
provider can change without touching the Pi.
See `docs/RASPBERRY_PI.md` for Pi setup.

### `wifi_connecting_service/` package

Headless Wi-Fi onboarding. A `Supervisor` (`supervisor.py`) monitors
connectivity; when offline it raises a NetworkManager hotspot, speaks a Ukrainian
prompt (reusing the assistant's Piper TTS via `voice.py`), and serves a captive-
portal FastAPI form (`server.py`) where the user enters their Wi-Fi credentials.
The same strategy pattern applies: `network/base.py` defines `NetworkBackend`,
with `nmcli.py` (real, on the Pi) and `mock.py` (laptop dev) implementations
selected by `WIFI_BACKEND`. Config is `WifiSettings` (`WIFI_*` keys, shared
`.env`). Runs as a separate `python -m wifi_connecting_service` process / systemd
unit. See `docs/WIFI_SETUP.md`, and `docs/STARTUP.md` for how the two services
interleave at boot.
