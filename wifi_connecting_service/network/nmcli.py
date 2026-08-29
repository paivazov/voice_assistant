"""
NetworkManager (``nmcli``) backend — the real implementation used on the Pi.

Raspberry Pi OS Bookworm ships NetworkManager as the default network stack, so
a single ``nmcli`` binary handles scanning, connecting, and hotspot management.
All commands shell out via :mod:`subprocess`; output is parsed in the terse
(``-t``) machine-readable format.

Requires root (or CAP_NET_ADMIN) to create the hotspot and bring connections
up/down — the systemd unit runs this service as root.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

from ..config import wifi_settings
from .base import ConnectResult, Network, NetworkBackend

log = logging.getLogger(__name__)

# nmcli's connection name for a hotspot created with `nmcli dev wifi hotspot`.
_HOTSPOT_CON_NAME = "Hotspot"


def _run(args: list[str], timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
    """Run an ``nmcli`` command, capturing text output (never raises on exit code)."""
    log.debug("nmcli %s", " ".join(args[1:]))
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _unescape(field: str) -> str:
    r"""Undo nmcli's terse-mode escaping (it backslash-escapes ``:`` and ``\``)."""
    out = []
    i = 0
    while i < len(field):
        ch = field[i]
        if ch == "\\" and i + 1 < len(field):
            out.append(field[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_terse(line: str) -> list[str]:
    """Split an nmcli ``-t`` line on unescaped colons."""
    fields = []
    buf = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            buf.append(line[i : i + 2])
            i += 2
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    fields.append("".join(buf))
    return [_unescape(f) for f in fields]


class NmcliBackend(NetworkBackend):
    """Wi-Fi backend driving NetworkManager via the ``nmcli`` CLI."""

    def __init__(self) -> None:
        if shutil.which("nmcli") is None:
            raise RuntimeError(
                "nmcli not found.  This backend requires NetworkManager "
                "(default on Raspberry Pi OS Bookworm).  For laptop development "
                "set WIFI_BACKEND=mock."
            )
        self._iface = wifi_settings.hotspot_interface

    # ── Scanning ──────────────────────────────────────────────────────────────

    def scan(self) -> list[Network]:
        proc = _run(
            [
                "nmcli",
                "-t",
                "-f",
                "SSID,SIGNAL,SECURITY",
                "dev",
                "wifi",
                "list",
                "--rescan",
                "yes",
            ],
            timeout=30.0,
        )
        if proc.returncode != 0:
            log.warning("nmcli scan failed: %s", proc.stderr.strip())
            return []
        return self._parse_scan(proc.stdout)

    @staticmethod
    def _parse_scan(stdout: str) -> list[Network]:
        best: dict[str, Network] = {}
        for line in stdout.splitlines():
            if not line.strip():
                continue
            fields = _split_terse(line)
            if len(fields) < 3:
                continue
            ssid, signal_raw, security = fields[0], fields[1], fields[2]
            if not ssid:  # hidden network — nothing to show or type
                continue
            try:
                signal = int(signal_raw)
            except ValueError:
                signal = 0
            # Keep the strongest sighting of each SSID.
            existing = best.get(ssid)
            if existing is None or signal > existing.signal:
                best[ssid] = Network(ssid=ssid, signal=signal, security=security)
        return sorted(best.values(), key=lambda n: n.signal, reverse=True)

    # ── Connecting ──────────────────────────────────────────────────────────────

    def connect(self, ssid: str, password: str) -> ConnectResult:
        if not ssid:
            return ConnectResult(success=False, error="empty_ssid")

        # Leave the hotspot first so the radio is free to associate with the AP.
        self.stop_hotspot()

        args = ["nmcli", "dev", "wifi", "connect", ssid, "ifname", self._iface]
        if password:
            args += ["password", password]
        proc = _run(args, timeout=wifi_settings.connect_timeout_s)

        if proc.returncode != 0:
            stderr = proc.stderr.strip()
            log.info("nmcli connect to %r failed: %s", ssid, stderr)
            return ConnectResult(success=False, error=self._classify_error(stderr))

        # Connection profile activated — confirm we actually reached the internet.
        if not self.is_online():
            return ConnectResult(success=False, error="no_internet")
        return ConnectResult(success=True)

    @staticmethod
    def _classify_error(stderr: str) -> str:
        low = stderr.lower()
        if "secrets were required" in low or "802-11-wireless-security" in low:
            return "bad_password"
        if "no network with ssid" in low or "not found" in low:
            return "ssid_not_found"
        return "connect_failed"

    # ── Hotspot ───────────────────────────────────────────────────────────────

    def start_hotspot(self) -> None:
        args = [
            "nmcli",
            "dev",
            "wifi",
            "hotspot",
            "ifname",
            self._iface,
            "ssid",
            wifi_settings.hotspot_ssid,
            # Always passed explicitly.  Omitting it does not give an open AP —
            # nmcli then invents a random PSK, which strands the user at exactly
            # the moment they need to join.  WifiSettings guarantees >= 8 chars.
            "password",
            wifi_settings.hotspot_password,
        ]
        proc = _run(args, timeout=30.0)
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to start hotspot: {proc.stderr.strip()}")
        log.info("Hotspot '%s' is up on %s.", wifi_settings.hotspot_ssid, self._iface)

    def stop_hotspot(self) -> None:
        proc = _run(["nmcli", "connection", "down", _HOTSPOT_CON_NAME], timeout=20.0)
        if proc.returncode != 0:
            # Not fatal — the hotspot may simply not have been up.
            log.debug("Hotspot down (no-op?): %s", proc.stderr.strip())
        else:
            log.info("Hotspot stopped.")

    # ── Connectivity ────────────────────────────────────────────────────────────

    def is_online(self) -> bool:
        proc = _run(["nmcli", "-t", "-f", "CONNECTIVITY", "general"], timeout=10.0)
        if proc.returncode != 0:
            return False
        return proc.stdout.strip().lower() == "full"

    def current_ssid(self) -> str | None:
        proc = _run(
            ["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], timeout=10.0
        )
        if proc.returncode != 0:
            return None
        for line in proc.stdout.splitlines():
            fields = _split_terse(line)
            if len(fields) >= 2 and fields[0] == "yes":
                return fields[1] or None
        return None
