"""
Piper TTS backend — fast, fully offline neural TTS running on the Pi 4 CPU.

Piper can be used via the ``piper-tts`` Python package:

    uv pip install piper-tts   # or pip install piper-tts

Voice download example (Ukrainian):

    mkdir -p voices && cd voices
    # Browse: https://huggingface.co/rhasspy/piper-voices (uk/uk_UA/*)
    # Download the .onnx and .onnx.json for e.g. uk_UA-ukrainian_tts-medium
    cd ..

Then set in .env:
    PIPER_MODEL=voices/uk_UA-ukrainian_tts-medium.onnx

Performance
-----------
A medium-quality Ukrainian voice synthesises a typical sentence in ~200 ms on a
Pi 4 — fast enough for real-time incremental TTS.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from .base import TextToSpeech
from ..config import settings

log = logging.getLogger(__name__)


class PiperTTS(TextToSpeech):
    """
    Synthesise speech using the ``piper-tts`` Python package.

    Parameters
    ----------
    model_path:
        Path to the ``.onnx`` voice model.  Defaults to ``settings.piper_model``.
    """

    def __init__(self, model_path: str | None = None) -> None:
        self._model_path = model_path or settings.piper_model
        if not self._model_path:
            raise ValueError(
                "Piper model path not configured.  "
                "Set PIPER_MODEL in .env (e.g. PIPER_MODEL=voices/uk_UA-...medium.onnx)."
            )

        model_file = Path(self._model_path)
        if not model_file.exists():
            raise FileNotFoundError(
                f"Piper model not found: {model_file}.  "
                "Download it from https://huggingface.co/rhasspy/piper-voices"
            )

        log.info("Loading Piper voice model: %s", model_file)
        try:
            from piper.voice import PiperVoice  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "piper-tts is not installed.  "
                "Install it with:  pip install piper-tts"
            ) from exc

        # config_path is the .onnx.json sidecar file (same stem, different ext)
        config_path = model_file.with_suffix(".onnx.json")
        if not config_path.exists():
            # Some distributions ship the config without the extra .onnx prefix
            config_path = model_file.with_suffix(".json")

        self._voice = PiperVoice.load(
            str(model_file),
            config_path=str(config_path) if config_path.exists() else None,
            use_cuda=False,
        )
        # Ukrainian voices from rhasspy/piper-voices are character-level
        # ("phoneme_type": "text"): the model's alphabet is literally lowercase
        # Cyrillic plus punctuation.  Anything outside it — an uppercase letter
        # at the start of a sentence, a Latin word, a digit — is dropped
        # silently with a "Missing phoneme from id map" warning, so the audio
        # loses sounds the listener needs.  Remember that so synthesize() can
        # case-fold; espeak-based voices phonemise properly and must be left
        # alone.
        self._char_level = self._is_char_level_voice()
        log.info(
            "Piper voice ready%s.",
            " (character-level: text is case-folded)" if self._char_level else "",
        )

    def _is_char_level_voice(self) -> bool:
        """True when the voice maps raw characters rather than espeak phonemes."""
        phoneme_type = getattr(getattr(self._voice, "config", None), "phoneme_type", None)
        if phoneme_type is None:
            return False
        # PhonemeType is an enum in piper-tts 1.x and a plain string in 0.0.x.
        return str(getattr(phoneme_type, "value", phoneme_type)).lower().endswith("text")

    @property
    def output_ext(self) -> str:  # noqa: D102
        return ".wav"

    def synthesize(self, text: str, output_path: str = "/tmp/piper_out.wav") -> str:  # noqa: D102
        import wave  # noqa: PLC0415

        if self._char_level:
            text = text.lower()
        log.debug("Piper synthesising: %r", text[:80])
        with wave.open(output_path, "wb") as wav_file:
            # piper-tts >= 1.0 renamed the write-to-wave call.  In 1.x
            # `synthesize()` is a *generator* whose second positional argument
            # is a SynthesisConfig, so the old call silently built a generator
            # that was never consumed: no frames written, and wave.close() then
            # failed with "# channels not specified".  Prefer the explicit API,
            # keeping the 0.0.x call as a fallback.
            if hasattr(self._voice, "synthesize_wav"):
                self._voice.synthesize_wav(text, wav_file)
            else:
                self._voice.synthesize(text, wav_file)

        log.debug("Piper → %s", output_path)
        return output_path