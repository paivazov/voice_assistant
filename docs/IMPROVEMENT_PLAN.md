# Improvement Plan

Target architecture, design changes, and concrete fixes for the local voice
assistant. Decisions locked with the maintainer:

- **LLM host:** DigitalOcean GPU droplet (Ollama).
- **Transport:** HTTP with SSE token streaming.
- **Compute split:** STT + LLM in the cloud, **TTS on the Pi** (Piper, offline).
- **Target device / locale:** Raspberry Pi 4 (4 GB), Ukrainian-first (configurable).

---

## 1. Target architecture

```
┌────────────────────────── Raspberry Pi 4 ──────────────────────────┐
│  Mic ─▶ AudioRecorder (VAD) ─▶ bytes                                │
│                                  │                                  │
│                                  ▼                                  │
│                         CloudClient (httpx, keep-alive, token auth) │
│                          │  POST /transcribe (audio → text)         │
│                          │  POST /chat       (text → SSE tokens)    │
│                                  │                                  │
│        sentence assembler ◀──────┘  (split stream on . ? ! …)       │
│                  │                                                  │
│                  ▼                                                  │
│        TTS (Piper, uk voice) ─▶ playback queue ─▶ Speaker           │
└─────────────────────────────────────────────────────────────────────┘
                                  │ HTTPS (Caddy/nginx + bearer token)
                                  ▼
┌──────────────────────── DigitalOcean GPU droplet ───────────────────┐
│  FastAPI gateway                                                    │
│    /transcribe ─▶ faster-whisper (GPU, large-v3 / medium)           │
│    /chat       ─▶ Ollama /api/chat (stream=true)  model: aya-expanse│
│  systemd: ollama.service, gateway.service                           │
│  ufw: only the gateway port is public; 11434 bound to localhost     │
└─────────────────────────────────────────────────────────────────────┘
```

**Why this split** (Pi 4 + Ukrainian):
- `large-v3` Whisper and an 8B LLM are multi-minute on a Pi 4 CPU → both go to the GPU.
- Piper TTS runs in ~real time on Pi 4 CPU, is fully offline, and has Ukrainian
  voices — so it stays local. This removes a network round-trip per reply and
  enables **incremental speech**: speak sentence 1 while sentence 2 is still
  being generated.

---

## 2. ✅ Foundation bugs — resolved

All Phase 0 issues from the original single-file MVP have been resolved as part
of the modular rewrite.  The fixes are now structural rather than patches:

| # | Original problem | Resolution in `voice_assistant/` |
|---|-----------------|----------------------------------|
| 1 | Broken `ollama.chat(...)` model string | `settings.llm_model` (`aya-expanse:8b`) drives both `LocalOllamaLLM` and the gateway |
| 2 | Dead `language = 'zh'` / hardcoded `lang="uk"` | `settings.locale` is the single source; used by `GttsTTS`, `CloudWhisperSTT`, `LocalWhisperSTT` |
| 3 | Unused `pyttsx3` init | Removed; `PiperTTS` / `GttsTTS` are the TTS backends behind `TextToSpeech` ABC |
| 4 | Slow pure-Python `struct` RMS loop | `RmsVad` uses `np.frombuffer` + `np.sqrt(np.mean(…))`; superseded by `WebRtcVad` |
| 5 | PyAudio opened/torn-down every utterance | `AudioRecorder.__init__` opens the stream once; `close()` releases it at shutdown |
| 6 | `large-v3` on CPU — minutes per utterance | `LocalWhisperSTT` (dev) configures device/compute via config; production uses `CloudWhisperSTT` |
| 7 | Unbounded `messages` list, lost on restart | `ConversationState` trims to `settings.history_max_chars`; SQLite persistence planned (Phase 7) |

---

## 3. Silence detection → real VAD (Issue #1)

The current detector is a fixed RMS threshold (`THRESHOLD = 300`) plus a
2-second silence timer. It breaks with background noise, varying mic gain, and
quiet speech.

**Recommendation:**
- **v1 — `webrtcvad`**: tiny C extension, frame-based voice/no-voice decision at
  10/20/30 ms, negligible CPU on a Pi 4. Wrap it with a short hangover timer
  (e.g. end utterance after ~600–800 ms of non-speech) and a max-utterance cap.
- **v2 (upgrade) — Silero VAD** via `onnxruntime`: much more robust to noise;
  heavier but still fine on a Pi 4. Keep it behind the same `VAD` interface so
  it's a drop-in swap.

Add a small **energy floor / auto-calibration** at startup (sample ambient noise
for ~1 s) so the threshold isn't a magic constant.

---

## 4. Design refactor (Issue #3)

Break the single file into modules behind interfaces (Strategy pattern → every
backend is swappable; Dependency Injection → testable; Producer/Consumer → the
streaming pipeline).

```
voice_assistant/
  __init__.py
  config.py          # pydantic-settings; reads .env (model, locale, URLs, token, VAD)
  audio/
    recorder.py      # AudioRecorder: opens stream once, yields utterances
    vad.py           # VAD interface + WebRtcVad / SileroVad impls
    player.py        # threaded playback queue
  stt/
    base.py          # SpeechToText interface
    cloud.py         # CloudWhisperSTT (calls /transcribe)
  llm/
    base.py          # LLMClient interface
    ollama_http.py   # streaming SSE client (httpx)
  tts/
    base.py          # TextToSpeech interface
    piper.py         # PiperTTS (local)
    gtts.py          # GttsTTS (online fallback)
  assistant.py       # orchestrator + conversation state machine
  __main__.py        # entrypoint, wiring/DI

voice_assistant_backend_service/   # separate project (GPU droplet)
  app.py             # FastAPI service: /transcribe, /chat, /healthz
```

**Patterns applied**
- **Strategy / interfaces** for `VAD`, `SpeechToText`, `LLMClient`, `TextToSpeech`
  → swap webrtcvad↔silero, Piper↔gTTS, cloud↔local without touching the loop.
- **State machine** for conversation: `IDLE → LISTENING → THINKING → SPEAKING`
  → the clean place to add wake-word and barge-in later.
- **Producer/Consumer**: LLM token stream (producer) → sentence assembler →
  TTS+playback queue (consumer), so generation and speech overlap.
- **Config object** (no magic numbers in code), structured `logging` (no bare
  `print`), explicit error handling with retry/reconnect on the network edges.

---

## 5. Performance & responsiveness (Issue #4)

| Lever | Change | Payoff |
|-------|--------|--------|
| RMS | NumPy vectorized (or skip entirely once VAD lands) | removes per-chunk Python loop |
| Mic stream | open once, reuse | removes PyAudio init cost each turn |
| STT | GPU faster-whisper, `int8_float16`, VAD-trimmed audio | seconds → sub-second |
| LLM | SSE streaming (`stream=true`) | speak first sentence ~1–2 s after generation starts instead of waiting for the whole reply |
| TTS | local Piper, **incremental** per sentence | overlaps with generation; no network hop |
| HTTP | one `httpx` client, keep-alive, gzip | avoids TCP/TLS setup per request |
| Models | warm/preload Whisper + keep Ollama model resident (`OLLAMA_KEEP_ALIVE`) | removes cold-start on each turn |
| History | trim to a token/char budget | bounded prompt size = stable latency |

**End-to-end latency budget (goal):** end-of-speech → first spoken word in
**~2–3 s** over a decent connection.

---

## 6. Reliability (supports Issue #2)

- Bearer-token auth on the gateway; **never expose Ollama's port 11434
  unauthenticated** — bind it to localhost and proxy through the gateway.
- Client retries with backoff; reconnect on dropped SSE.
- Graceful "I can't reach the server" spoken fallback (pre-rendered Piper clip).
- systemd units with `Restart=on-failure` on both ends.
- Health check endpoint `/healthz` (model loaded? GPU visible?).

See `voice_assistant_backend_service/docs/DEPLOY.md` for the server build and
`RASPBERRY_PI.md` for the device setup. Phasing is in `ROADMAP.md`.
