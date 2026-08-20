# Connecting to the Raspberry Pi

How to get a shell on the sandbox Pi from a development machine.

> **Sandbox device.** This Pi holds no sensitive data and lives on the local
> network only. The password below is recorded deliberately for convenience.
> Do not reuse this pattern for a Pi that is exposed to the internet or holds
> real credentials.

## The box

| | |
|---|---|
| Hostname | `raspberrypi.local` (mDNS) |
| User | `smartbox` |
| Password | `1234` |
| Address | `192.168.50.143` — DHCP, expect it to change |
| Hardware | Raspberry Pi 3 Model B Rev 1.2, 906 MB RAM |
| OS | Raspberry Pi OS, Linux 6.12 aarch64 |
| Repo path | `~/Desktop/voice_assistant` (branch `feature/mvp`) |

Note the hardware: this is a **Pi 3, not the Pi 4 (4 GB)** that
`docs/RASPBERRY_PI.md` targets. STT and the LLM run in the cloud either way,
but Piper TTS is slower here and free memory is tight — prefer a `-low` voice
over `-medium`.

## 1. One-time setup

Add an SSH alias on your machine (`~/.ssh/config`):

```
Host pi
    HostName raspberrypi.local
    User smartbox
    AddressFamily inet
    IdentityFile ~/.ssh/id_ed25519
```

`AddressFamily inet` is **required**. Without it, mDNS may hand back the Pi's
IPv6 link-local address (`fe80::…%en0`), which accepts the TCP connection and
then drops it mid-authentication — see Troubleshooting.

Using `raspberrypi.local` rather than a literal IP means the alias keeps
working when DHCP reassigns the Pi.

Then install your public key (run **on your machine**, not on the Pi —
`ssh-copy-id` is a client-side tool):

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub pi     # prompts for the password once
```

If your key is somewhere else, generate one first with
`ssh-keygen -t ed25519`.

## 2. Everyday use

```bash
ssh pi                                       # shell
ssh pi 'cd ~/Desktop/voice_assistant && git pull'
ssh pi 'systemctl status voice-assistant'    # once the unit is installed
```

Copy files with the same alias:

```bash
scp ./somefile pi:~/Desktop/voice_assistant/
rsync -av --exclude .venv ./ pi:~/Desktop/voice_assistant/
```

The Pi's `.env` is **not** in git (`.gitignore` covers `.env`), so it survives
`git pull` and must be edited on the device.

## 3. Deploying an update

The Pi is a normal git checkout, so a deploy is a pull plus a restart:

```bash
ssh pi 'cd ~/Desktop/voice_assistant && git pull --ff-only'
ssh pi 'sudo systemctl restart voice-assistant'
ssh pi 'journalctl -u voice-assistant -f'      # watch it come back up
```

If the checkout has drifted (files edited on the device, or an earlier `rsync`
deploy), reset it to the branch — untracked files and `.env` are left alone:

```bash
ssh pi 'cd ~/Desktop/voice_assistant && git fetch origin && git reset --hard origin/feature/mvp'
```

When the change touches `deploy/*.service`, the unit has to be reinstalled —
`git pull` only updates the copy in the repo, not the one systemd reads:

```bash
ssh pi 'cd ~/Desktop/voice_assistant && \
  sudo cp deploy/voice-assistant.service /etc/systemd/system/ && \
  sudo sed -i "s#/home/pi/voice_assistant#$PWD#g" /etc/systemd/system/voice-assistant.service && \
  sudo sed -i "s/^User=pi\$/User=$USER/"          /etc/systemd/system/voice-assistant.service && \
  sudo systemctl daemon-reload && sudo systemctl restart voice-assistant'
```

A healthy restart logs the boot gate within a second or two:

```
INFO voice_assistant.startup: Startup: already online.
INFO voice_assistant.startup: Startup: gateway healthy — {...}
INFO voice_assistant.startup: Startup: greeting — 'Привіт! Про що поговоримо?'
```

See [`STARTUP.md`](STARTUP.md) for what each line means and what a *waiting*
box looks like.

## 4. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Connection closed by fe80::…%en0 port 22` | mDNS resolved to IPv6 link-local. Add `AddressFamily inet` to the `Host pi` block. |
| `Permission denied (publickey,password)` with `BatchMode=yes` | Normal before the key is installed. Run `ssh-copy-id` as above. |
| Key installed but still denied | Check on the Pi: `ls -ld ~ ~/.ssh ~/.ssh/authorized_keys`. Home must not be group-writable, `.ssh` must be `700`, `authorized_keys` `600`. Confirm the key landed with `ssh-keygen -lf ~/.ssh/authorized_keys`. |
| `ssh-copy-id: command not found` | You are running it on the Pi. It belongs on the client machine. |
| Host not found | Find the Pi with `dns-sd -t 3 -G v4 raspberrypi.local` (macOS) or `avahi-resolve -n raspberrypi.local` (Linux). Fall back to scanning: `nmap -sn 192.168.50.0/24`. |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The Pi was reflashed, or an old IP got reused. `ssh-keygen -R raspberrypi.local` then reconnect. |
| Connection closes after repeated failures | The daemon is rate-limiting. On the Pi: `sudo systemctl restart ssh`. |

To append a public key by hand, run this **as one line** on the Pi — a
multi-line paste often executes only the first line:

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo 'ssh-ed25519 AAAA… user@host' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
```
