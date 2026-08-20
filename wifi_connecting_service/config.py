"""
Configuration for the Wi-Fi onboarding service.

Loaded from the same ``.env`` file as the voice assistant (see
``voice_assistant/config.py``) using pydantic-settings.  All service keys are
prefixed ``WIFI_`` in the environment to avoid clashing with the assistant's
own settings; ``extra="ignore"`` lets both settings objects share one file.

Usage
-----
    from wifi_connecting_service.config import wifi_settings

    name = wifi_settings.hotspot_ssid
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WifiSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="WIFI_",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Backend selection ─────────────────────────────────────────────────────
    backend: str = Field(
        default="nmcli",
        description=(
            "Network backend: 'nmcli' (NetworkManager, on the Pi) or 'mock' "
            "(in-memory, for UI development on a laptop)."
        ),
    )

    # ── Hotspot (onboarding access point) ─────────────────────────────────────
    hotspot_ssid: str = Field(
        default="VoiceBox-Setup",
        description="SSID broadcast by the onboarding hotspot.",
    )
    hotspot_password: str = Field(
        default="",
        description=(
            "Hotspot password.  Leave empty for an open network (easiest to "
            "join); if set, must be at least 8 characters (WPA requirement)."
        ),
    )
    hotspot_interface: str = Field(
        default="wlan0",
        description="Wireless interface used for both scanning and the hotspot.",
    )

    # ── Web server / captive portal ───────────────────────────────────────────
    gateway_ip: str = Field(
        default="10.42.0.1",
        description=(
            "Address the captive portal is served on.  10.42.0.1 is "
            "NetworkManager's default gateway for a shared (hotspot) connection."
        ),
    )
    server_port: int = Field(
        default=80,
        description=(
            "Port for the captive-portal web server.  80 is required for OS "
            "captive-portal auto-detection; binding it needs root.  Use a high "
            "port (e.g. 8080) together with backend='mock' for laptop dev."
        ),
    )

    # ── Supervisor ────────────────────────────────────────────────────────────
    connectivity_check_interval_s: float = Field(
        default=10.0,
        gt=0,
        description="Seconds between connectivity checks while monitoring.",
    )
    connect_timeout_s: float = Field(
        default=45.0,
        gt=0,
        description="Maximum time to wait for a single connection attempt.",
    )
    offline_confirm_s: float = Field(
        default=45.0,
        ge=0,
        description=(
            "How long the box must read offline *continuously* before the "
            "hotspot goes up.  Guards the boot race — NetworkManager reports "
            "no connectivity for several seconds after it starts, long before "
            "Wi-Fi has associated — and transient blips later on.  0 restores "
            "the old behaviour of onboarding on the first offline reading."
        ),
    )


# Singleton — import this everywhere instead of instantiating WifiSettings.
wifi_settings = WifiSettings()
