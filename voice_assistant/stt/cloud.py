"""
Cloud STT backend — calls ``POST /transcribe`` on the cloud gateway.

The gateway forwards the upload to a hosted Whisper API, so transcription takes
under a second instead of minutes on a Pi CPU — and the gateway itself needs no
GPU and no resident model.

The caller (``__main__``) provides a shared ``httpx.Client`` instance with
keep-alive and the bearer token pre-set in its headers, which avoids a
new TCP/TLS handshake on every request.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx

from .base import SpeechToText
from ..config import settings

log = logging.getLogger(__name__)


class CloudWhisperSTT(SpeechToText):
    """
    Sends a WAV file to the remote ``/transcribe`` endpoint and returns the
    recognised text.

    Parameters
    ----------
    client:
        A pre-configured ``httpx.Client``.  Must already carry the
        ``Authorization: Bearer <token>`` header.
    """

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def transcribe(self, audio_path: str) -> str:  # noqa: D102
        path = Path(audio_path)
        log.info("Sending '%s' (%.1f KB) to cloud for transcription…",
                 path.name, path.stat().st_size / 1024)

        with path.open("rb") as fh:
            response = self._client.post(
                f"{settings.cloud_url}/transcribe",
                files={"file": (path.name, fh, "audio/wav")},
                timeout=30.0,
            )

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.error("Transcription request failed: %s", exc)
            raise

        data = response.json()
        text: str = data.get("text", "").strip()
        lang: str = data.get("lang", "?")

        log.info("Transcription (lang=%s): %r", lang, text)
        return text