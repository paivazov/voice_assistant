"""
Centralised configuration loaded from the environment / .env file.

All magic numbers live here; nothing in the code should hard-code values.

Usage
-----
    from voice_assistant.config import settings

    url = settings.cloud_url
    lang = settings.locale

.env example (see .env.example in the repo root):
    CLOUD_URL=https://voice.example.com
    API_TOKEN=CHANGE_ME_LONG_RANDOM
    LOCALE=uk
    PIPER_MODEL=voices/uk_UA-ukrainian_tts-medium.onnx

Development / local mode (no cloud needed):
    USE_LOCAL_LLM=true
    USE_LOCAL_STT=true
    OLLAMA_BASE_URL=http://localhost:11434
    LLM_MODEL=aya-expanse:8b
    WHISPER_MODEL=large-v3
    WHISPER_DEVICE=cpu
    WHISPER_COMPUTE=int8
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Cloud gateway ─────────────────────────────────────────────────────────
    cloud_url: str = Field(
        default="",
        description="Base URL of the DigitalOcean gateway (e.g. https://voice.example.com).",
    )
    api_token: str = Field(
        default="",
        description="Bearer token that gates access to the cloud gateway.",
    )

    # ── Language / locale ─────────────────────────────────────────────────────
    locale: str = Field(
        default="uk",
        description="BCP-47 language tag used for STT and TTS (default: Ukrainian).",
    )

    # ── LLM ───────────────────────────────────────────────────────────────────
    llm_model: str = Field(
        default="aya-expanse:8b",
        description="Ollama model name (used by both local and cloud backends).",
    )

    # ── Development / local mode ──────────────────────────────────────────────
    use_local_llm: bool = Field(
        default=False,
        description=(
            "If True, talk directly to a local Ollama instance instead of the "
            "cloud gateway.  CLOUD_URL / API_TOKEN are not required."
        ),
    )
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        description="Base URL of the local Ollama server (used when USE_LOCAL_LLM=true).",
    )
    use_local_stt: bool = Field(
        default=False,
        description=(
            "If True, run faster-whisper locally instead of calling the cloud "
            "gateway.  Requires the [local] extras to be installed."
        ),
    )
    whisper_model: str = Field(
        default="large-v3",
        description=(
            "faster-whisper model size for local STT.  "
            "On CPU, prefer 'tiny' or 'base' for speed; "
            "'large-v3' only if a GPU is available."
        ),
    )
    whisper_device: str = Field(
        default="cpu",
        description="Device for local Whisper: 'cpu' or 'cuda'.",
    )
    whisper_compute: str = Field(
        default="int8",
        description=(
            "Compute type for local Whisper.  "
            "CPU: 'int8'.  GPU: 'int8_float16' or 'float16'."
        ),
    )

    # ── TTS ───────────────────────────────────────────────────────────────────
    piper_model: str = Field(
        default="",
        description=(
            "Path to a Piper voice model (.onnx).  "
            "Leave empty to fall back to gTTS (requires internet)."
        ),
    )

    # ── VAD ───────────────────────────────────────────────────────────────────
    vad_aggressiveness: int = Field(
        default=2,
        ge=0,
        le=3,
        description="WebRTC VAD aggressiveness 0–3 (higher → less speech accepted).",
    )
    silence_hangover_ms: int = Field(
        default=700,
        gt=0,
        description="Milliseconds of non-speech after which the utterance ends.",
    )
    max_utterance_s: float = Field(
        default=15.0,
        gt=0,
        description="Hard cap on utterance duration (seconds).",
    )
    record_seconds: float = Field(
        default=0.0,
        ge=0,
        description=(
            "If > 0, bypass VAD and record a fixed window of this many seconds. "
            "Useful as an MVP fallback when VAD misbehaves (noisy mic, etc.)."
        ),
    )

    # ── Audio stream ─────────────────────────────────────────────────────────
    rate: int = Field(
        default=16_000,
        description="Mic sampling rate in Hz (must be 8000, 16000, 32000, or 48000 for VAD).",
    )
    chunk: int = Field(
        default=480,
        description=(
            "PyAudio frames per read.  "
            "Must produce a 10/20/30 ms frame for WebRTC VAD: "
            "160/320/480 at 16 kHz."
        ),
    )
    channels: int = Field(default=1, description="Mono (1) or stereo (2).")

    # ── Conversation memory ───────────────────────────────────────────────────
    history_max_chars: int = Field(
        default=8_000,
        gt=0,
        description="Trim the conversation history once its total char count exceeds this.",
    )
    system_prompt: str = Field(
        default="",
        description=(
            "System prompt sent as the first message (role=system) to the LLM. "
            "Persists across the whole conversation and is never trimmed. "
            "Leave empty to use the model's built-in defaults."
        ),
    )

    # ── Startup orchestration (see voice_assistant/startup.py) ────────────────
    startup_greeting: str = Field(
        default="Привіт! Про що поговоримо?",
        description=(
            "Spoken once the assistant is ready to listen.  "
            "Set to an empty string to start silently."
        ),
    )
    startup_wait_for_network: bool = Field(
        default=True,
        description=(
            "If True, block at startup until the box is online, letting the "
            "Wi-Fi onboarding service connect it first.  Set False to start "
            "immediately regardless of connectivity."
        ),
    )
    startup_network_timeout_s: float = Field(
        default=0.0,
        ge=0,
        description=(
            "Give up waiting for connectivity after this many seconds and start "
            "anyway.  0 (default) waits indefinitely — the right behaviour for "
            "an appliance that is useless offline."
        ),
    )
    startup_probe_interval_s: float = Field(
        default=5.0,
        gt=0,
        description="Seconds between connectivity probes while waiting at startup.",
    )
    startup_probe_timeout_s: float = Field(
        default=3.0,
        gt=0,
        description="Timeout for a single connectivity / gateway-health probe.",
    )


# Singleton — import this everywhere instead of instantiating Settings yourself.
settings = Settings()