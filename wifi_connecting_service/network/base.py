"""Abstract interface for Wi-Fi network backends.

Mirrors the project's strategy pattern (see ``voice_assistant/*/base.py``):
the supervisor and web server depend only on this interface, so the real
``NmcliBackend`` (Raspberry Pi) and the in-memory ``MockBackend`` (laptop dev)
are interchangeable.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass


@dataclass(frozen=True)
class Network:
    """A single Wi-Fi network discovered by a scan."""

    ssid: str
    signal: int  # 0–100 (percent), as reported by the backend
    security: str  # e.g. "WPA2", "WPA3", or "" for an open network

    @property
    def is_open(self) -> bool:
        return self.security.strip() == ""


@dataclass(frozen=True)
class ConnectResult:
    """Outcome of a connection attempt."""

    success: bool
    error: str | None = None  # human-readable reason when ``success`` is False


class NetworkBackend(abc.ABC):
    """Interface every Wi-Fi backend must satisfy."""

    @abc.abstractmethod
    def scan(self) -> list[Network]:
        """Return the visible Wi-Fi networks, strongest signal first."""

    @abc.abstractmethod
    def connect(self, ssid: str, password: str) -> ConnectResult:
        """Attempt to join *ssid* with *password*.

        Implementations should distinguish an authentication failure (wrong
        password) from other errors so the UI can show the right message, and
        should confirm the connection actually reached the internet before
        reporting success.
        """

    @abc.abstractmethod
    def start_hotspot(self) -> None:
        """Bring up the onboarding access point."""

    @abc.abstractmethod
    def stop_hotspot(self) -> None:
        """Tear down the onboarding access point."""

    @abc.abstractmethod
    def is_online(self) -> bool:
        """Return True when the box has a working internet connection."""

    @abc.abstractmethod
    def current_ssid(self) -> str | None:
        """Return the SSID the box is currently connected to, if any."""
