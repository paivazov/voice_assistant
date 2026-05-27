"""
Voice-Activity Detection (VAD) backends.

Strategy pattern: both implementations satisfy the ``VADBase`` interface so
they can be swapped without touching the recorder.

Available backends
------------------
WebRtcVad
    Wraps `webrtcvad` (tiny C extension).  Frame-based (10/20/30 ms) decision.
    Very fast, negligible CPU on a Pi 4.  Requires the frame to be exactly
    10, 20, or 30 ms of 16-bit signed PCM at a supported sample rate.

RmsVad  (fallback)
    Energy-threshold detector using NumPy — slower but needs no native libs.
    Useful for quick tests when webrtcvad is not installed.
"""

from __future__ import annotations

import abc
import logging

import numpy as np

log = logging.getLogger(__name__)


class VADBase(abc.ABC):
    """Interface every VAD implementation must satisfy."""

    @abc.abstractmethod
    def is_speech(self, frame: bytes, sample_rate: int) -> bool:
        """Return True if *frame* contains speech.

        Parameters
        ----------
        frame:
            Raw PCM bytes — signed 16-bit little-endian samples.
        sample_rate:
            Samples per second (8000, 16000, 32000, or 48000).
        """


class WebRtcVad(VADBase):
    """
    Voice-activity detector backed by ``webrtcvad``.

    Parameters
    ----------
    aggressiveness:
        Integer 0–3.  Higher values → more aggressive filtering of non-speech.
        2 is a reasonable default for a quiet room; raise to 3 for noisy
        environments.
    """

    def __init__(self, aggressiveness: int = 2) -> None:
        # webrtcvad imports pkg_resources at module level for its version string.
        # pkg_resources was removed from Python 3.14+ default installs; inject
        # a minimal stub so the C extension still loads without requiring setuptools.
        import sys  # noqa: PLC0415
        if "pkg_resources" not in sys.modules:
            try:
                import pkg_resources  # noqa: F401, PLC0415
            except ImportError:
                import types  # noqa: PLC0415
                _stub = types.ModuleType("pkg_resources")
                _stub.get_distribution = lambda _name: type("D", (), {"version": "unknown"})()  # type: ignore[assignment]
                sys.modules["pkg_resources"] = _stub

        try:
            import webrtcvad as _lib  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "webrtcvad is required for WebRtcVad.  "
                "Install it with:  pip install webrtcvad  "
                "(or:  uv add webrtcvad)"
            ) from exc

        self._vad = _lib.Vad(aggressiveness)
        log.debug("WebRtcVad initialised (aggressiveness=%d).", aggressiveness)

    def is_speech(self, frame: bytes, sample_rate: int) -> bool:  # noqa: D102
        try:
            return self._vad.is_speech(frame, sample_rate)
        except Exception as exc:
            log.warning("webrtcvad error (%s); treating frame as non-speech.", exc)
            return False


class RmsVad(VADBase):
    """
    Simple energy-threshold VAD — useful when webrtcvad cannot be built.

    Parameters
    ----------
    threshold:
        RMS amplitude below which a frame is considered silence.
        300 is the value from the original MVP; calibrate for your mic.
    """

    def __init__(self, threshold: float = 300.0) -> None:
        self._threshold = threshold
        log.debug("RmsVad initialised (threshold=%.1f).", threshold)

    def is_speech(self, frame: bytes, sample_rate: int) -> bool:  # noqa: D102
        arr = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        if len(arr) == 0:
            return False
        rms = float(np.sqrt(np.mean(arr ** 2)))
        return rms >= self._threshold