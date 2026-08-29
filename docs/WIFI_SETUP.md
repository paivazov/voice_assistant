# Wi-Fi Onboarding Service

How a customer connects a fresh, headless box to their home Wi-Fi — with no
screen or keyboard — using a phone or laptop.

The service lives in the top-level **`wifi_connecting_service/`** package and
runs in the same uv virtualenv as the voice assistant.

---

## Purpose

On boot (and any time Wi-Fi later drops) the box checks whether it is online.
If it stays offline for `WIFI_OFFLINE_CONFIRM_S` (45 s by default), it:

1. Raises its own Wi-Fi hotspot (`VoiceBox-Setup` by default).
2. Speaks a Ukrainian prompt asking the user to join that network.
3. Serves a captive-portal web form where the user picks their home network and
   enters the password.
4. On a **verified** connection, says *"Успішно під'єднано"*, then tears down the
   web server and hotspot.

If the box is already online at boot, the service stays quiet and the voice
assistant starts normally.

The assistant's side of this handshake — waiting silently while onboarding is in
progress, then greeting the user — lives in [`STARTUP.md`](STARTUP.md).

---

## Flow

```
       boot / Wi-Fi drop
              │
              ▼
      ┌───────────────┐   online   ┌──────────────────────────┐
      │ is_online() ? │ ─────────► │ keep monitoring (no AP)   │
      └───────────────┘            │ → voice assistant runs    │
              │ offline for        └──────────────────────────┘
              │ WIFI_OFFLINE_CONFIRM_S (45 s) — see below
              ▼
   start hotspot (nmcli)
   speak offline prompt (Piper, offline)
   serve captive portal at http://10.42.0.1/
              │
   user joins "VoiceBox-Setup" → DNS hijack → form pops up
   user selects SSID + password → POST /api/connect
              │ success (internet verified)
              ▼
   speak "Успішно під'єднано"
   stop web server + hotspot → back to monitoring
```

### Why offline has to be *confirmed*

The unit is ordered `After=NetworkManager.service`, but that only means NM's
process has started — not that Wi-Fi has associated. Measured on the sandbox
Pi 3: NM started at `12:45:21.5`, wlan0 did not have a route until
`12:45:26.1`, and `CONNECTIVITY=full` came later still. Acting on the first
reading would tear down working Wi-Fi and raise the hotspot **on every boot**.

So the supervisor requires the box to read offline continuously for
`WIFI_OFFLINE_CONFIRM_S` before onboarding, and resets the window the moment it
sees connectivity return:

```
Offline — confirming for 45 s before raising the hotspot.
Back online (ASUS) before the confirmation window elapsed — no onboarding needed.
```

The same window absorbs transient blips during normal operation. Set it to `0`
to onboard on the first offline reading.

The captive portal appears automatically because NetworkManager's shared-mode
dnsmasq is configured (see install step 3) to resolve **every** domain to the
gateway, and the web server redirects all unknown paths — including the OS
connectivity-check URLs (`/generate_204`, `/hotspot-detect.html`, …) — to the
form.

---

## Architecture

Same strategy-pattern + dependency-injection style as the assistant. Concrete
pieces are wired only in `__main__.py`.

```
wifi_connecting_service/
  __main__.py        ← composition root; --server-only dev mode
  supervisor.py      ← Supervisor: connectivity monitor + onboarding lifecycle
  server.py          ← FastAPI app factory + captive-portal routes
  config.py          ← WifiSettings (pydantic-settings, WIFI_* env, shared .env)
  messages.py        ← Ukrainian spoken/UI strings
  voice.py           ← speak(): reuses voice_assistant TTS + PlaybackQueue
  network/
    base.py          ← NetworkBackend ABC + Network / ConnectResult
    nmcli.py         ← NmcliBackend (NetworkManager, real, on the Pi)
    mock.py          ← MockBackend (in-memory, for laptop dev)
  templates/index.html
  static/{styles.css, app.js}
deploy/
  wifi-connecting-service.service   ← systemd unit
  voice-assistant.service           ← the assistant's unit (ordered after this one)
  nm-dnsmasq-redirect.conf          ← DNS-hijack drop-in
```

> **Spoken prompt needs Piper.** The first prompt plays while the box is
> offline, so it can only be spoken by the offline Piper backend. Set
> `PIPER_MODEL` in `.env`. Without it, `speak()` logs a warning and the prompt
> is skipped (the web flow still works).

---

## Configuration

All keys use the `WIFI_` prefix and live in the same `.env` as the assistant.

| Variable | Default | Description |
|---|---|---|
| `WIFI_BACKEND` | `nmcli` | `nmcli` (Pi) or `mock` (laptop dev) |
| `WIFI_HOTSPOT_SSID` | `VoiceBox-Setup` | SSID broadcast by the onboarding hotspot |
| `WIFI_HOTSPOT_PASSWORD` | `voicebox123` | Hotspot password, spoken aloud in the prompt; ≥8 chars, never empty (see below) |
| `WIFI_HOTSPOT_INTERFACE` | `wlan0` | Wireless interface for scan + hotspot |
| `WIFI_GATEWAY_IP` | `10.42.0.1` | Captive-portal address (NetworkManager shared default) |
| `WIFI_SERVER_PORT` | `80` | Web server port (80 needed for OS captive detection) |
| `WIFI_CONNECTIVITY_CHECK_INTERVAL_S` | `10` | Seconds between connectivity checks |
| `WIFI_CONNECT_TIMEOUT_S` | `45` | Max wait for one connection attempt |
| `WIFI_OFFLINE_CONFIRM_S` | `45` | How long the box must read offline *continuously* before the hotspot goes up (see below). `0` = onboard on the first offline reading |

### The hotspot password is never empty

`nmcli dev wifi hotspot` has no way to raise an *open* access point — it always
creates a WPA2 profile, and when the `password` argument is omitted it generates
a random PSK and stores it in the NetworkManager profile. The AP then looks
joinable but nobody knows the key, and the box is offline, so there is no
network path left to go and read it. `WifiSettings` therefore rejects an empty
or <8-character `WIFI_HOTSPOT_PASSWORD` at import, before the service can start.

The password is spoken aloud (digit by digit) in the offline prompt, so it must
stay something a user can hear and type. If you change it, the box announces the
new one on its next onboarding.

---

## Install on the Raspberry Pi

Bookworm ships NetworkManager, so no extra network stack is needed.

```bash
# 1. Install the service deps into the existing venv
cd /home/pi/voice_assistant
uv sync --extra wifi --extra pi          # fastapi + uvicorn + jinja2, and Piper

# 2. Captive-portal DNS hijack (makes the sign-in page pop up automatically)
sudo cp deploy/nm-dnsmasq-redirect.conf \
        /etc/NetworkManager/dnsmasq-shared.d/redirect.conf
# No NetworkManager restart needed: NM spawns a fresh dnsmasq (with
# --conf-dir=/etc/NetworkManager/dnsmasq-shared.d) each time it activates a
# shared connection, so the drop-in is read when the hotspot comes up.
# Restarting NM on a remote box only risks the connection you are using.

# 3. Autostart the supervisor (runs as root: nmcli + dnsmasq + port 80)
sudo cp deploy/wifi-connecting-service.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wifi-connecting-service
journalctl -u wifi-connecting-service -f   # live logs
```

The assistant runs as its own unit alongside this one. It does **not** order on
`network-online.target` — a box that has never been onboarded never reaches it.
Instead `voice_assistant/startup.py` blocks in-process until this service has
brought Wi-Fi up, staying silent so the two never speak over each other. See
[`STARTUP.md`](STARTUP.md).

---

## Development on a laptop

No NetworkManager required — use the mock backend to exercise the UI and the
request flow in a browser:

```bash
uv sync --extra wifi
WIFI_BACKEND=mock WIFI_SERVER_PORT=8080 \
    uv run python -m wifi_connecting_service --server-only
# open http://127.0.0.1:8080
```

With the mock backend, a connection **succeeds** only when the password is
`correct` (override with `WIFI_MOCK_PASSWORD`), so you can see both the
success state and the Ukrainian "wrong password" message.

Run the tests:

```bash
uv sync --extra wifi --extra dev
uv run pytest
```

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| No spoken prompt when offline | `PIPER_MODEL` not set — gTTS can't speak offline. Set a Piper voice in `.env`. |
| Form doesn't pop up on join | dnsmasq drop-in missing/not loaded → re-copy `redirect.conf`, `sudo systemctl restart NetworkManager`. |
| `nmcli not found` | Not on NetworkManager. Use Bookworm, or set `WIFI_BACKEND=mock` for dev. |
| Permission denied binding port 80 | Service must run as root (the provided systemd unit does). |
| "Невірний пароль" on a correct password | nmcli verifies internet after associating; a router with no WAN can read as `bad_password`/`no_internet`. Check the uplink. |
| `VoiceBox-Setup` asks for a password you don't know | A box deployed before the password default existed is running a random nmcli-generated PSK. Read it from the console with `sudo nmcli dev wifi show-password`, then update `.env` and restart the service so the key is fixed and spoken. |
| Service exits at startup with `WIFI_HOTSPOT_PASSWORD must be at least 8 characters` | Working as designed — set a real password rather than clearing the key. |
| Hotspot won't start | Another process holds `wlan0`, or the adapter can't AP+STA at once. Check `nmcli dev status`, and `sudo iw list` for `* AP` under supported interface modes. |
| Hotspot comes up on every boot | `WIFI_OFFLINE_CONFIRM_S=0`, or the box genuinely takes >45 s to associate. Raise the value; check the NM timeline with `journalctl -b -u NetworkManager`. |
| Hotspot comes up and you lose SSH | Working as designed — the box thinks it is offline. Join `VoiceBox-Setup` and complete the form, or get physical access. Confirm the saved profile has `AUTOCONNECT=yes` (`nmcli -t -f NAME,AUTOCONNECT connection show`) so it rejoins after teardown. |
