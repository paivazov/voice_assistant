"""
In-memory network backend for development on a laptop (no NetworkManager).

Lets the captive-portal UI and the supervisor state machine be exercised end
to end without real hardware:

* :meth:`scan` returns a fixed list of fake networks.
* :meth:`connect` succeeds only when the password equals ``MOCK_GOOD_PASSWORD``
  (default ``"correct"``), so the wrong-password path can be tested.
* hotspot and online state are just in-memory flags.

Enable with ``WIFI_BACKEND=mock``.  Override the accepted password with the
``WIFI_MOCK_PASSWORD`` environment variable.
"""

from __future__ import annotations

import logging
import os
import time

from .base import ConnectResult, Network, NetworkBackend

log = logging.getLogger(__name__)

_FAKE_NETWORKS = [
    Network(ssid="Дніпро_Guest_5G", signal=92, security="WPA2"),
    Network(ssid="Naberezhna_WiFi", signal=78, security="WPA2"),
    Network(ssid="TP-LINK_4A2D", signal=64, security="WPA3"),
    Network(ssid="Office_Wave_24G", signal=51, security="WPA2"),
    Network(ssid="Sich_Free", signal=37, security=""),
]


class MockBackend(NetworkBackend):
    """Fake backend that simulates scanning, connecting, and a hotspot."""

    def __init__(self, good_password: str | None = None) -> None:
        self._good_password = good_password or os.environ.get(
            "WIFI_MOCK_PASSWORD", "correct"
        )
        self._online = False
        self._connected_ssid: str | None = None
        self._hotspot_up = False

    def scan(self) -> list[Network]:
        time.sleep(0.4)  # mimic a real rescan delay so the spinner is visible
        return list(_FAKE_NETWORKS)

    def connect(self, ssid: str, password: str) -> ConnectResult:
        time.sleep(1.2)  # mimic association latency
        if not ssid:
            return ConnectResult(success=False, error="empty_ssid")
        if password != self._good_password:
            log.info("MockBackend: rejecting connect to %r (bad password).", ssid)
            return ConnectResult(success=False, error="bad_password")
        self._online = True
        self._connected_ssid = ssid
        self._hotspot_up = False
        log.info("MockBackend: 'connected' to %r.", ssid)
        return ConnectResult(success=True)

    def start_hotspot(self) -> None:
        self._hotspot_up = True
        log.info("MockBackend: hotspot up.")

    def stop_hotspot(self) -> None:
        self._hotspot_up = False
        log.info("MockBackend: hotspot down.")

    def is_online(self) -> bool:
        return self._online

    def current_ssid(self) -> str | None:
        return self._connected_ssid
