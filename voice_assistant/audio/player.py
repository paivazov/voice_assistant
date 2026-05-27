"""
Threaded audio playback queue.

Design
------
A single background thread dequeues file paths and plays them one by one.
The producer (TTS synthesis) puts files into the queue as soon as each
sentence is ready; playback therefore overlaps with LLM generation of the
*next* sentence — this is the key latency win from Phase 3.

Usage
-----
    player = PlaybackQueue()
    player.enqueue("/tmp/sentence_0.wav")
    player.enqueue("/tmp/sentence_1.mp3")
    player.drain()   # wait for all files to finish playing before next turn
    player.stop()    # called once at shutdown

Playback backends (chosen automatically per platform)
------------------------------------------------------
macOS   → ``afplay``  (built-in, handles WAV + MP3 + AAC + …, no deps)
Linux   → ``aplay``   (ALSA, WAV only) / ``mpg123`` (MP3) / ``ffplay`` fallback
Windows → ``wmplayer`` via subprocess (fallback to ``audioplayer`` if missing)
"""

from __future__ import annotations

import logging
import queue
import shutil
import subprocess
import sys
import threading

log = logging.getLogger(__name__)

_SENTINEL = None  # signals the worker to exit


class PlaybackQueue:
    """
    Non-blocking audio file player backed by a daemon thread.

    Automatically selects the best available CLI playback tool for the current
    platform without requiring any Python audio library at runtime.
    """

    def __init__(self) -> None:
        self._q: queue.Queue[str | None] = queue.Queue()
        self._thread = threading.Thread(
            target=self._worker, name="audio-player", daemon=True
        )
        self._thread.start()
        log.debug("PlaybackQueue worker thread started.")

    # ── Public API ────────────────────────────────────────────────────────────

    def enqueue(self, filepath: str) -> None:
        """Add *filepath* to the playback queue (non-blocking)."""
        self._q.put(filepath)

    def drain(self) -> None:
        """Block until every queued file has finished playing."""
        self._q.join()

    def stop(self) -> None:
        """Signal the worker to exit after draining the queue."""
        self._q.put(_SENTINEL)
        self._thread.join(timeout=5)
        log.debug("PlaybackQueue stopped.")

    # ── Worker ────────────────────────────────────────────────────────────────

    def _worker(self) -> None:
        while True:
            item = self._q.get()
            if item is _SENTINEL:
                self._q.task_done()
                break
            try:
                self._play_file(item)
            except Exception as exc:
                log.error("Playback error for '%s': %s", item, exc)
            finally:
                self._q.task_done()

    @staticmethod
    def _play_file(filepath: str) -> None:
        """
        Play a single audio file, blocking until playback finishes.

        Selection logic
        ---------------
        macOS  : ``afplay`` — built into every macOS install; handles WAV, MP3,
                 AAC, AIFF, and more.  No Python package required.
        Linux  : WAV → ``aplay`` (ALSA); MP3/other → ``mpg123`` if available,
                 otherwise ``ffplay -nodisp -autoexit`` (part of ffmpeg).
        Windows: ``wmplayer /close`` via subprocess.
        Fallback: ``audioplayer`` Python package (requires its own native deps).
        """
        is_wav = filepath.lower().endswith(".wav")

        if sys.platform == "darwin":
            # afplay is a macOS built-in CLI — zero extra deps, supports all
            # common audio formats including MP3 and WAV.
            _run(["afplay", filepath])

        elif sys.platform.startswith("linux"):
            if is_wav:
                _run(["aplay", "-q", filepath])
            else:
                # MP3 / other formats — prefer mpg123, fall back to ffplay
                if shutil.which("mpg123"):
                    _run(["mpg123", "-q", filepath])
                elif shutil.which("ffplay"):
                    _run(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", filepath])
                else:
                    log.warning(
                        "Neither mpg123 nor ffplay found for non-WAV playback on Linux. "
                        "Install one:  sudo apt install mpg123  OR  sudo apt install ffmpeg"
                    )
                    _fallback_audioplayer(filepath)

        elif sys.platform == "win32":
            if shutil.which("wmplayer"):
                _run(["wmplayer", "/close", filepath])
            else:
                _fallback_audioplayer(filepath)

        else:
            _fallback_audioplayer(filepath)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _run(cmd: list[str]) -> None:
    """Run a subprocess playback command, logging any non-zero exit."""
    result = subprocess.run(cmd, check=False, capture_output=True)
    if result.returncode != 0:
        log.warning(
            "%s returned %d: %s",
            cmd[0],
            result.returncode,
            result.stderr.decode(errors="replace").strip(),
        )


def _fallback_audioplayer(filepath: str) -> None:
    """Last-resort fallback using the ``audioplayer`` Python package."""
    try:
        from audioplayer import AudioPlayer  # noqa: PLC0415
        AudioPlayer(filepath).play(block=True)
    except ImportError:
        log.error(
            "No audio playback method available for '%s'. "
            "On macOS install nothing (afplay is built-in). "
            "On Linux:  sudo apt install mpg123  or  sudo apt install ffmpeg",
            filepath,
        )