"""
Connectivity supervisor — the long-running heart of the onboarding service.

State machine (one persistent daemon, started by systemd):

    ┌─────────────┐  offline   ┌──────────────────────────────────────────┐
    │  MONITORING │ ─────────► │  ONBOARDING                              │
    │ (poll every │            │  • start hotspot                          │
    │  interval)  │ ◄───────── │  • speak the offline prompt (Piper)       │
    └─────────────┘  connected │  • serve captive portal until connected   │
                               │  • speak "Успішно під'єднано"             │
                               │  • stop server + hotspot                  │
                               └──────────────────────────────────────────┘

If Wi-Fi drops later, the monitor sees it and re-enters onboarding, repeating
the prompt — satisfying "in case of disconnection the service opens again".
When the box is already online at boot, the supervisor simply keeps monitoring
and never raises the hotspot, so the voice assistant starts normally.
"""

from __future__ import annotations

import logging
import threading
import time

import uvicorn

from . import messages, voice
from .config import wifi_settings
from .network.base import NetworkBackend
from .server import create_app

log = logging.getLogger(__name__)


class Supervisor:
    """Watches connectivity and runs the onboarding flow whenever offline."""

    def __init__(self, backend: NetworkBackend) -> None:
        self._backend = backend

    def run(self) -> None:
        """Monitor forever, onboarding whenever the box goes offline."""
        log.info("Wi-Fi supervisor started (backend=%s).", wifi_settings.backend)
        while True:
            if self._backend.is_online():
                log.debug("Online (%s) — monitoring.", self._backend.current_ssid())
            else:
                log.info("Offline — entering onboarding.")
                self._onboard()
            time.sleep(wifi_settings.connectivity_check_interval_s)

    def _onboard(self) -> None:
        """Raise the hotspot, serve the form, and tear down on success."""
        try:
            self._backend.start_hotspot()
        except Exception as exc:  # noqa: BLE001
            log.error("Could not start hotspot: %s", exc)
            return

        voice.speak(messages.offline_prompt(wifi_settings.hotspot_ssid))

        connected = threading.Event()
        app = create_app(self._backend, connected)
        server = _make_server(app, host=wifi_settings.gateway_ip)
        thread = threading.Thread(target=server.run, name="captive-portal", daemon=True)
        thread.start()

        try:
            connected.wait()  # set by POST /api/connect after a verified connection
            log.info("Connection succeeded — shutting down captive portal.")
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            self._backend.stop_hotspot()

        voice.speak(messages.SUCCESS_SPOKEN)


def _make_server(app: object, host: str) -> uvicorn.Server:
    config = uvicorn.Config(
        app,
        host=host,
        port=wifi_settings.server_port,
        log_level="info",
        access_log=False,
    )
    return uvicorn.Server(config)
