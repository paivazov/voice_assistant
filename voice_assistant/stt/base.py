"""Abstract base class for speech-to-text backends."""

from __future__ import annotations

import abc


class SpeechToText(abc.ABC):
    """Interface every STT backend must satisfy."""

    @abc.abstractmethod
    def transcribe(self, audio_path: str) -> str:
        """Transcribe an audio file and return the recognised text.

        Parameters
        ----------
        audio_path:
            Absolute or relative path to a WAV (or other supported) audio file.

        Returns
        -------
        str
            Recognised text, stripped of leading/trailing whitespace.
            Returns an empty string if no speech was detected.
        """