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

from pydantic import Field, field_validator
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
    hotspot_ssid_spoken: str = Field(
        default="Войс Бокс Сетап",
        description=(
            "How the SSID is pronounced in the spoken prompt.  The Ukrainian "
            "Piper voice is character-level over a lowercase-Cyrillic alphabet, "
            "so the literal Latin SSID is dropped from the audio entirely; this "
            "is spoken instead.  Must be Cyrillic, and should still be "
            "recognisable as the SSID the user sees on screen."
        ),
    )
    hotspot_password: str = Field(
        default="voicebox123",
        description=(
            "Hotspot password.  Not spoken aloud — the Ukrainian voice has no "
            "phonemes for Latin letters or digits, so the prompt points at the "
            "manual instead.  Must be at least 8 characters (WPA requirement), "
            "and must NOT be empty: "
            "`nmcli dev wifi hotspot` cannot create an open AP, so with no "
            "password it generates a random PSK that only exists in the "
            "NetworkManager profile — nobody can join without console access to "
            "the box (`nmcli dev wifi show-password`)."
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

    @field_validator("hotspot_password")
    @classmethod
    def _check_hotspot_password(cls, value: str) -> str:
        """Reject a PSK nmcli would refuse, or an empty one it would randomise.

        Both failures only show up when the box is already offline and raising
        its hotspot — the worst moment to discover them, since the box is then
        unreachable over the network.  Fail at import instead.
        """
        if len(value) < 8:
            raise ValueError(
                "WIFI_HOTSPOT_PASSWORD must be at least 8 characters (WPA "
                "requirement).  An empty value does not produce an open "
                "network: nmcli generates a random PSK nobody can guess."
            )
        return value


# Singleton — import this everywhere instead of instantiating WifiSettings.
wifi_settings = WifiSettings()
