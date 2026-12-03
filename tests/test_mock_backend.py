"""Tests for the in-memory MockBackend used in development."""

from __future__ import annotations

from wifi_connecting_service.network.mock import MockBackend


def test_scan_returns_networks():
    backend = MockBackend()
    networks = backend.scan()
    assert networks
    # sorted strongest-first in the fixture
    assert networks[0].signal >= networks[-1].signal


def test_connect_rejects_wrong_password():
    backend = MockBackend(good_password="secret")
    result = backend.connect("HomeNet", "wrong")
    assert not result.success
    assert result.error == "bad_password"
    assert not backend.is_online()


def test_connect_succeeds_with_correct_password():
    backend = MockBackend(good_password="secret")
    backend.start_hotspot()
    result = backend.connect("HomeNet", "secret")
    assert result.success
    assert backend.is_online()
    assert backend.current_ssid() == "HomeNet"


def test_empty_ssid_fails():
    backend = MockBackend()
    result = backend.connect("", "whatever")
    assert not result.success
    assert result.error == "empty_ssid"
