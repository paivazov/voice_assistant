# Startup Sequence

What happens between "the box gets power" and "the box says
*Привіт! Про що поговоримо?*" — and how the two systemd units stay out of each
other's way.

Implemented in [`voice_assistant/startup.py`](../voice_assistant/startup.py).

---

## The problem it solves

The box runs two independent services:

| Unit | Owns |
|---|---|
| `voice-assistant.service` | mic, speaker, STT/LLM/TTS pipeline |
| `wifi-connecting-service.service` | connectivity monitoring, hotspot, captive portal, **and the same speaker** |

Started naively, they race:

* On a box that has never been onboarded, the assistant comes up, finds no
  network, and crash-loops on the first cloud call — while the Wi-Fi service is
  mid-sentence explaining how to join `VoiceBox-Setup`. Two voices, one speaker.
* Even when it works, the user gets **no audible signal** that the box is ready.
  Silence means "booting", "broken", and "listening" all at once.

The startup orchestrator gives the assistant one explicit boot gate that resolves
both.

---

## The sequence

```
                      power on
                          │
        ┌─────────────────┴─────────────────┐
        │ voice-assistant.service           │  wifi-connecting-service.service
        │  (starts immediately)             │   (starts immediately)
        ▼                                   ▼
   startup.preflight()                 Supervisor.run()
        │                                   │
        ▼                                   ▼
   is_online()? ──── yes ──┐           is_online()? ── yes ─► keep monitoring,
        │                  │                │               stay silent
        │ no               │                │ no
        ▼                  │                ▼
   wait quietly,           │           start hotspot
   re-probe every 5 s      │           speak the Ukrainian prompt
   (SILENT — the Wi-Fi     │           serve the captive portal
    service is talking)    │                │
        │                  │           user submits SSID + password
        │                  │                │
        │ ◄────────────────┼────────────────┘ box is online
        ▼                  │                  ("Успішно під'єднано",
   report_gateway_health() │                   hotspot torn down)
        │                  │
        ▼ ◄────────────────┘
   build VAD / recorder / STT / LLM / TTS / player
        │
        ▼
   startup.greet()  →  🔊 "Привіт! Про що поговоримо?"
        │
        ▼
   Assistant.run()  →  IDLE → LISTENING → THINKING → SPEAKING → …
```

The two services never coordinate directly — no IPC, no lock file, no shared
state. They agree because they read **the same connectivity signal** and their
speech windows are complementary: the Wi-Fi service only speaks while offline,
the assistant only speaks once online.

---

## Design decisions

### The gate runs before any backend is built

`preflight()` is the first thing `__main__` does after config validation. A box
waiting for onboarding therefore holds no PyAudio stream and no Piper model in
RAM — which matters on a Pi 3 with ~900 MB.

### Silence while offline is deliberate

The obvious "improvement" is to greet the user immediately so they know the box
is alive. It is wrong: the Wi-Fi service is already speaking, in the same voice,
through the same speaker. Overlapping the two produces noise, not reassurance.
The greeting is the signal that the box is *usable*, not merely powered.

### Two accepted pieces of connectivity evidence

`is_online()` returns True if **either** holds:

1. **The cloud gateway's TCP port answers.** Definitive — it is the only host
   the assistant actually needs. This is also what makes a LAN-hosted gateway
   work on a network with no internet uplink (see [Testing](#testing-against-a-lan-gateway)),
   where NetworkManager would report `limited` and the box would wait forever.
2. **NetworkManager reports `CONNECTIVITY=full`.** This is the *exact* check
   `wifi_connecting_service/network/nmcli.py` makes, so the two services can
   never disagree about whether the box is online.

In full-local mode (`USE_LOCAL_STT=true` **and** `USE_LOCAL_LLM=true`) the gate
short-circuits to True — nothing off-box is needed.

### A sick gateway does not block boot

`report_gateway_health()` calls `GET /healthz` and **logs only**. "No Wi-Fi" and
"gateway down" produce the same symptom (the assistant does not answer) but need
different fixes, so the boot log names which one it is. Refusing to start on an
unhealthy gateway would leave the box silent with no explanation, and the Wi-Fi
service would not raise a hotspot either — the box *is* online.

### `network.target`, not `network-online.target`

The classic unit ordering is `After=network-online.target`. On this box it is a
deadlock: a box that has never been onboarded never reaches
`network-online.target`, so the assistant would be dead exactly when the user
most needs to hear it. The unit orders on `network.target` and starts
immediately; `startup.py` does the waiting in-process, where it can log progress
and be interrupted.

### Network drops after boot are handled by restart

If Wi-Fi drops mid-conversation, the cloud call raises, the process exits, and
`Restart=always` drops it straight back into `preflight()` — which waits for the
Wi-Fi service to re-onboard the box, then greets the user again. The boot gate
doubles as the drop-recovery gate, with no in-loop retry logic to get wrong.

---

## Configuration

All keys are optional; defaults are shown.

| Variable | Default | Description |
|---|---|---|
| `STARTUP_GREETING` | `Привіт! Про що поговоримо?` | Spoken once the assistant is ready. Empty string = start silently. |
| `STARTUP_WAIT_FOR_NETWORK` | `true` | Block at startup until the box is online. `false` starts immediately regardless. |
| `STARTUP_NETWORK_TIMEOUT_S` | `0` | Give up waiting after N seconds and start anyway. `0` = wait indefinitely (correct for an appliance that is useless offline). |
| `STARTUP_PROBE_INTERVAL_S` | `5` | Seconds between connectivity probes while waiting. |
| `STARTUP_PROBE_TIMEOUT_S` | `3` | Timeout for a single connectivity / health probe. |

While waiting, progress is logged once a minute rather than once per probe, so a
box left unconfigured overnight does not fill the journal.

---

## Install both units

```bash
cd /home/pi/voice_assistant

# Wi-Fi onboarding (root: nmcli, dnsmasq, port 80) — see WIFI_SETUP.md
sudo cp deploy/wifi-connecting-service.service /etc/systemd/system/

# Voice assistant
sudo cp deploy/voice-assistant.service /etc/systemd/system/

# Both units ship with User=pi and /home/pi/voice_assistant paths — fix them if
# your checkout lives elsewhere:
sudo sed -i 's#/home/pi/voice_assistant#'"$PWD"'#g' \
    /etc/systemd/system/voice-assistant.service \
    /etc/systemd/system/wifi-connecting-service.service
sudo sed -i "s/^User=pi$/User=$USER/" /etc/systemd/system/voice-assistant.service

# The assistant plays and records through the user session's PipeWire, which
# must exist at boot with nobody logged in:
sudo loginctl enable-linger "$USER"

sudo systemctl daemon-reload
sudo systemctl enable --now wifi-connecting-service voice-assistant
```

`voice-assistant.service` declares `Wants=wifi-connecting-service.service`, so
enabling the assistant pulls the onboarding service in. It is `Wants=`, not
`Requires=`, so a box without the Wi-Fi service still starts.

Watch the boot sequence:

```bash
journalctl -u voice-assistant -u wifi-connecting-service -f
```

---

## What the boot log looks like

**Already online:**

```
INFO voice_assistant.startup: Startup: already online.
INFO voice_assistant.startup: Startup: gateway healthy — {'ok': True, 'whisper_model': 'base', ...}
INFO voice_assistant.__main__: STT: CloudWhisperSTT → http://192.168.50.181:8080
INFO voice_assistant.__main__: TTS: PiperTTS (model=voices/uk_UA-ukrainian_tts-medium.onnx)
INFO voice_assistant.startup: Startup: greeting — 'Привіт! Про що поговоримо?'
INFO voice_assistant.assistant: Assistant ready.  Press Ctrl-C to quit.
```

On a **cold boot** expect the greeting roughly 90 s after power-on, most of it
spent inside PortAudio's first `open()` while the USB mic enumerates and
PipeWire claims it — measured at 69 s on the Pi 3 sandbox box, versus 0.4 s on a
warm `systemctl restart`. That wait is the audio stack settling, not the gate:
the gate itself logs "already online" within a second or two. The greeting stays
*after* the recorder is built on purpose — it means "I am ready to listen", and
a greeting that arrives before the mic works would be a lie.

**Offline at boot, onboarded by the Wi-Fi service:**

```
INFO voice_assistant.startup: Startup: offline — waiting for the Wi-Fi onboarding
     service to connect the box (no timeout).  Staying silent so it can speak its prompt.
INFO voice_assistant.startup: Startup: still offline after 60 s — waiting.
      … (wifi-connecting-service: hotspot up, prompt spoken, portal served) …
INFO voice_assistant.startup: Startup: online after 96 s.
INFO voice_assistant.startup: Startup: gateway healthy — {...}
INFO voice_assistant.startup: Startup: greeting — 'Привіт! Про що поговоримо?'
```

---

## Testing against a LAN gateway

For an end-to-end test without a cloud droplet, run the backend service on a
development machine on the same network and point the Pi at it.

On the dev machine (`voice_assistant_backend_service`):

```bash
API_TOKEN=dev-token-local-test \
WHISPER_MODEL=base WHISPER_DEVICE=cpu WHISPER_COMPUTE=int8 \
OLLAMA_URL=http://127.0.0.1:11434 \
  uvicorn app:app --host 0.0.0.0 --port 8080     # 0.0.0.0 so the Pi can reach it
```

On the Pi, in `.env`:

```ini
CLOUD_URL=http://<dev-machine-lan-ip>:8080
API_TOKEN=dev-token-local-test
```

This is exactly the case the gateway-TCP probe exists for: the box may have no
internet uplink at all, but the gateway answers, so `is_online()` says yes and
the assistant starts.

Exercise the offline branch without unplugging anything:

```bash
# Point at an unroutable address → gate blocks, logs, never greets
CLOUD_URL=http://192.0.2.1:8080 STARTUP_NETWORK_TIMEOUT_S=20 \
  .venv/bin/python -m voice_assistant
```

Unit tests for the gate (no network, no audio):

```bash
uv run pytest tests/test_startup.py
```

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Box never greets, log stuck on "still offline" | The gate is working; the box genuinely has no route to `CLOUD_URL`. Check `nmcli general` and that the gateway is listening on `0.0.0.0`, not `127.0.0.1`. |
| Greeting plays but the assistant is deaf afterwards | Greeting and capture share the audio device. Confirm `arecord -l` sees the mic and the unit's `User=` is in the `audio` group. |
| `Ambient RMS = 0.0` and every transcription empty, but `arecord -D default …` records fine | The service's capture stream went silent while PipeWire suspended or reassigned the source — seen after the box spent a long stretch restart-looping against a dead gateway. `sudo systemctl restart voice-assistant` restores it; check the ambient RMS in the restart's log to confirm. |
| Greeting is skipped, log says "could not speak the greeting" | Piper model path wrong or voice missing — see `PIPER_MODEL` in `.env`. Non-fatal by design. |
| Both services speak at once | The assistant was started with `STARTUP_WAIT_FOR_NETWORK=false`. Leave it `true` on a real box. |
| Assistant restarts every few seconds | Not a startup issue — a cloud call is failing. `journalctl -u voice-assistant -n 50` shows the traceback before each restart. |
| `OSError: [Errno -9997] Invalid sample rate` under systemd | The service cannot see the user session's PipeWire, so ALSA's `default` fell through to raw hw. Run `sudo loginctl enable-linger <user>`; the shipped unit exports `XDG_RUNTIME_DIR`/`PULSE_SERVER` itself. |
| Long silence before the greeting on a cold boot | Expected — see the timing note above. Confirm with `journalctl -u voice-assistant -b`: the gap sits between "Audio configured" and "Calibrating". |
| `systemctl stop` takes 15 s | The assistant was mid-reply; the first SIGINT only stops the reply. systemd escalates after `TimeoutStopSec`. Harmless. |
