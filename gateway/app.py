"""
Voice Assistant cloud gateway — DigitalOcean GPU Droplet.

Exposes three endpoints over HTTPS (Caddy/nginx terminates TLS):

    POST /transcribe   — upload a WAV file, get back recognised text
    POST /chat         — send a message list, get back SSE token stream
    GET  /healthz      — liveness + readiness probe

All endpoints require ``Authorization: Bearer <API_TOKEN>``.

Deploy
------
See ``docs/DEPLOY_LLM.md`` for the full setup guide (Ollama, systemd, Caddy).

Quick start (development, no TLS):

    export API_TOKEN=dev-token-change-me
    uvicorn gateway.app:app --host 127.0.0.1 --port 8080 --reload

Environment variables
---------------------
API_TOKEN   (required) — bearer token checked on every request
LLM_MODEL   (optional) — Ollama model name, default: aya-expanse:8b
STT_LANG    (optional) — faster-whisper language hint, default: uk
OLLAMA_URL  (optional) — Ollama base URL, default: http://127.0.0.1:11434
"""

from __future__ import annotations

import logging
import os
import tempfile
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, Header, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from faster_whisper import WhisperModel

log = logging.getLogger("gateway")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# ── Configuration ─────────────────────────────────────────────────────────────

_API_TOKEN   = os.environ.get("API_TOKEN", "")
_LLM_MODEL   = os.environ.get("LLM_MODEL", "aya-expanse:8b")
_STT_LANG    = os.environ.get("STT_LANG", "uk")
_OLLAMA_URL  = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
_WHISPER_DEVICE    = os.environ.get("WHISPER_DEVICE", "cuda")
_WHISPER_COMPUTE   = os.environ.get("WHISPER_COMPUTE", "int8_float16")
_WHISPER_MODEL     = os.environ.get("WHISPER_MODEL", "large-v3")

if not _API_TOKEN:
    raise RuntimeError("API_TOKEN environment variable is required but not set.")

# ── Shared resources ──────────────────────────────────────────────────────────

_whisper: WhisperModel | None = None
_http_client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN001
    """Load models and create the HTTP client on startup; release on shutdown."""
    global _whisper, _http_client

    log.info(
        "Loading Whisper '%s' on %s (%s)…",
        _WHISPER_MODEL, _WHISPER_DEVICE, _WHISPER_COMPUTE,
    )
    t0 = time.monotonic()
    _whisper = WhisperModel(_WHISPER_MODEL, device=_WHISPER_DEVICE, compute_type=_WHISPER_COMPUTE)
    log.info("Whisper ready in %.1f s.", time.monotonic() - t0)

    _http_client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=None))
    log.info("HTTP client ready; Ollama URL = %s", _OLLAMA_URL)

    yield  # ← application runs

    await _http_client.aclose()
    log.info("Gateway shut down cleanly.")


app = FastAPI(title="Voice Assistant Gateway", lifespan=lifespan)

# ── Auth helper ───────────────────────────────────────────────────────────────

def _require_auth(authorization: str) -> None:
    if authorization != f"Bearer {_API_TOKEN}":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token.")


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/healthz", summary="Liveness + readiness probe")
def healthz() -> dict:
    """Return OK once Whisper is loaded and Ollama is reachable."""
    return {
        "ok": True,
        "whisper_model": _WHISPER_MODEL,
        "llm_model": _LLM_MODEL,
        "device": _WHISPER_DEVICE,
    }


@app.post("/transcribe", summary="Transcribe an audio file")
async def transcribe(
    file: UploadFile,
    authorization: str = Header(default=""),
) -> dict:
    """
    Accept a WAV upload and return the transcribed text.

    Response body: ``{"text": "...", "lang": "uk"}``
    """
    _require_auth(authorization)
    assert _whisper is not None, "Whisper not loaded"

    # Write to a temp file so faster-whisper can read it
    audio_bytes = await file.read()
    suffix = "." + (file.filename or "audio.wav").rsplit(".", 1)[-1]

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    t0 = time.monotonic()
    try:
        segments, info = _whisper.transcribe(
            tmp_path,
            language=_STT_LANG,
            beam_size=5,
        )
        text = "".join(s.text for s in segments).strip()
    finally:
        os.unlink(tmp_path)

    elapsed = time.monotonic() - t0
    log.info(
        "Transcribed %.1f KB in %.2f s (lang=%s, p=%.2f): %r",
        len(audio_bytes) / 1024,
        elapsed,
        info.language,
        info.language_probability,
        text[:80],
    )
    return {"text": text, "lang": info.language}


@app.post("/chat", summary="Stream a chat completion via SSE")
async def chat(
    payload: dict,
    authorization: str = Header(default=""),
) -> StreamingResponse:
    """
    Forward a message list to Ollama and stream the reply as Server-Sent Events.

    Request body: ``{"messages": [{"role": "user", "content": "..."}]}``

    Each SSE event is a raw Ollama JSON chunk:

        data: {"model":"...", "message":{"role":"assistant","content":"token"}, "done":false}
        data: {"model":"...", "done":true, "done_reason":"stop", ...}
    """
    _require_auth(authorization)
    assert _http_client is not None, "HTTP client not initialised"

    messages = payload.get("messages", [])
    if not messages:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="messages is required.")

    async def _sse_generator() -> AsyncIterator[str]:
        async with _http_client.stream(
            "POST",
            f"{_OLLAMA_URL}/api/chat",
            json={"model": _LLM_MODEL, "messages": messages, "stream": True},
            timeout=httpx.Timeout(connect=5.0, read=None),
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.strip():
                    yield f"data: {line}\n\n"

    return StreamingResponse(_sse_generator(), media_type="text/event-stream")