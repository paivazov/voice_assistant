# Deploying the LLM + STT on a DigitalOcean GPU droplet

Goal: a single HTTPS endpoint the Raspberry Pi can call for **transcription** and
**streaming chat**, backed by GPU-accelerated faster-whisper and Ollama.

> **Cost note.** DigitalOcean GPU Droplets (NVIDIA) are billed per hour and are
> not cheap. For an 8B model you need only modest VRAM (~6–10 GB). Develop the
> gateway on a cheap CPU droplet first, then **power the GPU droplet on only when
> testing/using it** — `ollama` keeps the model in VRAM while running. Snapshot
> the droplet so you can recreate it instead of paying 24/7.

---

## 0. Pick the model

For Ukrainian-first, multilingual quality:
- **`aya-expanse:8b`** — Cohere's multilingual model, strong on Ukrainian. *Default.*
- Alternatives: `qwen2.5:7b-instruct`, `llama3.1:8b`. Test a couple with real
  prompts and pick by quality/latency.

---

## 1. Create the droplet

1. DigitalOcean → Create → **GPU Droplet** (or "Droplets" → GPU plan).
2. Choose the smallest GPU plan that fits an 8B model.
3. Image: the DO **AI/ML GPU image** if offered (ships NVIDIA drivers + CUDA),
   otherwise Ubuntu 22.04/24.04 and install drivers yourself.
4. Add your SSH key. Create.

```bash
ssh root@<DROPLET_IP>
nvidia-smi          # confirm the GPU + driver are visible
```

If `nvidia-smi` fails on a plain Ubuntu image:
```bash
apt update && apt install -y ubuntu-drivers-common
ubuntu-drivers autoinstall && reboot
```

---

## 2. Install Ollama

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull aya-expanse:8b
```

Bind Ollama to **localhost only** (the gateway proxies it; do not expose it):
```bash
mkdir -p /etc/systemd/system/ollama.service.d
cat >/etc/systemd/system/ollama.service.d/override.conf <<'EOF'
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_KEEP_ALIVE=30m"
EOF
systemctl daemon-reload && systemctl restart ollama
curl http://127.0.0.1:11434/api/tags   # sanity check
```

---

## 3. Gateway service (FastAPI)

One small app exposing `/transcribe`, `/chat` (SSE), `/healthz`, all guarded by a
bearer token.

```bash
apt install -y python3-venv ffmpeg
adduser --system --group voice_assistant
mkdir -p /opt/gateway && cd /opt/gateway
python3 -m venv .venv && . .venv/bin/activate
pip install fastapi uvicorn[standard] faster-whisper httpx python-multipart
```

`/opt/gateway/app.py`:
```python
import os, httpx
from fastapi import FastAPI, UploadFile, Header, HTTPException
from fastapi.responses import StreamingResponse
from faster_whisper import WhisperModel

TOKEN = os.environ["API_TOKEN"]
MODEL = os.environ.get("LLM_MODEL", "aya-expanse:8b")
LOCALE = os.environ.get("STT_LANG", "uk")

app = FastAPI()
# GPU Whisper: large-v3 is feasible on GPU; int8_float16 saves VRAM.
stt = WhisperModel("large-v3", device="cuda", compute_type="int8_float16")

def auth(h): 
    if h != f"Bearer {TOKEN}": raise HTTPException(401, "bad token")

@app.get("/healthz")
def healthz(): return {"ok": True, "model": MODEL}

@app.post("/transcribe")
async def transcribe(file: UploadFile, authorization: str = Header("")):
    auth(authorization)
    path = f"/tmp/{file.filename}"
    open(path, "wb").write(await file.read())
    segments, info = stt.transcribe(path, language=LOCALE, beam_size=5)
    return {"text": "".join(s.text for s in segments), "lang": info.language}

@app.post("/chat")
async def chat(payload: dict, authorization: str = Header("")):
    auth(authorization)
    async def gen():
        async with httpx.AsyncClient(timeout=None) as c:
            async with c.stream("POST", "http://127.0.0.1:11434/api/chat",
                                 json={"model": MODEL,
                                       "messages": payload["messages"],
                                       "stream": True}) as r:
                async for line in r.aiter_lines():
                    if line.strip():
                        yield f"data: {line}\n\n"     # forward Ollama JSON as SSE
    return StreamingResponse(gen(), media_type="text/event-stream")
```

systemd unit `/etc/systemd/system/gateway.service`:
```ini
[Unit]
Description=Voice Assistant gateway
After=network.target ollama.service

[Service]
User=voice_assistant
Environment="API_TOKEN=CHANGE_ME_LONG_RANDOM"
Environment="LLM_MODEL=aya-expanse:8b"
Environment="STT_LANG=uk"
WorkingDirectory=/opt/gateway
ExecStart=/opt/gateway/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8080
Restart=on-failure

[Install]
WantedBy=multi-user.target
```
```bash
systemctl daemon-reload && systemctl enable --now gateway
```

---

## 4. HTTPS + firewall (Caddy)

Caddy gives automatic Let's Encrypt TLS. Point a domain (or use a free dynamic
DNS host) at the droplet IP.

```bash
apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
apt update && apt install -y caddy
```

`/etc/caddy/Caddyfile`:
```
voice.example.com {
    reverse_proxy 127.0.0.1:8080
}
```
```bash
systemctl restart caddy
```

Firewall — only SSH + HTTPS public; Ollama and the gateway stay internal:
```bash
ufw allow OpenSSH
ufw allow 443/tcp
ufw enable
```

---

## 5. Test end to end (from your laptop)

```bash
TOKEN=CHANGE_ME_LONG_RANDOM
curl https://voice.example.com/healthz

curl -X POST https://voice.example.com/transcribe \
  -H "Authorization: Bearer $TOKEN" -F file=@sample.wav

curl -N -X POST https://voice.example.com/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Привіт! Як справи?"}]}'
```

You should see SSE `data:` lines stream the reply token-by-token.

---

## Security checklist

- [ ] `API_TOKEN` is long and random; rotate if leaked.
- [ ] Ollama bound to `127.0.0.1` — verify `ss -ltnp | grep 11434` shows localhost.
- [ ] `ufw` enabled; port 11434 and 8080 **not** in the allow list.
- [ ] TLS via Caddy (valid cert); no plaintext token over HTTP.
- [ ] `systemctl status ollama gateway caddy` all active; `Restart=on-failure` set.
- [ ] Snapshot the droplet; power off the GPU when idle to control cost.
