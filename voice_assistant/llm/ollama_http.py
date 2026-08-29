"""
Streaming LLM client — calls ``POST /chat`` (SSE) on the cloud gateway.

The gateway re-emits its upstream provider's token stream as SSE ``data:``
lines in this envelope:

    data: {"message":{"role":"assistant","content":"Привіт"},"done":false}
    data: {"message":{"role":"assistant","content":"!"},"done":false}
    data: {"done":true,"done_reason":"stop"}

This client parses that stream and yields each non-empty content fragment so the
caller can assemble sentences for incremental TTS.

Naming note
-----------
The envelope above is Ollama's NDJSON shape, which is where the class name comes
from.  The gateway no longer runs Ollama — it proxies a hosted provider — but the
format was kept deliberately: it is the contract between Pi and gateway, and
holding it fixed meant the provider could change with **no code change on the
device**.  The name describes the wire format, not the backend.

Termination
-----------
The loop below exits only on ``done``, and the stream is opened with
``read=None`` — no read timeout.  The gateway therefore guarantees a terminating
``done`` event even when its upstream fails; see ``docs/ARCHITECTURE.md`` §7 in
the backend repo.  Do not relax that guarantee on either side without also giving
this loop a timeout, or a provider hiccup will wedge the assistant in THINKING.

Latency note
------------
First tokens arrive ~200–500 ms after the request reaches the provider.  With SSE
streaming and a sentence assembler, the user hears the first spoken sentence
~1–2 s after end-of-speech — versus 8–15 s with a buffered (non-streaming)
approach.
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