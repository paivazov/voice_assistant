# Deploying the Backend Service

The deployment guide lives in the **`voice_assistant_backend_service`** project:

```
voice_assistant_backend_service/docs/DEPLOY.md
```

That guide covers: creating a small DigitalOcean droplet (no GPU — the gateway
runs no models), getting a hostname, deploying the FastAPI service with systemd,
HTTPS via Caddy, pointing the Pi at it, and the security checklist.

## What actually answers a question

The Pi never talks to a model directly. It talks to the gateway, which forwards
to hosted APIs:

```
Pi ──HTTPS+Bearer──► gateway droplet ──► Groq Whisper      (speech → text)
                                    └──► OpenRouter        (text → reply)
```

The provider keys live only on the droplet, so they are rotated there rather
than on every device in the field. Which model answers is set by `LLM_MODEL` in
the gateway's `.env` — changing it is an edit and a restart, with no change on
the Pi, because the client only ever sees the gateway's own SSE envelope.

See `voice_assistant_backend_service/docs/ARCHITECTURE.md` for the wire format
and the streaming details.
