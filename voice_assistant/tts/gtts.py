"""
gTTS (Google Text-to-Speech) backend — online fallback when Piper is not set up.

Produces MP3 files.  Requires an internet connection and a working DNS
resolver to reach translate.google.com.

Use Piper (``piper.py``) on the production Pi; use this only for development
on a laptop or when a Ukrainian Piper voice has not been downloaded yet.
"""

from __future__ import annotations

import logging

from .base import TextToSpeech
from ..config import settings

log = logging.getLogger(__name__)


class GttsTTS(TextToSpeech):
    """
    Synthesise speech using Google Text-to-Speech.

    Parameters
    ----------
    lang:
        BCP-47 language tag (e.g. ``"uk"`` for Ukrainian).
        Defaults to ``settings.locale``.
    slow:
        If True, speak slower (useful for learners).
    """

    def __init__(self, lang: str | None = None, slow: bool = False) -> None:
        self._lang = lang or settings.locale
        self._slow = slow
        log.debug("GttsTTS initialised (lang=%s, slow=%s).", self._lang, self._slow)

    @property
    def output_ext(self) -> str:  # noqa: D102
        return ".mp3"

    def synthesize(self, text: str, output_path: str = "/tmp/gtts_out.mp3") -> str:  # noqa: D102
        try:
            from gtts import gTTS  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "gtts is not installed.  Install it with:  pip install gtts"
            ) from exc

        log.debug("gTTS synthesising (lang=%s): %r", self._lang, text[:80])
        gTTS(text=text, lang=self._lang, slow=self._slow).save(output_path)
        log.debug("gTTS → %s", output_path)
        return output_path