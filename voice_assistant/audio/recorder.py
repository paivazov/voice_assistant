"""
Microphone recorder — opens the PyAudio stream **once** and reuses it across
all turns.  Utterances are delimited by the injected VAD backend with a
hangover timer and a hard max-duration cap.

Design decisions
----------------
* Stream opened in ``__init__``; closed in ``close()`` / ``__exit__``.
  This removes the PyAudio init overhead that was present on every turn.
* Ambient calibration on startup: records ~1 s of silence, computes the RMS
  floor, and logs it for diagnostic purposes.  (Does not yet auto-tune the
  threshold — that would feed into a future adaptive RmsVad option.)
* ``record_once()`` blocks the calling thread.  The assistant orchestrator
  calls it synchronously before starting the LLM pipeline.
"""

from __future__ import annotations

import logging
import wave
from typing import TYPE_CHECKING

import numpy as np
import pyaudio

from ..config import settings

if TYPE_CHECKING:
    from .vad import VADBase

log = logging.getLogger(__name__)

# Supported WebRTC VAD frame sizes (samples) at common sample rates.
_VALID_FRAME_SAMPLES = {
    8_000:  {80, 160, 240},
    16_000: {160, 320, 480},
    32_000: {320, 640, 960},
    48_000: {480, 960, 1440},
}


def _validate_chunk(rate: int, chunk: int) -> None:
    valid = _VALID_FRAME_SAMPLES.get(rate)
    if valid and chunk not in valid:
        log.warning(
            "chunk=%d is not a valid WebRTC VAD frame size for rate=%d. "
            "Valid sizes: %s.  VAD may malfunction.",
            chunk,
            rate,
            sorted(valid),
        )


class AudioRecorder:
    """
    Records one utterance at a time; reuses a single PyAudio stream.

    Parameters
    ----------
    vad:
        Any object implementing ``VADBase.is_speech(frame, sample_rate)``.
    filename:
        Path where the WAV file is written after each utterance.
    """

    def __init__(self, vad: "VADBase", filename: str = "audio.wav") -> None:
        _validate_chunk(settings.rate, settings.chunk)

        self._vad = vad
        self._filename = filename

        self._pa = pyaudio.PyAudio()
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=settings.channels,
            rate=settings.rate,
            input=True,
            frames_per_buffer=settings.chunk,
        )
        log.info(
            "Audio stream opened — rate=%d Hz, chunk=%d samples (%.0f ms).",
            settings.rate,
            settings.chunk,
            settings.chunk / settings.rate * 1000,
        )
        self._calibrate()

    # ── Ambient calibration ───────────────────────────────────────────────────

    def _calibrate(self) -> float:
        """
        Record ~1 s of ambient audio, compute RMS, log it.
        Returns the ambient RMS value.
        """
        n_frames = int(settings.rate / settings.chunk)  # ≈ 1 second
        log.info("Calibrating ambient noise level (%.1f s)…", n_frames * settings.chunk / settings.rate)
        chunks: list[bytes] = []
        for _ in range(n_frames):
            chunks.append(self._stream.read(settings.chunk, exception_on_overflow=False))
        arr = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(arr ** 2))) if len(arr) else 0.0
        log.info("Ambient RMS = %.1f", rms)
        return rms

    # ── Recording ─────────────────────────────────────────────────────────────

    def _drain_buffer(self) -> None:
        """
        Discard audio that accumulated in PortAudio's ring buffer while we
        weren't actively listening (e.g. during LLM streaming + TTS playback).

        Without this, the next ``record_once()`` call reads stale data at
        memory speed, blasts through ``max_utterance_s``, and hands Whisper
        a buffer of garbage — which it dutifully hallucinates into text.
        """
        try:
            available = self._stream.get_read_available()
        except Exception as exc:
            log.debug("get_read_available() failed (%s); skipping drain.", exc)
            return
        dropped = 0
        while available >= settings.chunk:
            self._stream.read(settings.chunk, exception_on_overflow=False)
            dropped += settings.chunk
            available -= settings.chunk
        if dropped:
            log.debug(
                "Drained %d stale samples (%.2f s) from mic buffer.",
                dropped,
                dropped / settings.rate,
            )

    def record_once(self) -> str:
        """
        Block until the user speaks and then falls silent.

        End-of-utterance criteria:
        * VAD reports non-speech for ``silence_hangover_ms`` consecutive ms, OR
        * total recorded audio exceeds ``max_utterance_s`` seconds.

        If ``settings.record_seconds > 0`` the VAD is bypassed and a fixed
        window of that many seconds is captured instead.

        Returns the path to the written WAV file.
        """
        self._drain_buffer()

        if settings.record_seconds > 0:
            return self._record_with_vcad_bypass(settings.record_seconds)

        frame_duration_s = settings.chunk / settings.rate
        hangover_frames = max(
            1,
            int((settings.silence_hangover_ms / 1000) / frame_duration_s),
        )
        max_frames = int(settings.max_utterance_s / frame_duration_s)

        frames: list[bytes] = []
        silent_count = 0
        speaking = False

        log.info("Listening… (speak now)")

        while True:
            data = self._stream.read(settings.chunk, exception_on_overflow=False)
            is_speech = self._vad.is_speech(data, settings.rate)

            if is_speech:
                if not speaking:
                    log.debug("Speech detected — recording started.")
                speaking = True
                silent_count = 0
                frames.append(data)
            elif speaking:
                # Hangover: keep buffering briefly after speech ends
                frames.append(data)
                silent_count += 1
                if silent_count >= hangover_frames:
                    log.debug("End of speech (hangover exhausted).")
                    break
            # else: still in pre-speech silence, discard the frame

            if len(frames) >= max_frames:
                log.warning(
                    "Max utterance duration (%.1f s) reached; stopping recording.",
                    settings.max_utterance_s,
                )
                break

        if not frames:
            log.warning("record_once() produced no speech frames.")
        else:
            duration = len(frames) * frame_duration_s
            log.info("Recorded %.2f s of audio.", duration)

        self._write_wav(frames)
        return self._filename

    def _record_with_vcad_bypass(self, duration_s: float) -> str:
        """Record a fixed ``duration_s`` window without consulting the VAD."""
        frame_duration_s = settings.chunk / settings.rate
        n_frames = max(1, int(duration_s / frame_duration_s))
        log.info("Listening for %.1f s (fixed window, VAD disabled)…", duration_s)
        frames: list[bytes] = [
            self._stream.read(settings.chunk, exception_on_overflow=False)
            for _ in range(n_frames)
        ]
        log.info("Recorded %.2f s of audio.", n_frames * frame_duration_s)
        self._write_wav(frames)
        return self._filename

    def _write_wav(self, frames: list[bytes]) -> None:
        with wave.open(self._filename, "wb") as wf:
            wf.setnchannels(settings.channels)
            wf.setsampwidth(self._pa.get_sample_size(pyaudio.paInt16))
            wf.setframerate(settings.rate)
            wf.writeframes(b"".join(frames))

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def close(self) -> None:
        """Stop and release the audio stream and PortAudio."""
        try:
            self._stream.stop_stream()
            self._stream.close()
            self._pa.terminate()
            log.info("Audio stream closed.")
        except Exception as exc:
            log.error("Error closing audio stream: %s", exc)

    def __enter__(self) -> "AudioRecorder":
        return self

    def __exit__(self, *_) -> None:
        self.close()