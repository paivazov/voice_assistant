"""
Entry point for the modular Voice Assistant.

Usage
-----
    uv run python -m voice_assistant          # cloud mode (needs .env with CLOUD_URL + API_TOKEN)
    USE_LOCAL_LLM=true USE_LOCAL_STT=true \\
      uv run python -m voice_assistant        # full local mode (Ollama + Whisper, no cloud)

Modes
-----
The STT and LLM backends are selected independently via .env flags:

    USE_LOCAL_LLM | USE_LOCAL_STT | STT backend        | LLM backend
    ------------- | ------------- | ------------------- | ---------------------
    false (default)| false         | CloudWhisperSTT     | OllamaHttpLLM (cloud)
    true           | false         | CloudWhisperSTT     | LocalOllamaLLM
    false          | true          | LocalWhisperSTT     | OllamaHttpLLM (cloud)
    true           | true          | LocalWhisperSTT     | LocalOllamaLLM  ← dev mode

CLOUD_URL and API_TOKEN are only required when at least one cloud backend is active.

Dependency wiring (DI)
----------------------
This is the only module that instantiates concrete backends.  All other
modules depend only on interfaces, so backends are swappable here without
touching application logic.

TTS selection
-------------
* If ``PIPER_MODEL`` is set → ``PiperTTS`` (offline, low-latency, Ukrainian).
* Otherwise → ``GttsTTS`` (online, logs a warning).

Boot sequence
-------------
``startup.preflight()`` runs before anything is built and blocks while the box
is offline, so ``wifi_connecting_service`` can onboard the user over the shared
speaker without being talked over.  ``startup.greet()`` then speaks the first
words once every backend is loaded.  See ``voice_assistant/startup.py`` and
``docs/STARTUP.md``.
"""

from __future__ import annotations

import logging
import sys
from typing import Optional

import httpx

from .config import settings
from .audio.recorder import AudioRecorder
from .audio.player import PlaybackQueue
from .audio.vad import WebRtcVad, RmsVad
from .stt.base import SpeechToText
from .stt.cloud import CloudWhisperSTT
from .stt.local import LocalWhisperSTT
from .llm.base import LLMClient
from .llm.ollama_http import OllamaHttpLLM
from .llm.ollama_local import LocalOllamaLLM
from .tts.piper import PiperTTS
from .tts.gtts import GttsTTS
from .assistant import Assistant
from . import startup


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _check_config() -> bool:
    """
    Validate required settings for the selected mode.
    Cloud credentials are only needed when at least one cloud backend is active.
    """
    needs_cloud = not settings.use_local_stt or not settings.use_local_llm
    ok = True

    if needs_cloud:
        if not settings.cloud_url:
            logging.error(
                "CLOUD_URL is not set, but a cloud backend is active.\n"
                "  • Set CLOUD_URL=https://your-gateway in .env, OR\n"
                "  • Enable full local mode: USE_LOCAL_LLM=true USE_LOCAL_STT=true"
            )
            ok = False
        if not settings.api_token:
            logging.error(
                "API_TOKEN is not set, but a cloud backend is active.\n"
                "  • Set API_TOKEN=your-token in .env, OR\n"
                "  • Enable full local mode: USE_LOCAL_LLM=true USE_LOCAL_STT=true"
            )
            ok = False

    return ok


def _build_stt(http: Optional[httpx.Client]) -> SpeechToText:
    if settings.use_local_stt:
        log = logging.getLogger(__name__)
        log.info(
            "STT: LocalWhisperSTT (model=%s, device=%s, compute=%s)",
            settings.whisper_model,
            settings.whisper_device,
            settings.whisper_compute,
        )
        return LocalWhisperSTT()
    assert http is not None
    logging.getLogger(__name__).info("STT: CloudWhisperSTT → %s", settings.cloud_url)
    return CloudWhisperSTT(http)


def _build_llm(http: Optional[httpx.Client]) -> LLMClient:
    if settings.use_local_llm:
        log = logging.getLogger(__name__)
        log.info(
            "LLM: LocalOllamaLLM (model=%s, url=%s)",
            settings.llm_model,
            settings.ollama_base_url,
        )
        return LocalOllamaLLM()
    assert http is not None
    logging.getLogger(__name__).info("LLM: OllamaHttpLLM → %s/chat", settings.cloud_url)
    return OllamaHttpLLM(http)


def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    if not _check_config():
        sys.exit(1)

    # ── Boot gate ─────────────────────────────────────────────────────────────
    # Blocks while the box is offline so wifi_connecting_service can raise its
    # hotspot and talk the user through onboarding without us over-speaking it.
    # Runs before any backend is built: no mic stream, no Piper model in RAM.
    try:
        startup.preflight()
    except KeyboardInterrupt:
        log.info("Interrupted while waiting for connectivity — exiting.")
        sys.exit(0)

    # ── HTTP client (only created when cloud backends are needed) ─────────────
    needs_cloud = not settings.use_local_stt or not settings.use_local_llm
    http: Optional[httpx.Client] = None
    if needs_cloud:
        http = httpx.Client(
            base_url=settings.cloud_url,
            headers={"Authorization": f"Bearer {settings.api_token}"},
            timeout=httpx.Timeout(connect=10.0, read=None, write=30.0, pool=5.0),
        )

    # ── VAD ───────────────────────────────────────────────────────────────────
    try:
        vad = WebRtcVad(settings.vad_aggressiveness)
        log.info("VAD: WebRtcVad (aggressiveness=%d)", settings.vad_aggressiveness)
    except ImportError:
        log.warning("webrtcvad unavailable — falling back to RMS-based VAD.")
        vad = RmsVad()

    # ── Audio recorder ────────────────────────────────────────────────────────
    recorder = AudioRecorder(vad)

    # ── STT & LLM (backend chosen by config flags) ────────────────────────────
    stt = _build_stt(http)
    llm = _build_llm(http)

    # ── TTS: Piper (offline) preferred; gTTS as fallback ─────────────────────
    if settings.piper_model:
        try:
            tts = PiperTTS()
            log.info("TTS: PiperTTS (model=%s)", settings.piper_model)
        except (ImportError, FileNotFoundError, ValueError) as exc:
            log.warning("Piper unavailable (%s) — falling back to gTTS.", exc)
            tts = GttsTTS()
    else:
        log.warning(
            "TTS: gTTS (online).  "
            "Set PIPER_MODEL in .env for offline, low-latency TTS."
        )
        tts = GttsTTS()

    # ── Playback queue ────────────────────────────────────────────────────────
    player = PlaybackQueue()

    # ── Greeting ──────────────────────────────────────────────────────────────
    # Everything is loaded and the box is online, so this doubles as the "ready
    # to listen" signal the user would otherwise have no way to hear.
    startup.greet(tts, player)

    # ── Run ───────────────────────────────────────────────────────────────────
    assistant = Assistant(recorder, stt, llm, tts, player)
    try:
        assistant.run()
    finally:
        if http is not None:
            http.close()


if __name__ == "__main__":
    main()