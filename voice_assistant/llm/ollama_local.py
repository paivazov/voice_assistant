"""
Local Ollama LLM client — connects directly to a running Ollama instance.

Use this for development/testing on a laptop where Ollama is running locally.
No cloud gateway, no bearer token required.

Prerequisites
-------------
1. Install Ollama: https://ollama.com/download
2. Pull the model:  ollama pull aya-expanse:8b
3. Ollama runs automatically as a service after install; verify with:
       ollama list

Configuration (.env)
--------------------
    USE_LOCAL_LLM=true
    OLLAMA_BASE_URL=http://localhost:11434   # default, change if Ollama is remote
    LLM_MODEL=aya-expanse:8b                # any model you have pulled

Streaming behaviour
-------------------
The ``ollama`` SDK streams chunks synchronously; each chunk is a
``ChatResponse`` object with a ``.message.content`` attribute.  We yield
each non-empty content fragment so the sentence assembler in
``assistant.py`` can start TTS as soon as the first sentence is complete.
"""

from __future__ import annotations

import logging
from typing import Iterator

from .base import LLMClient
from ..config import settings

log = logging.getLogger(__name__)


class LocalOllamaLLM(LLMClient):
    """
    Streams tokens directly from a local Ollama instance.

    Parameters
    ----------
    model:
        Ollama model tag (e.g. ``"aya-expanse:8b"``).  Defaults to
        ``settings.llm_model``.
    base_url:
        Ollama base URL.  Defaults to ``settings.ollama_base_url``
        (``http://localhost:11434``).
    """

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
    ) -> None:
        try:
            import ollama  # noqa: PLC0415 — imported here to keep the dep optional
            self._ollama = ollama
        except ImportError as exc:
            raise ImportError(
                "ollama package not installed.  "
                "Install it with:  uv sync --extra local  "
                "(or:  pip install ollama)"
            ) from exc

        self._model   = model    or settings.llm_model
        self._base_url = base_url or settings.ollama_base_url

        # Pre-create a client so the host is fixed at construction time
        self._client = self._ollama.Client(host=self._base_url)

        log.info(
            "LocalOllamaLLM ready — model=%s  url=%s",
            self._model,
            self._base_url,
        )

    def chat_stream(self, messages: list[dict]) -> Iterator[str]:  # noqa: D102
        log.info(
            "Streaming local LLM response (%d messages in context)…",
            len(messages),
        )
        token_count = 0

        stream = self._client.chat(
            model=self._model,
            messages=messages,
            stream=True,
        )

        for chunk in stream:
            # ollama SDK ≥ 0.4 returns typed ChatResponse objects
            try:
                content: str = chunk.message.content or ""
            except AttributeError:
                # Older SDK versions returned dicts
                content = chunk.get("message", {}).get("content", "")  # type: ignore[union-attr]

            if content:
                token_count += 1
                yield content

        log.info("Local LLM stream finished (%d tokens).", token_count)