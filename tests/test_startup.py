"""Boot-gate tests for voice_assistant.startup (no real network / audio)."""

from __future__ import annotations

import pytest

from voice_assistant import startup
from voice_assistant.config import settings


@pytest.fixture(autouse=True)
def _fast_probes(monkeypatch):
    """Keep the wait loop from actually sleeping."""
    monkeypatch.setattr(settings, "startup_probe_interval_s", 0.0)
    monkeypatch.setattr(startup.time, "sleep", lambda _s: None)


@pytest.fixture
def cloud_mode(monkeypatch):
    """Cloud backends active, so the gate is armed."""
    monkeypatch.setattr(settings, "use_local_stt", False)
    monkeypatch.setattr(settings, "use_local_llm", False)
    monkeypatch.setattr(settings, "startup_wait_for_network", True)
    monkeypatch.setattr(settings, "startup_network_timeout_s", 0.0)


# ── gateway_endpoint ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://voice.example.com", ("voice.example.com", 443)),
        ("http://voice.example.com", ("voice.example.com", 80)),
        ("http://192.168.50.181:8080", ("192.168.50.181", 8080)),
        ("https://voice.example.com:8443/base", ("voice.example.com", 8443)),
    ],
)
def test_gateway_endpoint_parses_host_and_port(monkeypatch, url, expected):
    monkeypatch.setattr(settings, "cloud_url", url)
    endpoint = startup.gateway_endpoint()
    assert (endpoint.host, endpoint.port) == expected


@pytest.mark.parametrize("url", ["", "not a url", "https://host:notaport"])
def test_gateway_endpoint_none_when_unusable(monkeypatch, url):
    monkeypatch.setattr(settings, "cloud_url", url)
    assert startup.gateway_endpoint() is None


# ── is_online ─────────────────────────────────────────────────────────────────

def test_full_local_mode_is_always_online(monkeypatch):
    monkeypatch.setattr(settings, "use_local_stt", True)
    monkeypatch.setattr(settings, "use_local_llm", True)
    # Both probes would say "no" — the mode short-circuits before they run.
    monkeypatch.setattr(startup, "tcp_reachable", lambda *_a: False)
    monkeypatch.setattr(startup, "nm_connectivity", lambda: False)
    assert startup.is_online() is True


def test_reachable_gateway_beats_a_limited_nm_verdict(monkeypatch, cloud_mode):
    """A LAN-hosted gateway on a network with no uplink still counts as usable."""
    monkeypatch.setattr(settings, "cloud_url", "http://192.168.50.181:8080")
    monkeypatch.setattr(startup, "tcp_reachable", lambda *_a: True)
    monkeypatch.setattr(startup, "nm_connectivity", lambda: False)
    assert startup.is_online() is True


def test_falls_back_to_nm_when_gateway_is_unreachable(monkeypatch, cloud_mode):
    monkeypatch.setattr(settings, "cloud_url", "https://voice.example.com")
    monkeypatch.setattr(startup, "tcp_reachable", lambda *_a: False)
    monkeypatch.setattr(startup, "nm_connectivity", lambda: True)
    assert startup.is_online() is True


def test_offline_when_nothing_answers(monkeypatch, cloud_mode):
    monkeypatch.setattr(settings, "cloud_url", "https://voice.example.com")
    monkeypatch.setattr(startup, "tcp_reachable", lambda *_a: False)
    monkeypatch.setattr(startup, "nm_connectivity", lambda: None)  # no nmcli
    assert startup.is_online() is False


# ── wait_for_network ──────────────────────────────────────────────────────────

def test_returns_immediately_when_already_online(cloud_mode):
    probes = []

    def probe():
        probes.append(1)
        return True

    assert startup.wait_for_network(probe) is True
    assert len(probes) == 1  # no wait loop entered


def test_waits_until_the_wifi_service_connects_the_box(cloud_mode):
    """Offline at boot → block, re-probe, proceed once onboarding succeeds."""
    results = iter([False, False, False, True])

    assert startup.wait_for_network(lambda: next(results)) is True


def test_gives_up_after_the_configured_timeout(monkeypatch, cloud_mode):
    monkeypatch.setattr(settings, "startup_network_timeout_s", 0.001)
    assert startup.wait_for_network(lambda: False) is False


def test_wait_disabled_starts_anyway(monkeypatch, cloud_mode):
    monkeypatch.setattr(settings, "startup_wait_for_network", False)
    assert startup.wait_for_network(lambda: False) is False


def test_preflight_skips_health_report_while_offline(monkeypatch, cloud_mode):
    monkeypatch.setattr(settings, "startup_wait_for_network", False)
    called = []
    monkeypatch.setattr(startup, "report_gateway_health", lambda: called.append(1))

    assert startup.preflight(lambda: False) is False
    assert called == []


# ── greet ─────────────────────────────────────────────────────────────────────

class _FakeTts:
    output_ext = ".wav"

    def __init__(self, fail: bool = False) -> None:
        self.spoken: list[str] = []
        self._fail = fail

    def synthesize(self, text: str, output_path: str) -> str:
        if self._fail:
            raise RuntimeError("piper exploded")
        self.spoken.append(text)
        return output_path


class _FakePlayer:
    def __init__(self) -> None:
        self.queued: list[str] = []
        self.drained = False

    def enqueue(self, path: str) -> None:
        self.queued.append(path)

    def drain(self) -> None:
        self.drained = True


def test_greeting_is_spoken_and_awaited(monkeypatch):
    monkeypatch.setattr(settings, "startup_greeting", "Привіт! Про що поговоримо?")
    tts, player = _FakeTts(), _FakePlayer()

    startup.greet(tts, player)

    assert tts.spoken == ["Привіт! Про що поговоримо?"]
    assert len(player.queued) == 1
    assert player.drained  # blocks, so the mic does not open mid-greeting


def test_empty_greeting_starts_silently(monkeypatch):
    monkeypatch.setattr(settings, "startup_greeting", "")
    tts, player = _FakeTts(), _FakePlayer()

    startup.greet(tts, player)

    assert tts.spoken == []
    assert player.queued == []


def test_tts_failure_does_not_block_startup():
    """A box that cannot speak must still boot into listening."""
    startup.greet(_FakeTts(fail=True), _FakePlayer(), text="Привіт!")
