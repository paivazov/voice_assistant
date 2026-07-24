"""
Entry point for the Wi-Fi onboarding service.

Usage
-----
    # Production (Raspberry Pi, run as root by systemd):
    python -m wifi_connecting_service

    # UI development on a laptop — serve just the captive-portal form with the
    # in-memory backend, no hotspot or speech, on http://127.0.0.1:8080 :
    WIFI_BACKEND=mock WIFI_SERVER_PORT=8080 \
        python -m wifi_connecting_service --server-only

Backend selection comes from WIFI_BACKEND ('nmcli' on the Pi, 'mock' for dev).
This is the only module that wires concrete pieces together (composition root),
mirroring voice_assistant/__main__.py.
"""

from __future__ import annotations

import argparse
import logging
import threading

import uvicorn

from .config import wifi_settings
from .network import build_backend
from .server import create_app
from .supervisor import Supervisor


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _run_server_only() -> None:
    """Serve only the captive-portal form (UI development; no supervisor)."""
    log = logging.getLogger(__name__)
    backend = build_backend(wifi_settings.backend)
    app = create_app(backend, threading.Event())
    log.info(
        "Serving captive portal (dev) on http://127.0.0.1:%d (backend=%s).",
        wifi_settings.server_port,
        wifi_settings.backend,
    )
    uvicorn.run(app, host="127.0.0.1", port=wifi_settings.server_port, access_log=False)


def main() -> None:
    parser = argparse.ArgumentParser(prog="wifi_connecting_service")
    parser.add_argument(
        "--server-only",
        action="store_true",
        help="Serve only the web form on 127.0.0.1 (UI dev; skips hotspot/speech).",
    )
    args = parser.parse_args()

    _setup_logging()

    if args.server_only:
        _run_server_only()
        return

    backend = build_backend(wifi_settings.backend)
    Supervisor(backend).run()


if __name__ == "__main__":
    main()
