"""
Wi-Fi onboarding service for the headless voice box.

When the Raspberry Pi boots without an internet connection it raises its own
Wi-Fi hotspot, speaks a Ukrainian prompt, and serves a small captive-portal
web form (FastAPI) where the user selects their home network and enters the
password from a phone or laptop.  On a verified connection the box says
"Успішно під'єднано", tears down the hotspot and web server, and the normal
voice assistant proceeds.

Entry point:  python -m wifi_connecting_service
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
