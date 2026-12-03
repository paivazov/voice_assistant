"""
Spoken output for the onboarding service.

Reuses the voice assistant's TTS backends and threaded playback queue so the
box speaks in the same voice everywhere.  Backend selection mirrors
``voice_assistant/__main__.py``:

* ``PIPER_MODEL`` set  → ``PiperTTS`` (offline, low latency).
* otherwise            → ``GttsTTS`` (online).

Important: the very first prompt ("please connect me to Wi-Fi") plays while the
box is offline, so Piper is the only backend that can speak it.  Set
``PIPER_MODEL`` in ``.env`` on the Pi.  If Piper is unavailable while offline,
:func:`speak` logs a clear warning, and the prompt is silently skipped rather
than crashing the supervisor.
"""

from __future__ import annotations

import logging
import tempfile

from voice_assistant.audio.player import PlaybackQueue
from voice_assistant.config import settings
from voice_assistant.tts.base import TextToSpeech

log = logging.getLogger(__name__)


def make_tts() -> TextToSpeech | None:
    """Build the best available TTS backend, or None if none can be created."""
    if settings.piper_model:
        try:
            from voice_assistant.tts.piper import PiperTTS  # noqa: PLC0415

            log.info("Voice: PiperTTS (model=%s)", settings.piper_model)
            return PiperTTS()
        except (ImportError, FileNotFoundError, ValueError) as exc:
            log.warning("Piper unavailable (%s) — falling back to gTTS.", exc)

    try:
        from voice_assistant.tts.gtts import GttsTTS  # noqa: PLC0415

        log.warning(
            "Voice: gTTS (online).  The offline Wi-Fi prompt needs internet to "
            "speak — set PIPER_MODEL in .env for offline TTS."
        )
        return GttsTTS()
    except ImportError as exc:
        log.error("No TTS backend available (%s) — spoken prompts disabled.", exc)
        return None


def speak(text: str, tts: TextToSpeech | None = None) -> None:
    """Synthesize *text* and play it, blocking until playback finishes.

    Failures (no TTS backend, synthesis error, no internet for gTTS) are logged
    and swallowed so a speech problem never blocks the onboarding flow.
    """
    backend = tts if tts is not None else make_tts()
    if backend is None:
        log.warning("Skipping spoken prompt (no TTS backend): %r", text)
        return

    player = PlaybackQueue()
    try:
        with tempfile.NamedTemporaryFile(
            suffix=backend.output_ext, delete=False
        ) as tmp:
            out_path = tmp.name
        path = backend.synthesize(text, out_path)
        player.enqueue(path)
        player.drain()
    except Exception as exc:  # noqa: BLE001 — speech must never crash the flow
        log.warning("Failed to speak %r: %s", text[:60], exc)
    finally:
        player.stop()
