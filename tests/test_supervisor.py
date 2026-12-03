"""Supervisor state-transition tests (no real uvicorn / nmcli)."""

from __future__ import annotations

import pytest

import wifi_connecting_service.supervisor as sup_mod
from wifi_connecting_service.config import wifi_settings
from wifi_connecting_service.network.mock import MockBackend
from wifi_connecting_service.supervisor import Supervisor


def _break_after_n_sleeps(monkeypatch, n: int = 1):
    """Run the monitor loop *n* iterations, then stop."""
    remaining = [n]

    def fake_sleep(_seconds):
        remaining[0] -= 1
        if remaining[0] <= 0:
            raise KeyboardInterrupt

    monkeypatch.setattr(sup_mod.time, "sleep", fake_sleep)


def _clock(monkeypatch, times):
    """Feed time.monotonic() a fixed sequence of values."""
    it = iter(times)
    monkeypatch.setattr(sup_mod.time, "monotonic", lambda: next(it))


def _run(sup, calls):
    with pytest.raises(KeyboardInterrupt):
        sup.run()


def test_onboards_once_offline_is_confirmed(monkeypatch):
    monkeypatch.setattr(wifi_settings, "offline_confirm_s", 45.0)
    backend = MockBackend()  # starts offline
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    # t=0 first offline reading (starts the window); t=50 exceeds it.
    _clock(monkeypatch, [0.0, 50.0])
    _break_after_n_sleeps(monkeypatch, 2)

    _run(sup, calls)
    assert calls == [1]


def test_does_not_onboard_before_the_window_elapses(monkeypatch):
    """The boot race: offline at first check, associated moments later."""
    monkeypatch.setattr(wifi_settings, "offline_confirm_s", 45.0)
    backend = MockBackend()  # starts offline
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _clock(monkeypatch, [0.0, 5.0, 10.0])
    _break_after_n_sleeps(monkeypatch, 3)

    _run(sup, calls)
    assert calls == []  # would have torn down working Wi-Fi on every boot


def test_recovering_within_the_window_cancels_onboarding(monkeypatch):
    monkeypatch.setattr(wifi_settings, "offline_confirm_s", 45.0)
    backend = MockBackend()
    states = iter([False, True, True])
    monkeypatch.setattr(backend, "is_online", lambda: next(states))
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _clock(monkeypatch, [0.0])
    _break_after_n_sleeps(monkeypatch, 3)

    _run(sup, calls)
    assert calls == []  # transient blip absorbed


def test_zero_window_onboards_on_the_first_offline_reading(monkeypatch):
    """Opt back into the original hair-trigger behaviour."""
    monkeypatch.setattr(wifi_settings, "offline_confirm_s", 0.0)
    backend = MockBackend()  # starts offline
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _clock(monkeypatch, [0.0])
    _break_after_n_sleeps(monkeypatch, 1)

    _run(sup, calls)
    assert calls == [1]


def test_stays_idle_when_online(monkeypatch):
    backend = MockBackend()
    monkeypatch.setattr(backend, "is_online", lambda: True)
    sup = Supervisor(backend)
    calls: list[int] = []
    monkeypatch.setattr(sup, "_onboard", lambda: calls.append(1))
    _break_after_n_sleeps(monkeypatch, 1)

    _run(sup, calls)
    assert calls == []  # already online → never raises the hotspot
