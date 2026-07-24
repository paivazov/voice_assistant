"""Network backends for scanning, connecting, and hotspot management."""

from __future__ import annotations

from .base import ConnectResult, Network, NetworkBackend

__all__ = ["ConnectResult", "Network", "NetworkBackend", "build_backend"]


def build_backend(kind: str) -> NetworkBackend:
    """Instantiate the network backend selected by config.

    Parameters
    ----------
    kind:
        ``"nmcli"`` for the real NetworkManager backend (Raspberry Pi), or
        ``"mock"`` for the in-memory backend used for development on a laptop.
    """
    if kind == "mock":
        from .mock import MockBackend  # noqa: PLC0415

        return MockBackend()
    if kind == "nmcli":
        from .nmcli import NmcliBackend  # noqa: PLC0415

        return NmcliBackend()
    raise ValueError(f"Unknown WIFI_BACKEND: {kind!r} (expected 'nmcli' or 'mock').")
