# Voice Assistant

A low-latency, Ukrainian-first voice assistant designed for **Raspberry Pi 4**.
Speak into a microphone — the assistant transcribes your speech, thinks with a
large language model, and replies out loud, sentence by sentence, before it even
finishes generating the full answer.

```
Mic ──► VAD ──► STT ──► LLM (streaming) ──► sentence assembler ──► TTS ──► Speaker
         Pi      cloud       cloud                  Pi               Pi
```

Heavy compute (Whisper transcription + LLM generation) runs on a **DigitalOcean
GPU droplet**. The Pi only handles audio I/O, voice-activity detection, and
local Piper TTS — keeping the Pi CPU load low and end-to-end latency around 2–3 s.

For development on a laptop, both STT and LLM can run fully locally (faster-whisper
+ Ollama) with no cloud required.

A separate **Wi-Fi onboarding service** lets a customer connect a headless box to
their home router from a phone or laptop — no screen or keyboard needed. See
[`docs/WIFI_SETUP.md`](docs/WIFI_SETUP.md).

---

## Demo

Sample console output for one conversation turn (local dev mode):

```
12:34:01 INFO  voice_assistant.audio.recorder: Calibrating ambient noise level (1.0 s)…
12:34:02 INFO  voice_assistant.audio.recorder: Ambient RMS = 42.3
12:34:02 INFO  voice_assistant.audio.recorder: Listening… (speak now)
12:34:05 INFO  voice_assistant.audio.recorder: Recorded 2.85 s of audio.
12:34:05 INFO  voice_assistant.stt.local: Transcribing locally: audio.wav (45.2 KB)
12:34:07 INFO  voice_assistant.stt.local: Transcription (lang=uk, p=0.99): 'Розкажи мені про чорні діри'
12:34:07 INFO  voice_assistant.assistant: User: Розкажи мені про чорні діри
12:34:07 INFO  voice_assistant.llm.ollama_local: Streaming local LLM response (3 messages in context)…
12:34:09 DEBUG voice_assistant.assistant: TTS sentence 0 enqueued: 'Чорна діра — це область простору-часу...'
12:34:09 DEBUG voice_assistant.assistant: TTS sentence 1 enqueued: 'Гравітація там настільки сильна...'
12:34:11 INFO  voice_assistant.llm.ollama_local: Local LLM stream finished (142 tokens).
12:34:11 DEBUG voice_assistant.assistant: TTS sentence 2 enqueued: 'Вони утворюються після вибуху наднових зір.'
12:34:11 INFO  voice_assistant.assistant: Assistant [312 chars]: Чорна діра — це область простору-часу...
```

---

## Requirements

| Component | macOS (dev) | Raspberry Pi 4 | DigitalOcean GPU |
|---|---|---|---|
| Python | ≥ 3.13 | ≥ 3.13 | ≥ 3.13 |
| [uv](https://docs.astral.sh/uv/) | ✓ | ✓ | — |
| Ollama | ✓ (local dev) | — | ✓ (server) |
| faster-whisper | optional (local dev) | — | ✓ (server) |
| Piper TTS | — | ✓ | — |
| PortAudio | brew install | apt install | — |

---

## Installation

### macOS (development)

```bash
# 1. Install system dependencies
brew install portaudio

# 2. Install uv (fast Python package manager)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3. Clone and install
git clone <repo-url> voice_assistant && cd voice_assistant
uv sync                    # core deps
uv sync --extra local      # + faster-whisper + ollama (for local dev mode)

# 4. Install and pull a model via Ollama
# Download from https://ollama.com/download
ollama pull aya-expanse:8b

# 5. Configure
cp .env.example .env
# Edit .env — set USE_LOCAL_LLM=true and USE_LOCAL_STT=true for local dev
```

### Raspberry Pi 4 (production)

```bash
# 1. System dependencies
sudo apt update && sudo apt install -y \
    python3 python3-venv portaudio19-dev ffmpeg \
    libsndfile1 mpg123 git

# 2. uv
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3. Clone and install
git clone <repo-url> voice_assistant && cd voice_assistant
uv sync                  # core deps only (no faster-whisper / ollama on Pi)
uv sync --extra pi       # + piper-tts (optional, for offline TTS)

# 4. Download a Ukrainian Piper voice
mkdir -p voices && cd voices
# Browse: https://huggingface.co/rhasspy/piper-voices (uk/uk_UA/*)
# Download the .onnx and .onnx.json files, e.g.:
#   uk_UA-ukrainian_tts-medium.onnx
#   uk_UA-ukrainian_tts-medium.onnx.json
cd ..

# 5. Configure
cp .env.example .env
# Edit .env — set CLOUD_URL, API_TOKEN, PIPER_MODEL
```

### Cloud backend (DigitalOcean GPU droplet)

The backend service lives in the separate
[`voice_assistant_backend_service`](../voice_assistant_backend_service) project.
See its `docs/DEPLOY.md` for the full setup: Ollama, faster-whisper, FastAPI,
TLS via Caddy, and systemd units.

---

## Configuration

Copy `.env.example` to `.env` and fill in the values relevant to your mode.

### Full local mode (macOS / dev laptop — no cloud)

```ini
USE_LOCAL_LLM=true
USE_LOCAL_STT=true
LLM_MODEL=aya-expanse:8b
WHISPER_MODEL=base        # use tiny/base on CPU; large-v3 needs a GPU
WHISPER_DEVICE=cpu
WHISPER_COMPUTE=int8
LOCALE=uk
```

### Cloud mode (Raspberry Pi)

```ini
CLOUD_URL=https://voice.example.com
API_TOKEN=your-long-random-token
LOCALE=uk
PIPER_MODEL=voices/uk_UA-ukrainian_tts-medium.onnx
VAD_AGGRESSIVENESS=2
```

### All settings

| Variable | Default | Description |
|---|---|---|
| `CLOUD_URL` | _(empty)_ | Base URL of the cloud gateway |
| `API_TOKEN` | _(empty)_ | Bearer token for the cloud gateway |
| `LOCALE` | `uk` | BCP-47 language tag for STT + TTS |
| `LLM_MODEL` | `aya-expanse:8b` | Ollama model name |
| `USE_LOCAL_LLM` | `false` | Use local Ollama instead of cloud |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local Ollama URL |
| `USE_LOCAL_STT` | `false` | Use local Whisper instead of cloud |
| `WHISPER_MODEL` | `large-v3` | faster-whisper model size |
| `WHISPER_DEVICE` | `cpu` | `cpu` or `cuda` |
| `WHISPER_COMPUTE` | `int8` | Quantisation (`int8`, `int8_float16`, `float16`) |
| `PIPER_MODEL` | _(empty)_ | Path to `.onnx` Piper voice model |
| `VAD_AGGRESSIVENESS` | `2` | WebRTC VAD aggressiveness 0–3 |
| `SILENCE_HANGOVER_MS` | `700` | Non-speech ms before utterance ends |
| `MAX_UTTERANCE_S` | `15` | Hard cap on utterance length |
| `HISTORY_MAX_CHARS` | `8000` | Conversation history budget (chars) |
| `STARTUP_GREETING` | `Привіт! Про що поговоримо?` | Spoken when the assistant is ready; empty = silent |
| `STARTUP_WAIT_FOR_NETWORK` | `true` | Block at boot until the box is online |
| `STARTUP_NETWORK_TIMEOUT_S` | `0` | Give up waiting after N s (`0` = never) |
| `STARTUP_PROBE_INTERVAL_S` | `5` | Seconds between connectivity probes |

---

## Running

```bash
# Cloud mode (Pi — needs CLOUD_URL + API_TOKEN in .env)
uv run python -m voice_assistant

# Full local dev mode (no cloud)
USE_LOCAL_LLM=true USE_LOCAL_STT=true uv run python -m voice_assistant

# Or set flags in .env and just run:
uv run python -m voice_assistant
```

Press **Ctrl-C** to stop.

### Backend selection

`CLOUD_URL` / `API_TOKEN` are only needed when at least one cloud backend is active:

| `USE_LOCAL_STT` | `USE_LOCAL_LLM` | STT | LLM |
|---|---|---|---|
| false | false | CloudWhisperSTT | OllamaHttpLLM |
| **true** | false | LocalWhisperSTT | OllamaHttpLLM |
| false | **true** | CloudWhisperSTT | LocalOllamaLLM |
| **true** | **true** | LocalWhisperSTT | LocalOllamaLLM ← dev mode |

---

## Autostart on Raspberry Pi

Both systemd units ship in `deploy/`:

```bash
cd /home/pi/voice_assistant
sudo cp deploy/voice-assistant.service deploy/wifi-connecting-service.service \
        /etc/systemd/system/

# The units ship with User=pi and /home/pi/voice_assistant paths — fix them if
# your checkout lives elsewhere:
sudo sed -i 's#/home/pi/voice_assistant#'"$PWD"'#g' \
    /etc/systemd/system/voice-assistant.service \
    /etc/systemd/system/wifi-connecting-service.service
sudo sed -i "s/^User=pi$/User=$USER/" /etc/systemd/system/voice-assistant.service

# Audio runs through the user session's PipeWire, which must exist at boot
# with nobody logged in:
sudo loginctl enable-linger "$USER"

sudo systemctl daemon-reload
sudo systemctl enable --now wifi-connecting-service voice-assistant
journalctl -u voice-assistant -u wifi-connecting-service -f   # live logs
```

On boot the assistant runs a **startup gate**: it waits silently until the box
is online — letting the Wi-Fi onboarding service raise its hotspot and talk the
user through setup over the same speaker — then speaks
*"Привіт! Про що поговоримо?"* and starts listening.

Because of that gate the unit orders on `network.target`, **not** the usual
`network-online.target` (a box that has never been onboarded never reaches it).
Full sequence, config keys, and log samples:
[`docs/STARTUP.md`](docs/STARTUP.md).

---

## Wi-Fi onboarding (headless setup)

If the box boots without internet, the **Wi-Fi onboarding service** raises its
own hotspot, speaks a Ukrainian prompt, and serves a captive-portal web form so
the user can join their home network from a phone — then it tears the hotspot
down and the assistant starts. It runs in the same virtualenv:

```bash
uv sync --extra wifi --extra pi        # fastapi/uvicorn/jinja2 + Piper
# UI preview on a laptop (no Pi hardware needed):
WIFI_BACKEND=mock WIFI_SERVER_PORT=8080 \
  uv run python -m wifi_connecting_service --server-only   # → http://127.0.0.1:8080
```

Full install (systemd unit + captive-portal DNS drop-in) is in
[`docs/WIFI_SETUP.md`](docs/WIFI_SETUP.md).

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `CLOUD_URL is not set` on startup | Add `CLOUD_URL=…` to `.env`, or set `USE_LOCAL_LLM=true USE_LOCAL_STT=true` |
| Recording never stops | Raise `VAD_AGGRESSIVENESS` (try 3); lower `SILENCE_HANGOVER_MS` |
| Recording ends immediately | Lower `VAD_AGGRESSIVENESS` (try 1); raise `SILENCE_HANGOVER_MS` |
| Whisper very slow on CPU | Use `WHISPER_MODEL=tiny` or `base`; or use the cloud backend |
| `No module named 'AppKit'` | Outdated `audioplayer` fallback — use `afplay` (macOS, built-in) |
| `portaudio` not found | `brew install portaudio` (macOS) / `sudo apt install portaudio19-dev` (Pi) |
| 401 from cloud | `API_TOKEN` mismatch — verify it matches the server's `API_TOKEN` |
| Choppy / no speech output | On Linux, ensure `mpg123` (`sudo apt install mpg123`) or `ffmpeg` is installed |
| Long pause before first word | SSE streaming is working but TTS is slow — try a lighter Piper voice (`-medium`) |
| No greeting, log says "still offline" | The boot gate is waiting for the Wi-Fi service — see [`docs/STARTUP.md`](docs/STARTUP.md) |

---

## Project structure

```
voice_assistant/        ← Python package (the assistant client)
  config.py             ← all settings via pydantic-settings / .env
  audio/
    vad.py              ← voice-activity detection (WebRTC + RMS fallback)
    recorder.py         ← mic capture, single stream, VAD-gated
    player.py           ← threaded playback queue, native CLI per platform
  stt/
    base.py             ← SpeechToText ABC
    cloud.py            ← CloudWhisperSTT (POST /transcribe)
    local.py            ← LocalWhisperSTT (faster-whisper, [local] extra)
  llm/
    base.py             ← LLMClient ABC
    ollama_http.py      ← OllamaHttpLLM (SSE /chat via gateway)
    ollama_local.py     ← LocalOllamaLLM (ollama SDK, [local] extra)
  tts/
    base.py             ← TextToSpeech ABC
    piper.py            ← PiperTTS (offline, [pi] extra)
    gtts.py             ← GttsTTS (online fallback)
  assistant.py          ← orchestrator: state machine + sentence assembler
  startup.py            ← boot gate: wait for network, then greet
  __main__.py           ← dependency wiring, entrypoint

wifi_connecting_service/  ← Wi-Fi onboarding service (captive portal)
  supervisor.py         ← connectivity monitor + onboarding lifecycle
  server.py             ← FastAPI app + captive-portal routes
  network/              ← NetworkBackend ABC; nmcli (Pi) + mock (dev)
  templates/, static/   ← the web form
  __main__.py           ← entrypoint (--server-only for UI dev)

deploy/
  voice-assistant.service         ← systemd unit for the assistant
  wifi-connecting-service.service ← systemd unit for the onboarding service
  nm-dnsmasq-redirect.conf        ← captive-portal DNS-hijack drop-in

docs/
  ARCHITECTURE.md       ← deep-dive for contributors
  RASPBERRY_PI.md       ← Pi 4 setup guide
  STARTUP.md            ← boot sequence: network gate + greeting
  CONNECTING_TO_PI.md   ← SSH access to the sandbox Pi
  WIFI_SETUP.md         ← Wi-Fi onboarding service guide
  ROADMAP.md            ← phased development plan
  IMPROVEMENT_PLAN.md   ← design decisions and patterns
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for a full engineering walkthrough.