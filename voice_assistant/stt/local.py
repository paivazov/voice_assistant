"""
Local Whisper STT backend — transcribes directly on this machine via faster-whisper.

Use for development on a laptop (no cloud call needed).  On a Pi 4 CPU,
``large-v3`` is prohibitively slow; use ``tiny`` or ``base`` there, or point at
the cloud gateway instead.

Prerequisites
-------------
    uv sync --extra local   # installs faster-whisper
    # or:  pip install faster-whisper

Configuration (.env)
--------------------
    USE_LOCAL_STT=true
    WHISPER_MODEL=large-v3      # or tiny / base / medium for CPU
    WHISPER_DEVICE=cpu          # or cuda if a GPU is available
    WHISPER_COMPUTE=int8        # int8 (CPU) | int8_float16 (GPU) | float16 (GPU)

The model is loaded once at construction time; transcription calls are fast
after the first warm-up.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .base import SpeechToText
from ..config import settings

log = logging.getLogger(__name__)


class LocalWhisperSTT(SpeechToText):
    """
    Transcribe audio files using faster-whisper running on this machine.

    Parameters
    ----------
    model_size:
        faster-whisper model name.  Defaults to ``settings.whisper_model``.
    device:
        ``"cpu"`` or ``"cuda"``.  Defaults to ``settings.whisper_device``.
    compute_type:
        Quantisation type.  Defaults to ``settings.whisper_compute``.
        Typical choices: ``"int8"`` (CPU), ``"int8_float16"`` or
        ``"float16"`` (GPU).
    """

    def __init__(
        self,
        model_size: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
    ) -> None:
        try:
            from faster_whisper import WhisperModel  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "faster-whisper is not installed.  "
                "Install it with:  uv sync --extra local  "
                "(or:  pip install faster-whisper)"
            ) from exc

        self._model_size   = model_size   or settings.whisper_model
        self._device       = device       or settings.whisper_device
        self._compute_type = compute_type or settings.whisper_compute

        log.info(
            "Loading Whisper '%s' on %s (%s)…",
            self._model_size,
            self._device,
            self._compute_type,
        )
        self._model = WhisperModel(
            self._model_size,
            device=self._device,
            compute_type=self._compute_type,
        )
        log.info("Local Whisper ready.")

    def transcribe(self, audio_path: str) -> str:  # noqa: D102
        path = Path(audio_path)
        log.info("Transcribing locally: %s (%.1f KB)", path.name, path.stat().st_size / 1024)

        segments, info = self._model.transcribe(
            str(path),
            language=settings.locale if settings.locale else None,
            beam_size=5,
        )
        text = "".join(s.text for s in segments).strip()

        log.info(
            "Transcription (lang=%s, p=%.2f): %r",
            info.language,
            info.language_probability,
            text,
        )
        return text