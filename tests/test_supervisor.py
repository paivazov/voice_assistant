"""Supervisor state-transition tests (no real uvicorn / nmcli)."""

from __future__ import annotations

import pytest

import wifi_connecting_service.supervisor as sup_mod
from wifi_connecting_service.network.mock import MockBackend
from wifi_connecting_service.supervisor import Supervisor


def _break_after_first_sleep(monkeypatch):
    """Make the monitor loop run exactly one iteration, then stop."""

    def fake_sleep(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(sup_mod.time, "sleep", fake_sleep)


def test_onboards_when_offline(monkeypatch):
    backend = MockBackend()  # starts offline
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _break_after_first_sleep(monkeypatch)

    with pytest.raises(KeyboardInterrupt):
        sup.run()
    assert calls == [1]


def test_stays_idle_when_online(monkeypatch):
    backend = MockBackend()
    monkeypatch.setattr(backend, "is_online", lambda: True)
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _break_after_first_sleep(monkeypatch)

    with pytest.raises(KeyboardInterrupt):
        sup.run()
    assert calls == []  # already online → never raises the hotspot
