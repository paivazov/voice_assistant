"""Abstract base class for text-to-speech backends."""

from __future__ import annotations

import abc


class TextToSpeech(abc.ABC):
    """Interface every TTS backend must satisfy."""

    @property
    def output_ext(self) -> str:
        """File extension (with leading dot) produced by ``synthesize()``."""
        return ".wav"

    @abc.abstractmethod
    def synthesize(self, text: str, output_path: str) -> str:
        """Synthesise *text* to an audio file.

        Parameters
        ----------
        text:
            The text to speak.
        output_path:
            Where to write the audio file.  The caller is responsible for
            providing a unique path when multiple sentences are in flight.

        Returns
        -------
        str
            The path of the written audio file (may equal *output_path*).
        """