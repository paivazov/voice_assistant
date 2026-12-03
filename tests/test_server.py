"""Tests for the captive-portal FastAPI app, driven by the MockBackend."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from wifi_connecting_service import messages
from wifi_connecting_service.network.mock import MockBackend
from wifi_connecting_service.server import create_app


@pytest.fixture
def connected_event() -> threading.Event:
    return threading.Event()


@pytest.fixture
def client(connected_event: threading.Event) -> TestClient:
    backend = MockBackend(good_password="correct")
    app = create_app(backend, connected_event)
    return TestClient(app)


def test_index_renders_form(client: TestClient):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Підключення до Wi-Fi" in resp.text


def test_list_networks(client: TestClient):
    resp = client.get("/api/networks")
    assert resp.status_code == 200
    networks = resp.json()["networks"]
    assert networks and "ssid" in networks[0]


def test_connect_bad_password_returns_ukrainian_error(client: TestClient, connected_event):
    resp = client.post("/api/connect", json={"ssid": "HomeNet", "password": "nope"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error"] == messages.BAD_PASSWORD_UI
    assert not connected_event.is_set()


def test_connect_success_sets_event(client: TestClient, connected_event):
    resp = client.post("/api/connect", json={"ssid": "HomeNet", "password": "correct"})
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    # BackgroundTasks run after the response is sent.
    assert connected_event.is_set()


def test_captive_probe_redirects_to_portal(client: TestClient):
    resp = client.get("/generate_204", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("/")


def test_unknown_path_redirects_to_portal(client: TestClient):
    resp = client.get("/anything/else", follow_redirects=False)
    assert resp.status_code == 302
