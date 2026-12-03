# Architecture Guide

A deep-dive into the Voice Assistant codebase for contributors and engineers.
After reading this you should be able to navigate every module, understand
why each design decision was made, and know exactly where to add or change things.

---

## Table of contents

1. [System overview](#1-system-overview)
2. [Repository layout](#2-repository-layout)
3. [Design principles](#3-design-principles)
4. [Data flow — one conversation turn](#4-data-flow--one-conversation-turn)
5. [Module reference](#5-module-reference)
   - [config.py](#51-configpy)
   - [audio/vad.py](#52-audiovadpy)
   - [audio/recorder.py](#53-audiorecorderpy)
   - [audio/player.py](#54-audioplayerpy)
   - [stt/](#55-stt)
   - [llm/](#56-llm)
   - [tts/](#57-tts)
   - [assistant.py](#58-assistantpy)
   - [startup.py](#59-startuppy)
   - [\_\_main\_\_.py](#510-__main__py)
6. [Configuration reference](#6-configuration-reference)
7. [Backend matrix](#7-backend-matrix)
8. [Adding a new backend](#8-adding-a-new-backend)
9. [Latency budget](#9-latency-budget)
10. [Known limitations & future work](#10-known-limitations--future-work)

---

## 1. System overview

```
┌──────────────────────────── Raspberry Pi 4 ────────────────────────────────┐
│                                                                             │
│  Mic ──► AudioRecorder (VAD) ──► audio.wav                                 │
│                                       │                                     │
│                              CloudClient (httpx)                            │
│                               POST /transcribe ──────────────────────────► │
│                               POST /chat (SSE) ◄─────── token stream ───   │
│                                       │                                     │
│              sentence assembler ◄─────┘  (splits on  .  ?  !  …)           │
│                      │                                                      │
│              PiperTTS (local) ──► PlaybackQueue ──► Speaker                 │
└─────────────────────────────────────────────────────────────────────────────┘
                         │ HTTPS + bearer token
                         ▼
┌──────────────── DigitalOcean GPU droplet ──────────────────────────────────┐
│  voice_assistant_backend_service  (separate project)                       │
│    POST /transcribe ──► faster-whisper (GPU, large-v3, int8_float16)       │
│    POST /chat       ──► Ollama /api/chat (stream=true)  aya-expanse:8b     │
│    GET  /healthz    ──► {"ok": true, ...}                                  │
└─────────────────────────────────────────────────────────────────────────────┘
```

**Why this split:**

- `large-v3` Whisper and an 8B LLM are minutes-per-turn on a Pi 4 CPU.
- Piper TTS runs in ~200 ms per sentence on the Pi CPU and is fully offline.
- Offloading STT+LLM to a GPU cuts end-to-end latency from 10+ s to ~2–3 s
  while keeping TTS local (no network round-trip per sentence, incremental speech).

**Development mode** — both STT and LLM run locally via `faster-whisper` and
the `ollama` SDK.  No cloud needed.  Toggle with `USE_LOCAL_STT=true` and
`USE_LOCAL_LLM=true` in `.env`.

The cloud backend (`voice_assistant_backend_service`) is a separate project.
See its `docs/ARCHITECTURE.md` for the server-side deep-dive.

---

## 2. Repository layout

```
voice_assistant/          ← installable Python package (the Pi client)
│
├── config.py             ← Settings singleton, pydantic-settings
│
├── audio/
│   ├── vad.py            ← VADBase ABC + WebRtcVad + RmsVad
│   ├── recorder.py       ← AudioRecorder (PyAudio stream, VAD-gated)
│   └── player.py         ← PlaybackQueue (daemon thread, native CLI playback)
│
├── stt/
│   ├── base.py           ← SpeechToText ABC
│   ├── cloud.py          ← CloudWhisperSTT  → POST /transcribe
│   └── local.py          ← LocalWhisperSTT  → faster-whisper on device
│
├── llm/
│   ├── base.py           ← LLMClient ABC
│   ├── ollama_http.py    ← OllamaHttpLLM    → SSE POST /chat
│   └── ollama_local.py   ← LocalOllamaLLM   → ollama SDK streaming
│
├── tts/
│   ├── base.py           ← TextToSpeech ABC (+ output_ext property)
│   ├── piper.py          ← PiperTTS   → piper-tts Python API → .wav
│   └── gtts.py           ← GttsTTS    → gTTS → .mp3  (online fallback)
│
├── assistant.py          ← Assistant, ConversationState, State, sentence assembler
├── startup.py            ← boot gate: wait for connectivity, then greet (§5.9)
└── __main__.py           ← DI wiring; program entry point

wifi_connecting_service/  ← separate process: headless Wi-Fi onboarding (§5.11)
├── supervisor.py         ← Supervisor: connectivity monitor + lifecycle
├── server.py             ← FastAPI captive-portal app
├── network/              ← NetworkBackend ABC + nmcli / mock backends
├── voice.py              ← speak() — reuses voice_assistant TTS + PlaybackQueue
├── templates/, static/   ← the web form
└── __main__.py           ← entry point (--server-only for UI dev)

deploy/
├── voice-assistant.service         ← systemd unit for the assistant
├── wifi-connecting-service.service ← systemd unit for onboarding
└── nm-dnsmasq-redirect.conf        ← captive-portal DNS-hijack drop-in

docs/
├── ARCHITECTURE.md       ← this file (client-side)
├── RASPBERRY_PI.md       ← Pi 4 setup
├── STARTUP.md            ← boot sequence: network gate + greeting
├── WIFI_SETUP.md         ← Wi-Fi onboarding service
├── ROADMAP.md
└── IMPROVEMENT_PLAN.md

voice_assistant_backend_service/   ← separate project (GPU droplet)
  app.py                           ← FastAPI: /transcribe, /chat (SSE), /healthz
  docs/ARCHITECTURE.md             ← server-side architecture
  docs/DEPLOY.md                   ← GPU droplet setup guide
```

---

## 3. Design principles

### Strategy pattern — swappable backends

Every heavyweight backend is defined by a small ABC in a `base.py` file.
Concrete implementations live in sibling files and are wired together only in
`__main__.py`.  Nothing in `assistant.py` or the audio layer knows which
concrete backend is in use.

```
SpeechToText  (stt/base.py)      ← CloudWhisperSTT | LocalWhisperSTT
LLMClient     (llm/base.py)      ← OllamaHttpLLM   | LocalOllamaLLM
TextToSpeech  (tts/base.py)      ← PiperTTS         | GttsTTS
VADBase       (audio/vad.py)     ← WebRtcVad        | RmsVad
```

**Effect:** swapping a backend means changing one line in `__main__.py` (or a
config flag) — no changes anywhere else.

### Dependency injection

`__main__.py` is the **composition root** — the only place that imports concrete
classes and instantiates them.  Everything else receives its dependencies through
constructor parameters.  This makes each module independently testable with mock
objects.

### Producer / Consumer — incremental TTS

The LLM token stream and TTS + playback run in two concurrent logical stages:

```
Main thread:  LLM tokens ──► sentence assembler ──► tts.synthesize() ──► player.enqueue()
Player thread:                                                            ──► afplay / aplay
```

The `PlaybackQueue` worker thread plays audio files as soon as they appear in
the queue.  The main thread keeps generating and synthesising the next sentence
in parallel.  The user hears sentence 1 while sentence 2 is still being
generated — this is the primary source of low perceived latency.

### State machine

`assistant.py` tracks an `IDLE → LISTENING → THINKING → SPEAKING → IDLE`
cycle via a `State` enum.  Currently the state is used for logging and
provides a clean extension point for wake-word detection (enter `LISTENING`
only after a trigger word) and barge-in (interrupt `SPEAKING` when VAD fires).

### Bounded conversation history

`ConversationState` keeps an ordered list of `{"role": …, "content": …}` dicts.
After every message is added, `_trim()` removes the oldest entry until the total
character count is within `settings.history_max_chars`.  This bounds the prompt
size — and therefore LLM latency — regardless of how long the session runs.

### Boot gate — coordination without IPC

Two processes share one speaker: the assistant and `wifi_connecting_service`.
Rather than a lock file or a socket, each reads the same connectivity signal and
speaks only in its own window — the Wi-Fi service while offline, the assistant
once online. `startup.preflight()` (§5.9) is the assistant's half: it blocks,
silently, until the box is usable. See [`STARTUP.md`](STARTUP.md).

### Single settings singleton

`config.py` exposes one `settings` object (a `pydantic-settings` `BaseSettings`
instance) that is imported by every module that needs configuration.  All values
come from environment variables or `.env` — no magic numbers in code.

---

## 4. Data flow — one conversation turn

```
                         ┌──────── one turn ────────────────────────────────┐

  AudioRecorder          │  1. Discard pre-speech frames (silence)
  .record_once()         │  2. Detect voice onset via VAD
                         │  3. Record until hangover timer expires
                         │  4. Write audio.wav
                         └──────────────────────────────────────────────────┘
                                           │ audio.wav
                         ┌─────────────────▼────────────────────────────────┐
  SpeechToText           │  CloudWhisperSTT: POST /transcribe  (multipart)  │
  .transcribe()          │  LocalWhisperSTT: faster-whisper local            │
                         │  → returns text string                            │
                         └──────────────────────────────────────────────────┘
                                           │ user text
                         ┌─────────────────▼────────────────────────────────┐
  ConversationState      │  messages.append({"role":"user","content":…})    │
  .add()                 │  _trim() if total chars > history_max_chars       │
                         └──────────────────────────────────────────────────┘
                                           │ messages[]
                         ┌─────────────────▼────────────────────────────────┐
  LLMClient              │  OllamaHttpLLM:   SSE POST /chat (stream)        │
  .chat_stream()         │  LocalOllamaLLM:  ollama.Client.chat(stream=True) │
                         │  → yields tokens one by one                       │
                         └────────────┬─────────────────────────────────────┘
                                      │ token stream
                         ┌────────────▼─────────────────────────────────────┐
  sentence assembler     │  buffer += token                                  │
  _flush_sentences()     │  split on r"(?<=[.?!…])\s+"                      │
                         │  for each complete sentence → synthesise + enqueue│
                         └────────────┬─────────────────────────────────────┘
                                      │ sentence string
                         ┌────────────▼─────────────────────────────────────┐
  TextToSpeech           │  PiperTTS:  piper-tts API → /tmp/…_0.wav        │
  .synthesize()          │  GttsTTS:   gTTS → /tmp/…_0.mp3                 │
                         └────────────┬─────────────────────────────────────┘
                                      │ audio file path
                         ┌────────────▼─────────────────────────────────────┐
  PlaybackQueue          │  player thread: afplay / aplay / mpg123 / ffplay │
  (background thread)    │  blocks until file finishes, then dequeues next   │
                         └──────────────────────────────────────────────────┘

  After LLM stream ends: player.drain() — wait for all audio to finish
  Then: return to LISTENING state
```

---

## 5. Module reference

### 5.1 `config.py`

**Purpose:** single source of truth for all runtime configuration.

```python
from voice_assistant.config import settings
print(settings.llm_model)      # "aya-expanse:8b"
print(settings.use_local_llm)  # False
```

`Settings` extends `pydantic_settings.BaseSettings`.  Pydantic reads values in
this priority order:

1. Environment variables (e.g. `export USE_LOCAL_LLM=true`)
2. `.env` file in the current working directory
3. Field defaults

All settings are documented with `Field(description=…)`.  Run
`python -c "from voice_assistant.config import Settings; help(Settings)"` to see
them inline.

**Singleton:** the module-level `settings = Settings()` is imported by
everything else.  Never instantiate `Settings()` yourself — always import
`settings` from this module.

---

### 5.2 `audio/vad.py`

**Purpose:** decide frame-by-frame whether audio contains speech.

| Class | Backed by | When to use |
|---|---|---|
| `WebRtcVad` | `webrtcvad` C extension | default; fast, negligible CPU |
| `RmsVad` | NumPy RMS threshold | fallback when webrtcvad can't build |

**Frame size constraint:** `webrtcvad` requires exactly 10, 20, or 30 ms frames
of 16-bit signed PCM at 8/16/32/48 kHz.  The default chunk of 480 samples at
16 kHz = 30 ms — this is validated at `AudioRecorder` construction time.

**Python 3.14 compatibility:** `webrtcvad` imports `pkg_resources` at module
level only to read its version string.  `pkg_resources` was removed from Python
3.14's default install.  `WebRtcVad.__init__` injects a minimal stub module so
the C extension loads without requiring `setuptools`.

**Interface:**

```python
class VADBase(abc.ABC):
    def is_speech(self, frame: bytes, sample_rate: int) -> bool: ...
```

---

### 5.3 `audio/recorder.py`

**Purpose:** capture microphone audio and produce one WAV file per utterance.

**Key design decisions:**

- **Stream opened once** in `__init__`, closed in `close()` / `__exit__`.
  Avoids ~100 ms of PortAudio init overhead on every turn.
- **Ambient calibration** on startup: records ~1 s of silence and logs the
  RMS floor.  Useful for diagnosing mic gain issues.
- **Hangover timer:** after speech stops, the recorder keeps buffering for
  `silence_hangover_ms` before ending the utterance.  This prevents the
  recording from cutting off mid-sentence between words.
- **Pre-speech frames discarded:** frames before voice onset are dropped,
  keeping the WAV file short and making Whisper faster.

```python
recorder = AudioRecorder(vad, filename="audio.wav")
path = recorder.record_once()   # blocks until utterance complete
recorder.close()                # or use as context manager
```

---

### 5.4 `audio/player.py`

**Purpose:** play synthesised audio files without blocking the main thread.

**Architecture:** a single daemon thread dequeues file paths from a
`queue.Queue` and plays them one at a time.  The main thread enqueues new
files while the worker plays the current one — this is what makes sentence 1
audible while sentence 2 is still being generated.

**Playback backend selection (per platform):**

| Platform | WAV | MP3 / other |
|---|---|---|
| macOS | `afplay` (built-in) | `afplay` (built-in) |
| Linux | `aplay` (ALSA) | `mpg123` → `ffplay` → warn |
| Windows | `wmplayer` | `wmplayer` |
| Fallback | `audioplayer` package | `audioplayer` package |

`audioplayer` is a last resort — it requires platform-specific Python bindings
(`AppKit` on macOS) that are not in the default venv.  The native CLI tools
need no Python deps at all.

**API:**

```python
player = PlaybackQueue()
player.enqueue("/tmp/sentence_0.wav")   # non-blocking
player.drain()                          # block until queue is empty
player.stop()                           # send shutdown sentinel to worker
```

---

### 5.5 `stt/`

**`stt/base.py` — interface:**

```python
class SpeechToText(abc.ABC):
    def transcribe(self, audio_path: str) -> str: ...
```

**`stt/cloud.py` — `CloudWhisperSTT`**

POSTs the WAV file to `{CLOUD_URL}/transcribe` as a multipart upload.
The gateway runs `faster-whisper` on a GPU and returns:

```json
{"text": "Розкажи мені…", "lang": "uk"}
```

The shared `httpx.Client` (created in `__main__.py`) provides keep-alive and
the bearer token header so there is no TLS handshake overhead per request.

**`stt/local.py` — `LocalWhisperSTT`**

Loads `faster_whisper.WhisperModel` once at construction.  Accepts
`WHISPER_MODEL`, `WHISPER_DEVICE`, `WHISPER_COMPUTE` from config.
Good models for CPU development:

| Model | Size | CPU speed | Quality |
|---|---|---|---|
| `tiny` | 75 MB | ~0.5 s | low |
| `base` | 142 MB | ~1 s | OK |
| `medium` | 1.5 GB | ~5 s | good |
| `large-v3` | 3 GB | ~10–20 s | best |

---

### 5.6 `llm/`

**`llm/base.py` — interface:**

```python
class LLMClient(abc.ABC):
    def chat_stream(self, messages: list[dict]) -> Iterator[str]: ...
```

Both implementations yield tokens one at a time so the sentence assembler
can start TTS as soon as the first sentence is complete.

**`llm/ollama_http.py` — `OllamaHttpLLM`**

Streams from `{CLOUD_URL}/chat` over SSE.  The gateway wraps Ollama's
NDJSON output as `data: {json}\n\n` lines.  The client parses each line:

```python
for raw_line in response.iter_lines():
    if raw_line.startswith("data: "):
        obj = json.loads(raw_line[6:])
        token = obj.get("message", {}).get("content", "")
        if token:
            yield token
        if obj.get("done"):
            break
```

The read timeout is `None` (no timeout) because LLM generation can take many
seconds for long replies.  The connection timeout is 10 s.

**`llm/ollama_local.py` — `LocalOllamaLLM`**

Uses `ollama.Client(host=OLLAMA_BASE_URL).chat(stream=True)`.  The SDK
returns typed `ChatResponse` objects; content is accessed via
`chunk.message.content` (with a dict fallback for older SDK versions).

The `ollama` package is imported lazily inside `__init__` so importing
`LocalOllamaLLM` without `ollama` installed does not fail — only
instantiation raises `ImportError` with a helpful message.

---

### 5.7 `tts/`

**`tts/base.py` — interface:**

```python
class TextToSpeech(abc.ABC):
    @property
    def output_ext(self) -> str: ...       # ".wav" or ".mp3"
    def synthesize(self, text: str, output_path: str) -> str: ...
```

`output_ext` is used by the sentence assembler to name temp files correctly
before handing them to `PlaybackQueue`.

**`tts/piper.py` — `PiperTTS`**

Uses the `piper-tts` Python package API:

```python
from piper.voice import PiperVoice
voice = PiperVoice.load("model.onnx", config_path="model.onnx.json")
with wave.open(output_path, "wb") as wav:
    voice.synthesize(text, wav)
```

The voice is loaded once at construction.  Synthesis of a typical sentence
takes ~200 ms on a Pi 4 CPU with a `medium`-quality Ukrainian voice.

Requires the voice model (`.onnx` + `.onnx.json`) downloaded from
[huggingface.co/rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices)
and `PIPER_MODEL=voices/<name>.onnx` set in `.env`.

**`tts/gtts.py` — `GttsTTS`**

Calls Google's TTS API via the `gtts` package.  Produces `.mp3` files.
Requires internet.  Used as a fallback when `PIPER_MODEL` is not set.

---

### 5.8 `assistant.py`

The orchestrator.  Owns the main loop, the state machine, the sentence
assembler, and the conversation history.

**`State` enum:**

```python
class State(Enum):
    IDLE      = auto()
    LISTENING = auto()
    THINKING  = auto()
    SPEAKING  = auto()
```

State transitions are logged at DEBUG level.  The state provides hooks for
future features: wake-word (only enter LISTENING after trigger) and
barge-in (interrupt SPEAKING when VAD fires during playback).

**`ConversationState`:**

A plain list of `{"role": str, "content": str}` dicts, trimmed by character
count.  The trim strategy removes the single oldest message until the total
is within budget.  This means very long assistant replies can knock out older
user turns, but the most recent exchange is always preserved.

**Sentence assembler — `_flush_sentences()`:**

```python
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.?!…])\s+")
```

This splits *after* a sentence-ending punctuation mark that is followed by
whitespace.  The last fragment (incomplete sentence, no trailing space yet)
stays in the buffer.  At stream end, the remaining buffer is flushed
unconditionally.

Example with a token stream:
```
"Добрий " + "день! " → buffer="Добрий день! " → split → enqueue "Добрий день!"
"Це " + "тест."     → buffer="Це тест."       → no whitespace after "." yet
Next token " Чудово" → buffer="Це тест. Чудово" → split → enqueue "Це тест."
Stream ends          → flush remaining "Чудово"
```

**`_synthesise_and_enqueue()`:**

Writes each sentence to `/tmp/voice_assistant_tts_{N}{ext}`.  The `counter`
argument is a single-element `list[int]` (mutable integer) so it can be
incremented across calls without a class.

---

### 5.9 `startup.py`

The **boot gate** — everything between "the box gets power" and "the box is
listening". Full narrative in [`STARTUP.md`](STARTUP.md); this is the code map.

| Function | Role |
|---|---|
| `needs_network()` | False only when STT *and* LLM are both local |
| `gateway_endpoint()` | `CLOUD_URL` → `Endpoint(host, port)`; None if unset/malformed |
| `tcp_reachable(ep, timeout)` | Raw TCP probe of the gateway |
| `nm_connectivity()` | `nmcli -t -f CONNECTIVITY general == full`; None when nmcli can't answer |
| `is_online()` | True if the gateway answers **or** NetworkManager says `full` |
| `wait_for_network(probe)` | Blocks (silently) until online; `probe` injectable for tests |
| `report_gateway_health()` | `GET /healthz`, **log only** — never blocks boot |
| `preflight(probe)` | `wait_for_network()` then `report_gateway_health()` |
| `greet(tts, player, text)` | Speaks `STARTUP_GREETING`; swallows every failure |

**Why two connectivity signals.** The gateway's TCP port answering is
definitive — it is the only host the assistant needs — and it keeps a
LAN-hosted gateway working on a network with no internet uplink, where
NetworkManager reports `limited`. Falling back to NetworkManager's own verdict
uses the *exact* check `wifi_connecting_service/network/nmcli.py` makes, so the
two processes can never disagree about "online".

**Why the gate is silent.** While it waits, `wifi_connecting_service` owns the
speaker: hotspot up, Ukrainian prompt playing, captive portal served. A
"hello, I'm booting" over the top of that is noise. The greeting means *usable*,
not *powered* — which is also why it is spoken after the recorder exists, not
before.

**Why it runs before the composition root builds anything.** A box waiting for
onboarding holds no PyAudio stream and no Piper model in RAM — this matters on
a Pi 3 with ~900 MB.

**Coordination without IPC.** No lock file, no socket, no shared state between
the two units. They agree because they read the same signal, and their speech
windows are complementary.

---

### 5.10 `__main__.py`

The **composition root** — the only file that imports concrete backend classes.

Startup sequence:

1. `_setup_logging()` — configure `logging.basicConfig`.
2. `_check_config()` — validate that cloud credentials exist if any cloud
   backend is selected; exit 1 if not.
3. `startup.preflight()` — **blocks while the box is offline** (§5.9), then logs
   gateway health. A `KeyboardInterrupt` here exits 0 rather than tracebacking.
4. Build `httpx.Client` only when at least one cloud backend is needed.
5. Try `WebRtcVad`; fall back to `RmsVad` if import fails.
6. `_build_stt()` — `LocalWhisperSTT` or `CloudWhisperSTT`.
7. `_build_llm()` — `LocalOllamaLLM` or `OllamaHttpLLM`.
8. TTS: `PiperTTS` if `PIPER_MODEL` set and loadable, else `GttsTTS`.
9. `PlaybackQueue()`.
10. `startup.greet(tts, player)` — the first words the user hears, spoken only
    once every backend is loaded so it truthfully means "ready to listen".
11. `Assistant(recorder, stt, llm, tts, player).run()`.
12. `http.close()` in `finally`.

**To swap a backend for a specific run:**

```bash
# Use local LLM but cloud STT
USE_LOCAL_LLM=true uv run python -m voice_assistant

# Use a different Whisper model size
WHISPER_MODEL=base USE_LOCAL_STT=true uv run python -m voice_assistant
```

---

### 5.11 `wifi_connecting_service/` (separate process)

A standalone onboarding service — its own `python -m wifi_connecting_service`
process and systemd unit — that gets a headless box onto Wi-Fi. It follows the
same Strategy + DI conventions and reuses the assistant's TTS.

- `network/base.py` — `NetworkBackend` ABC (`scan`, `connect`, `start_hotspot`,
  `stop_hotspot`, `is_online`, `current_ssid`) plus `Network` / `ConnectResult`.
- `network/nmcli.py` — `NmcliBackend`: drives NetworkManager via `nmcli`
  (Bookworm default) for scan, connect, and hotspot. Parses terse (`-t`) output
  and verifies real connectivity after associating.
- `network/mock.py` — `MockBackend`: in-memory, for laptop UI/dev.
- `config.py` — `WifiSettings` (`WIFI_*` env keys, shared `.env`).
- `voice.py` — `speak()` builds a `voice_assistant` TTS backend (Piper offline,
  gTTS fallback) and plays through `PlaybackQueue`. The offline prompt requires
  Piper, since there is no internet to reach gTTS.
- `server.py` — FastAPI app factory: `GET /`, `GET /api/networks`,
  `POST /api/connect`, and a captive-portal catch-all that redirects every
  unknown path (and the OS connectivity-check URLs) to the form.
- `supervisor.py` — `Supervisor`: monitors connectivity; when offline, raises
  the hotspot, speaks the prompt, serves the portal until a verified connection,
  speaks success, and tears down. Re-runs on any later disconnect.
- `__main__.py` — composition root; `--server-only` runs just the web form on
  localhost for UI development.

Captive-portal auto-redirect relies on the dnsmasq drop-in in
`deploy/nm-dnsmasq-redirect.conf`. See `docs/WIFI_SETUP.md`.

---


## 6. Configuration reference

All settings live in `voice_assistant/config.py` as `Field` definitions.
They are documented inline; this table is a quick reference.

| Env variable | Type | Default | Used by |
|---|---|---|---|
| `CLOUD_URL` | str | `""` | `CloudWhisperSTT`, `OllamaHttpLLM`, `__main__` |
| `API_TOKEN` | str | `""` | `__main__` (HTTP header) |
| `LOCALE` | str | `"uk"` | `GttsTTS`, `LocalWhisperSTT`, `CloudWhisperSTT` |
| `LLM_MODEL` | str | `"aya-expanse:8b"` | `LocalOllamaLLM` |
| `USE_LOCAL_LLM` | bool | `false` | `__main__` |
| `OLLAMA_BASE_URL` | str | `"http://localhost:11434"` | `LocalOllamaLLM` |
| `USE_LOCAL_STT` | bool | `false` | `__main__` |
| `WHISPER_MODEL` | str | `"large-v3"` | `LocalWhisperSTT` |
| `WHISPER_DEVICE` | str | `"cpu"` | `LocalWhisperSTT` |
| `WHISPER_COMPUTE` | str | `"int8"` | `LocalWhisperSTT` |
| `PIPER_MODEL` | str | `""` | `PiperTTS` |
| `VAD_AGGRESSIVENESS` | int (0–3) | `2` | `WebRtcVad` |
| `SILENCE_HANGOVER_MS` | int | `700` | `AudioRecorder` |
| `MAX_UTTERANCE_S` | float | `15.0` | `AudioRecorder` |
| `RATE` | int | `16000` | `AudioRecorder` |
| `CHUNK` | int | `480` | `AudioRecorder`, VAD frame size |
| `CHANNELS` | int | `1` | `AudioRecorder` |
| `HISTORY_MAX_CHARS` | int | `8000` | `ConversationState` |
| `SYSTEM_PROMPT` | str | `""` | `ConversationState` |
| `STARTUP_GREETING` | str | `"Привіт! Про що поговоримо?"` | `startup.greet` |
| `STARTUP_WAIT_FOR_NETWORK` | bool | `true` | `startup.wait_for_network` |
| `STARTUP_NETWORK_TIMEOUT_S` | float | `0.0` | `startup.wait_for_network` (0 = forever) |
| `STARTUP_PROBE_INTERVAL_S` | float | `5.0` | `startup.wait_for_network` |
| `STARTUP_PROBE_TIMEOUT_S` | float | `3.0` | `startup.is_online`, `report_gateway_health` |

---

## 7. Backend matrix

```
                  ┌──────────────┬──────────────┐
                  │  USE_LOCAL   │  USE_LOCAL   │
                  │  STT=false   │  STT=true    │
  ┌───────────────┼──────────────┼──────────────┤
  │USE_LOCAL      │ Cloud STT    │ Local Whisper│
  │LLM=false      │ Cloud LLM    │ Cloud LLM    │
  │               │ needs creds  │ needs creds  │
  ├───────────────┼──────────────┼──────────────┤
  │USE_LOCAL      │ Cloud STT    │ Local Whisper│
  │LLM=true       │ Local Ollama │ Local Ollama │
  │               │ needs creds  │ no cloud ✓   │
  └───────────────┴──────────────┴──────────────┘
```

"needs creds" = `CLOUD_URL` and `API_TOKEN` must be set in `.env`.

---

## 8. Adding a new backend

### New STT backend (e.g. OpenAI Whisper API)

1. Create `voice_assistant/stt/openai.py`:
   ```python
   from .base import SpeechToText

   class OpenAIWhisperSTT(SpeechToText):
       def transcribe(self, audio_path: str) -> str:
           ...  # call openai.audio.transcriptions.create(...)
   ```
2. Add a config flag (e.g. `USE_OPENAI_STT: bool`) to `config.py`.
3. Wire it in `__main__._build_stt()`:
   ```python
   if settings.use_openai_stt:
       return OpenAIWhisperSTT()
   ```
4. Add any new deps to `pyproject.toml` (as a new optional extra or in `[local]`).

The assistant, player, recorder — **nothing else changes.**

### New LLM backend (e.g. Claude API)

Same pattern: implement `LLMClient`, add a flag, wire it in `_build_llm()`.

### New TTS backend (e.g. Kokoro)

1. Implement `TextToSpeech` in `tts/kokoro.py`, overriding `output_ext` if it
   produces a format other than `.wav`.
2. Add to TTS selection block in `__main__.main()`.

### New VAD backend (e.g. Silero)

1. Implement `VADBase` in `audio/vad.py` (or a new file).
2. Replace `WebRtcVad` instantiation in `__main__.main()`.

---

## 9. Latency budget

End-of-speech → first spoken word (cloud mode, good connection):

| Stage | Typical time | Notes |
|---|---|---|
| VAD hangover | 700 ms | configurable via `SILENCE_HANGOVER_MS` |
| Upload + Whisper (GPU) | 300–600 ms | 45 KB WAV, large-v3 int8 on A100 |
| First LLM tokens | 200–500 ms | depends on model and GPU |
| First sentence assembled | 200–800 ms | depends on how long first sentence is |
| Piper synthesis | ~200 ms | medium Ukrainian voice on Pi 4 CPU |
| **Total** | **~1.6–2.6 s** | goal: < 3 s |

In local dev mode (CPU Whisper + local Ollama), expect 5–15 s depending on
the Whisper model size and LLM speed.

---

## 10. Known limitations & future work

| Area | Current state | Planned (see ROADMAP.md) |
|---|---|---|
| Wake word | Always recording | `openWakeWord` in Phase 5 |
| Barge-in | Cannot interrupt playback | VAD-during-playback in Phase 5 |
| Network reliability | No in-loop retry; a failed cloud call exits and systemd restarts into the boot gate | Backoff + SSE reconnect in Phase 4 |
| Offline fallback | Boot gate waits silently for onboarding; a drop mid-turn still ends the process | Spoken "I'm offline" clip in Phase 4 |
| History persistence | Lost on restart | SQLite in Phase 7 |
| History trimming | Character budget only | Token-budget + summarisation in Phase 7 |
| Language | Ukrainian default only | Config-driven end-to-end locale in Phase 7 |
| Sentence splitter | Simple punctuation regex | More robust NLP boundary detection |
| TTS temp files | Accumulate in `/tmp/` | Cleanup after playback |
| Cold-boot latency | ~90 s to the greeting; ~69 s of it is PortAudio's first `open()` while the USB mic and PipeWire settle (0.4 s warm) | Investigate device-ready gating before opening the stream |
| Gateway auth | Bearer token only | Could add mutual TLS or IP allow-list |