"""
Assistant orchestrator — the heart of the voice-assistant loop.

Architecture: Producer/Consumer pipeline
-----------------------------------------
1. ``AudioRecorder.record_once()``     → WAV file
2. ``SpeechToText.transcribe()``       → user text
3. ``LLMClient.chat_stream()``         → token iterator  ──────────────────┐
4. Sentence assembler (this module)    → sentence strings                  │
5. ``TextToSpeech.synthesize()``       → audio files     ← overlaps with ──┘
6. ``PlaybackQueue.enqueue()``         → speaker

Steps 3–6 overlap: the playback queue speaks sentence N while steps 3–5 are
generating and synthesising sentence N+1.  This is the key Phase 3 latency win.

State machine
-------------
IDLE → LISTENING → THINKING → SPEAKING → IDLE → …

The state is informational for now (logged / observable) and provides clean
hooks for wake-word (Phase 5) and barge-in (Phase 5).

Ctrl+C semantics
----------------
* During SPEAKING: stops the current reply (kills playback, cancels the LLM
  stream, keeps the partial reply in history) and returns to LISTENING.
* During any other state: shuts the assistant down cleanly.
* Pressing Ctrl+C twice in quick succession during SPEAKING — the second
  one lands in the interrupt-cleanup path and propagates to ``run()``, so
  it exits.

Conversation history
--------------------
``ConversationState`` accumulates messages and trims the oldest turns once the
total character count exceeds ``settings.history_max_chars``.  This keeps prompt
size — and therefore latency — stable across long sessions.
"""

from __future__ import annotations

import logging
import re
import threading
from enum import Enum, auto
from typing import TYPE_CHECKING

from .config import settings

if TYPE_CHECKING:
    from .audio.recorder import AudioRecorder
    from .audio.player import PlaybackQueue
    from .stt.base import SpeechToText
    from .llm.base import LLMClient
    from .tts.base import TextToSpeech

log = logging.getLogger(__name__)

# ── State machine ─────────────────────────────────────────────────────────────

class State(Enum):
    IDLE      = auto()
    LISTENING = auto()
    THINKING  = auto()
    SPEAKING  = auto()


# ── Sentence splitter ─────────────────────────────────────────────────────────

# Split AFTER a sentence-ending character that is followed by whitespace.
# E.g. "Hello. How are you? Fine!" → ["Hello.", "How are you?", "Fine!"]
# The last fragment ("Fine!") is only flushed when the stream ends.
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.?!…])\s+")


def _flush_sentences(buffer: str, tts: "TextToSpeech", player: "PlaybackQueue", counter: list[int]) -> str:
    """
    Split *buffer* at sentence boundaries.  Synthesise and enqueue all
    complete sentences; return the remaining incomplete fragment.
    """
    parts = _SENTENCE_BOUNDARY.split(buffer)
    if len(parts) <= 1:
        return buffer  # no complete sentence yet

    # parts[:-1] are complete sentences; parts[-1] is the incomplete tail
    for sentence in parts[:-1]:
        sentence = sentence.strip()
        if sentence:
            _synthesise_and_enqueue(sentence, tts, player, counter)

    return parts[-1]  # keep the tail for further accumulation


def _synthesise_and_enqueue(text: str, tts: "TextToSpeech", player: "PlaybackQueue", counter: list[int]) -> None:
    """Synthesise *text* to a temp file and push it onto the playback queue."""
    idx = counter[0]
    counter[0] += 1
    path = f"/tmp/voice_assistant_tts_{idx}{tts.output_ext}"
    try:
        out = tts.synthesize(text, path)
        player.enqueue(out)
        log.debug("TTS sentence %d enqueued: %r", idx, text[:60])
    except Exception as exc:
        log.error("TTS synthesis failed for sentence %d: %s", idx, exc)


# ── Conversation history ──────────────────────────────────────────────────────

class ConversationState:
    """Bounded conversation history (trims oldest turns by char count)."""

    def __init__(self, max_chars: int = 8_000, system_prompt: str = "") -> None:
        self._has_system = bool(system_prompt)
        self._messages: list[dict] = (
            [{"role": "system", "content": system_prompt}] if self._has_system else []
        )
        self._max_chars = max_chars

    def add(self, role: str, content: str) -> None:
        self._messages.append({"role": role, "content": content})
        self._trim()

    def _trim(self) -> None:
        """Drop the oldest turn (user+assistant pair) when over budget."""
        min_len = 2 + int(self._has_system)  # protect system message at index 0
        first_trimmable = int(self._has_system)
        while len(self._messages) > min_len:
            total = sum(len(m["content"]) for m in self._messages)
            if total <= self._max_chars:
                break
            removed = self._messages.pop(first_trimmable)
            log.debug("History trimmed: dropped '%s' message (%d chars).",
                      removed["role"], len(removed["content"]))

    @property
    def messages(self) -> list[dict]:
        return list(self._messages)

    def __len__(self) -> int:
        return len(self._messages)


# ── Assistant ─────────────────────────────────────────────────────────────────

class Assistant:
    """
    Wires together all backends and runs the voice-assistant main loop.

    Parameters
    ----------
    recorder:   ``AudioRecorder`` — mic capture with VAD.
    stt:        ``SpeechToText``  — cloud Whisper transcription.
    llm:        ``LLMClient``     — streaming Ollama via SSE.
    tts:        ``TextToSpeech``  — Piper (or gTTS fallback).
    player:     ``PlaybackQueue`` — threaded audio playback.
    """

    def __init__(
        self,
        recorder: "AudioRecorder",
        stt: "SpeechToText",
        llm: "LLMClient",
        tts: "TextToSpeech",
        player: "PlaybackQueue",
    ) -> None:
        self._recorder = recorder
        self._stt      = stt
        self._llm      = llm
        self._tts      = tts
        self._player   = player
        self._conv     = ConversationState(settings.history_max_chars, settings.system_prompt)
        self._state    = State.IDLE

        # Set by a Ctrl+C in the SPEAKING phase to stop the current reply
        # mid-stream without exiting the session.  Press Ctrl+C again
        # (outside SPEAKING) to quit.
        self._interrupt = threading.Event()
        self._partial_reply = ""

    # ── Public entry point ────────────────────────────────────────────────────

    def run(self) -> None:
        """Block and run the assistant loop until Ctrl-C."""
        log.info("Assistant ready.  Press Ctrl-C to quit.")
        try:
            while True:
                self._turn()
        except KeyboardInterrupt:
            log.info("Interrupt received — shutting down.")
        finally:
            self._player.drain()
            self._player.stop()
            self._recorder.close()

    # ── Single conversation turn ──────────────────────────────────────────────

    def _turn(self) -> None:
        # 1. Listen
        self._set_state(State.LISTENING)
        audio_path = self._recorder.record_once()

        # 2. Transcribe
        self._set_state(State.THINKING)
        user_text = self._stt.transcribe(audio_path)
        if not user_text.strip():
            log.info("Empty transcription — skipping turn.")
            return

        log.info("User: %s", user_text)
        self._conv.add("user", user_text)

        # 3. Generate + speak (overlapped via PlaybackQueue).
        #    Ctrl+C during this phase = "stop talking" (caught here, not in run()).
        #    Ctrl+C twice rapidly: the second one fires during cleanup and
        #    propagates to run(), which exits.
        self._set_state(State.SPEAKING)
        self._interrupt.clear()
        self._partial_reply = ""
        interrupted = False
        try:
            full_reply = self._stream_and_speak(self._conv.messages)
            self._player.drain()
        except KeyboardInterrupt:
            interrupted = True
            self._interrupt.set()
            full_reply = self._partial_reply
            self._player.interrupt()
            log.info("Speech interrupted by user.")

        # 4. Record what was actually said (partial reply on interrupt).
        if full_reply.strip():
            self._conv.add("assistant", full_reply)
            log.info(
                "Assistant [%d chars]%s: %s",
                len(full_reply),
                " (interrupted)" if interrupted else "",
                full_reply[:120],
            )
        self._set_state(State.IDLE)

    # ── Streaming pipeline ────────────────────────────────────────────────────

    def _stream_and_speak(self, messages: list[dict]) -> str:
        """
        Stream LLM tokens → assemble sentences → TTS → playback queue.

        Returns the full assistant reply as a string.  Honours
        ``self._interrupt``: if it gets set (e.g. by Ctrl+C arriving while we
        were inside the player's ``drain()`` and a retry happens), the loop
        exits early.  The partial reply is published on ``self._partial_reply``
        so the outer turn handler can store it in history.
        """
        buffer     = ""
        full_text  = ""
        counter    = [0]  # mutable sentence index for unique temp filenames

        for token in self._llm.chat_stream(messages):
            if self._interrupt.is_set():
                log.debug("Interrupt flag set; stopping LLM stream early.")
                break
            buffer    += token
            full_text += token
            self._partial_reply = full_text
            buffer     = _flush_sentences(buffer, self._tts, self._player, counter)

        # Flush any remaining text (last sentence may not end with punctuation)
        if buffer.strip() and not self._interrupt.is_set():
            _synthesise_and_enqueue(buffer.strip(), self._tts, self._player, counter)

        return full_text

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _set_state(self, state: State) -> None:
        if state != self._state:
            log.info("State: %s → %s", self._state.name, state.name)
            self._state = state