# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A voice assistant targeting Raspberry Pi 4: mic → cloud STT (GPU Whisper) →
streaming LLM (Ollama, SSE) → local TTS (Piper, Ukrainian) → speaker.
Heavy compute (STT + LLM) runs on a DigitalOcean GPU droplet; the Pi handles
audio I/O, VAD, and Piper TTS only.

## Commands

This project uses [uv](https://docs.astral.sh/uv/) (see `uv.lock`, `requires-python >=3.13`).

```bash
uv sync                           # install core dependencies
uv sync --extra local             # + faster-whisper + ollama (local dev backends)
uv run python -m voice_assistant  # run the assistant (cloud mode by default)

# Full local dev mode — no cloud required (needs Ollama running locally):
USE_LOCAL_LLM=true USE_LOCAL_STT=true uv run python -m voice_assistant
```

Copy `.env.example` to `.env` and configure before running.
There are no tests, linters, or build steps configured.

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
  __main__.py          ← DI wiring; selects backends from config flags
```

**STT / LLM backend selection** (configured via `.env` or environment variables):

| `USE_LOCAL_STT` | `USE_LOCAL_LLM` | STT backend | LLM backend |
|---|---|---|---|
| false (default) | false (default) | CloudWhisperSTT | OllamaHttpLLM |
| true | false | LocalWhisperSTT | OllamaHttpLLM |
| false | true | CloudWhisperSTT | LocalOllamaLLM |
| true | true | LocalWhisperSTT | LocalOllamaLLM |

`CLOUD_URL` and `API_TOKEN` are only required when at least one cloud backend is active.

**Run the gateway** (on DigitalOcean GPU droplet):
```bash
cd gateway && uvicorn app:app --host 127.0.0.1 --port 8080
```
See `docs/DEPLOY_LLM.md` for the full server setup and `docs/RASPBERRY_PI.md` for Pi setup.
