"""Unit tests for nmcli output parsing (pure functions — no nmcli needed)."""

from __future__ import annotations

from wifi_connecting_service.network.nmcli import NmcliBackend, _split_terse


def test_split_terse_handles_escaped_colons():
    # nmcli escapes ':' inside a field as '\:'
    assert _split_terse(r"My\:Net:88:WPA2") == ["My:Net", "88", "WPA2"]


def test_parse_scan_dedupes_and_sorts_by_signal():
    stdout = "\n".join(
        [
            "HomeNet:40:WPA2",
            "HomeNet:75:WPA2",  # stronger sighting of the same SSID
            "Cafe:60:",
            ":50:WPA2",  # hidden SSID — dropped
            "",  # blank line — ignored
        ]
    )
    networks = NmcliBackend._parse_scan(stdout)
    ssids = [n.ssid for n in networks]
    assert ssids == ["HomeNet", "Cafe"]
    assert networks[0].signal == 75  # kept the strongest sighting
    assert networks[1].is_open  # empty security → open network


def test_classify_error_detects_bad_password():
    classify = NmcliBackend._classify_error
    assert classify("Error: 802-11-wireless-security.psk: secrets were required") == "bad_password"
    assert classify("Error: No network with SSID 'X' found") == "ssid_not_found"
    assert classify("Some other failure") == "connect_failed"
