"""
Streaming LLM client — calls ``POST /chat`` (SSE) on the DigitalOcean gateway.

The gateway forwards the request to ``ollama /api/chat`` with ``stream=true``
and re-emits each NDJSON chunk as an SSE ``data:`` line:

    data: {"model":"aya-expanse:8b","message":{"role":"assistant","content":"Привіт"},"done":false}
    data: {"model":"aya-expanse:8b","message":{"role":"assistant","content":"!"},"done":false}
    data: {"model":"aya-expanse:8b","done":true,"done_reason":"stop",...}

This client parses the SSE stream and yields each non-empty content fragment
so the caller can assemble sentences for incremental TTS.

Latency note
------------
First tokens from an 8B model on an H100/A100 arrive in ~200–400 ms after the
request hits the GPU.  With SSE streaming and a sentence assembler, the user
hears the first spoken sentence ~1–2 s after end-of-speech — versus 8–15 s
with a buffered (non-streaming) approach.
"""

from __future__ import annotations

import json
import logging
from typing import Iterator

import httpx

from .base import LLMClient
from ..config import settings

log = logging.getLogger(__name__)


class OllamaHttpLLM(LLMClient):
    """
    Streams tokens from the cloud ``/chat`` SSE endpoint.

    Parameters
    ----------
    client:
        A pre-configured ``httpx.Client``.  Must already carry the
        ``Authorization: Bearer <token>`` header and have ``timeout``
        set to ``httpx.Timeout(connect=10, read=None)`` (no read timeout
        — generation can take a while).
    """

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def chat_stream(self, messages: list[dict]) -> Iterator[str]:  # noqa: D102
        log.info("Streaming LLM response (%d messages in context)…", len(messages))
        token_count = 0

        with self._client.stream(
            "POST",
            f"{settings.cloud_url}/chat",
            json={"messages": messages},
            timeout=httpx.Timeout(connect=10.0, read=None, write=30.0, pool=5.0),
        ) as response:
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                log.error("LLM request failed: %s", exc)
                raise

            for raw_line in response.iter_lines():
                if not raw_line.startswith("data: "):
                    continue

                payload = raw_line[len("data: "):]
                if not payload.strip():
                    continue

                try:
                    obj = json.loads(payload)
                except json.JSONDecodeError:
                    log.debug("Non-JSON SSE line ignored: %r", payload)
                    continue

                token: str = obj.get("message", {}).get("content", "")
                if token:
                    token_count += 1
                    yield token

                if obj.get("done"):
                    log.info("LLM stream finished (%d tokens).", token_count)
                    break