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
    player.drain()       # wait for all queued files to finish playing
    player.interrupt()   # kill current file + drop pending queue (barge-in)
    player.stop()        # called once at shutdown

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
        self._current: subprocess.Popen | None = None
        self._current_lock = threading.Lock()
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

    def interrupt(self) -> None:
        """
        Stop the currently playing file and discard everything queued behind it.

        Safe to call from any thread.  Used by the assistant to react to a
        user-initiated barge-in (Ctrl+C) without tearing down the worker.
        """
        with self._current_lock:
            proc = self._current
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception as exc:
                log.debug("terminate() on player process failed: %s", exc)

        dropped = 0
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            if item is _SENTINEL:
                # Don't swallow the shutdown sentinel — put it back for the worker.
                self._q.task_done()
                self._q.put(_SENTINEL)
                break
            self._q.task_done()
            dropped += 1
        if dropped:
            log.debug("Dropped %d pending playback item(s) on interrupt.", dropped)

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

    def _play_file(self, filepath: str) -> None:
        """
        Play a single audio file, blocking until playback finishes.  The
        underlying ``Popen`` handle is stashed on the queue so ``interrupt()``
        can terminate it from another thread.
        """
        cmd = _build_play_cmd(filepath)
        if cmd is None:
            _fallback_audioplayer(filepath)
            return

        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
            )
        except FileNotFoundError:
            log.warning("Playback command '%s' not found.", cmd[0])
            _fallback_audioplayer(filepath)
            return

        with self._current_lock:
            self._current = proc
        try:
            _, stderr = proc.communicate()
            # 0 = clean exit; negative = killed by signal (e.g. SIGTERM on interrupt)
            if proc.returncode > 0:
                log.warning(
                    "%s returned %d: %s",
                    cmd[0],
                    proc.returncode,
                    stderr.decode(errors="replace").strip(),
                )
        finally:
            with self._current_lock:
                self._current = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_play_cmd(filepath: str) -> list[str] | None:
    """
    Pick the playback command for the current platform.

    Selection logic
    ---------------
    macOS  : ``afplay`` — built into every macOS install; handles WAV, MP3,
             AAC, AIFF, and more.  No Python package required.
    Linux  : WAV → ``aplay`` (ALSA); MP3/other → ``mpg123`` if available,
             otherwise ``ffplay -nodisp -autoexit`` (part of ffmpeg).
    Windows: ``wmplayer /close`` via subprocess.

    Returns None when no suitable CLI tool is available — the caller falls
    back to the ``audioplayer`` Python package.
    """
    is_wav = filepath.lower().endswith(".wav")

    if sys.platform == "darwin":
        return ["afplay", filepath]

    if sys.platform.startswith("linux"):
        if is_wav:
            return ["aplay", "-q", filepath]
        if shutil.which("mpg123"):
            return ["mpg123", "-q", filepath]
        if shutil.which("ffplay"):
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", filepath]
        log.warning(
            "Neither mpg123 nor ffplay found for non-WAV playback on Linux. "
            "Install one:  sudo apt install mpg123  OR  sudo apt install ffmpeg"
        )
        return None

    if sys.platform == "win32":
        if shutil.which("wmplayer"):
            return ["wmplayer", "/close", filepath]
        return None

    return None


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