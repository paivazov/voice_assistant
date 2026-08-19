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

## 3. Troubleshooting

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
