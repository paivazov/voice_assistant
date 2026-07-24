# Running on Raspberry Pi 4 (4 GB)

The Pi handles **audio I/O, VAD, and local TTS (Piper)**; transcription and the
LLM run in the cloud (see `voice_assistant_backend_service/docs/DEPLOY.md`).

---

## 1. OS

1. Flash **Raspberry Pi OS (64-bit, Bookworm)** with Raspberry Pi Imager.
2. In Imager's settings: set hostname, enable SSH, configure Wi-Fi + locale.
3. Boot, then:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   ```

---

## 2. Audio hardware

Use a **USB microphone** (the Pi has no analog mic in) and a USB/3.5 mm speaker.

```bash
arecord -l            # list capture devices — note card,device
aplay -l              # list playback devices
arecord -d 3 -f cd test.wav && aplay test.wav   # record 3 s and play back
```

If levels are off, set the default device and gain in `~/.asoundrc` /
`alsamixer`. Confirm a clean recording before going further.

---

## 3. System dependencies

```bash
sudo apt install -y python3 python3-venv portaudio19-dev ffmpeg \
                    libsndfile1 git
```

`portaudio19-dev` is required for PyAudio to build; `ffmpeg`/`libsndfile1` for
audio handling.

---

## 4. Project + uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
git clone <your-repo-url> voice_assistant && cd voice_assistant
uv sync
```

> Note: this project's dependency list currently includes `faster-whisper`
> (used for *local* STT). With STT moved to the cloud you can drop it from the
> Pi install to save space and build time — keep only `pyaudio`, `httpx`,
> `webrtcvad`, and the Piper bits. See `ROADMAP.md` Phase 1.

---

## 5. Piper TTS (local, Ukrainian)

Piper is a fast offline neural TTS that runs well on the Pi 4 CPU.

```bash
# Install the runtime
uv pip install piper-tts          # or: pip install piper-tts

# Download a Ukrainian voice (model + config) into ./voices/
mkdir -p voices && cd voices
# Browse voices at https://huggingface.co/rhasspy/piper-voices (uk_UA/*)
# e.g. uk_UA-ukrainian_tts-medium  → fetch the .onnx and .onnx.json
cd ..

# Smoke test
echo "Привіт, я твій голосовий помічник." | \
  piper --model voices/uk_UA-...-medium.onnx --output_file hello.wav
aplay hello.wav
```

Piper voices: `https://huggingface.co/rhasspy/piper-voices` (look under `uk/uk_UA`).

---

## 6. Configure

Create `.env` in the project root:

```ini
CLOUD_URL=https://voice.example.com
API_TOKEN=CHANGE_ME_LONG_RANDOM
LOCALE=uk
PIPER_MODEL=voices/uk_UA-ukrainian_tts-medium.onnx
VAD_AGGRESSIVENESS=2          # webrtcvad 0..3 (higher = more aggressive)
SILENCE_HANGOVER_MS=700       # end utterance after this much non-speech
MAX_UTTERANCE_S=15
```

---

## 7. Run

```bash
uv run python -m voice_assistant
```

Expected flow: speak → VAD ends the utterance → audio goes to the cloud →
transcript → LLM tokens stream back → Piper speaks the reply sentence-by-sentence.

---

## 8. Autostart on boot (systemd)

`/etc/systemd/system/voice_assistant.service`:
```ini
[Unit]
Description=Voice Assistant
After=network-online.target sound.target
Wants=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/voice_assistant
ExecStart=/home/pi/.local/bin/uv run python -m voice_assistant
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now voice_assistant
journalctl -u voice_assistant -f      # watch logs
```

---

## 9. Wi-Fi onboarding (headless setup)

So a customer can connect the box to their home Wi-Fi without a screen or
keyboard, install the **Wi-Fi onboarding service**. It uses NetworkManager
(default on Bookworm) and runs in the same venv:

```bash
cd /home/pi/voice_assistant
uv sync --extra wifi --extra pi      # fastapi/uvicorn/jinja2 + Piper (offline prompt)

# Captive-portal DNS hijack → the form pops up automatically on join
sudo cp deploy/nm-dnsmasq-redirect.conf \
        /etc/NetworkManager/dnsmasq-shared.d/redirect.conf
sudo systemctl restart NetworkManager

# Autostart (runs as root: nmcli + dnsmasq + port 80)
sudo cp deploy/wifi-connecting-service.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wifi-connecting-service
```

Set `PIPER_MODEL` in `.env` so the offline prompt can be spoken. Full details,
config keys, and troubleshooting are in [`WIFI_SETUP.md`](WIFI_SETUP.md).

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---------|--------------------|
| PyAudio fails to build | `portaudio19-dev` missing → `sudo apt install portaudio19-dev`. |
| No audio captured | Wrong ALSA device → check `arecord -l`, set default in `~/.asoundrc`. |
| Choppy/glitchy speech | Run Piper output through a small playback buffer/queue; use a `-medium` not `-high` voice. |
| Recording never stops | Tune `VAD_AGGRESSIVENESS` up and lower `SILENCE_HANGOVER_MS`. |
| 401 from cloud | `API_TOKEN` mismatch with the gateway. |
| Long pause before reply | Confirm SSE streaming is on and TTS is incremental (per sentence), not buffered. |
| High CPU / thermal throttle | Add a heatsink/fan; keep STT+LLM off the Pi (they are, by design). |
