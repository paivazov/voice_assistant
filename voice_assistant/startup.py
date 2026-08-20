"""
Startup orchestration — the gate between "box powered on" and "assistant listening".

Why this module exists
----------------------
The box runs two independent systemd units: this assistant and
``wifi_connecting_service``.  Without a boot gate they race — on a box that has
never been onboarded the assistant would come up, find no network, and either
crash-loop or sit mute while the Wi-Fi service is talking to the user through
the very same speaker.

This module gives the assistant one explicit boot sequence:

    ┌──────────────┐  online   ┌──────────────────────────────────────────┐
    │ is_online()? │ ────────► │ report gateway health (log only)          │
    └──────────────┘           │ build backends → speak greeting → listen   │
            │ offline          └──────────────────────────────────────────┘
            ▼
    wait quietly, re-probing every STARTUP_PROBE_INTERVAL_S
    (meanwhile wifi_connecting_service owns the speaker: hotspot up,
     Ukrainian prompt spoken, captive portal served)
            │ the user finishes onboarding → box is online
            └──────────────────────────────► (continue above)

Staying *silent* while offline is the point: the Wi-Fi service is mid-sentence
explaining how to join ``VoiceBox-Setup``, and a greeting on top of it would be
unintelligible.  The greeting is the first thing the user hears once the box is
actually usable.

Connectivity signal
-------------------
:func:`is_online` accepts either of two pieces of evidence:

* the cloud gateway's TCP port answers — definitive, it is the only host the
  assistant actually needs; or
* NetworkManager reports ``CONNECTIVITY=full`` — the *same* signal
  ``wifi_connecting_service`` acts on, so the two services never disagree about
  whether the box is online.

Checking the gateway first also covers a LAN-hosted gateway on a network with no
internet uplink (development), where NetworkManager would report ``limited``.

Recovery after boot
-------------------
If Wi-Fi drops mid-conversation, the cloud call raises and the process exits;
``Restart=always`` in ``deploy/voice-assistant.service`` brings it straight back
into :func:`preflight`, which waits for the Wi-Fi service to re-onboard the box.
The boot gate is therefore also the drop-recovery gate.

Usage
-----
    from voice_assistant import startup

    startup.preflight()            # blocks while offline
    ...                            # build backends
    startup.greet(tts, player)     # first words the user hears
"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlsplit

from .config import settings

if TYPE_CHECKING:
    from .audio.player import PlaybackQueue
    from .tts.base import TextToSpeech

log = logging.getLogger(__name__)

# While offline we re-probe every ``startup_probe_interval_s`` but only say so
# in the journal this often, so a box left unconfigured overnight does not fill
# the log with identical lines.
_PROGRESS_LOG_EVERY_S = 60.0


# ── What "connected" means for the configured backends ────────────────────────

@dataclass(frozen=True)
class Endpoint:
    """A host/port pair to probe."""

    host: str
    port: int


def needs_network() -> bool:
    """True unless *both* STT and LLM run on this machine."""
    return not (settings.use_local_stt and settings.use_local_llm)


def gateway_endpoint() -> Endpoint | None:
    """Host/port of ``CLOUD_URL``, or None when it is unset or unparseable."""
    parts = urlsplit(settings.cloud_url)
    if not parts.hostname:
        return None
    try:
        port = parts.port
    except ValueError:  # malformed port in the URL
        return None
    return Endpoint(parts.hostname, port or (443 if parts.scheme == "https" else 80))


def tcp_reachable(endpoint: Endpoint, timeout: float) -> bool:
    """True when a TCP connection to *endpoint* completes within *timeout*."""
    try:
        with socket.create_connection((endpoint.host, endpoint.port), timeout):
            return True
    except OSError as exc:
        log.debug("TCP probe %s:%d failed: %s", endpoint.host, endpoint.port, exc)
        return False


def nm_connectivity() -> bool | None:
    """NetworkManager's own verdict, or None when nmcli cannot answer.

    This is the exact check ``wifi_connecting_service.network.nmcli`` uses, so
    the assistant and the onboarding service always agree on "online".
    """
    if shutil.which("nmcli") is None:
        return None
    try:
        proc = subprocess.run(
            ["nmcli", "-t", "-f", "CONNECTIVITY", "general"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("nmcli connectivity check failed: %s", exc)
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip().lower() == "full"


def is_online() -> bool:
    """True when the box has the connectivity its configured backends need."""
    if not needs_network():
        return True

    endpoint = gateway_endpoint()
    if endpoint is not None and tcp_reachable(endpoint, settings.startup_probe_timeout_s):
        return True

    nm = nm_connectivity()
    if nm is not None:
        return nm
    return False


# ── Boot gate ─────────────────────────────────────────────────────────────────

def wait_for_network(probe: Callable[[], bool] = is_online) -> bool:
    """Block until the box is online; return True when it is.

    Returns False when the box is still offline and we gave up — either because
    ``STARTUP_WAIT_FOR_NETWORK=false`` or because
    ``STARTUP_NETWORK_TIMEOUT_S`` elapsed.  Both cases start the assistant
    anyway: a mute box that at least tries is more useful than a dead one.

    *probe* is injectable for tests; it defaults to :func:`is_online`.
    """
    if not needs_network():
        log.info("Startup: full local mode — no network required.")
        return True

    if probe():
        log.info("Startup: already online.")
        return True

    if not settings.startup_wait_for_network:
        log.warning(
            "Startup: offline, but STARTUP_WAIT_FOR_NETWORK=false — starting anyway."
        )
        return False

    timeout = settings.startup_network_timeout_s
    log.info(
        "Startup: offline — waiting for the Wi-Fi onboarding service to connect "
        "the box (%s).  Staying silent so it can speak its prompt.",
        f"giving up after {timeout:.0f} s" if timeout > 0 else "no timeout",
    )

    started = time.monotonic()
    last_progress = started
    while True:
        time.sleep(settings.startup_probe_interval_s)
        now = time.monotonic()
        waited = now - started

        if probe():
            log.info("Startup: online after %.0f s.", waited)
            return True

        if timeout > 0 and waited >= timeout:
            log.error(
                "Startup: still offline after %.0f s — starting anyway; "
                "cloud calls will fail until the box is onboarded.",
                waited,
            )
            return False

        if now - last_progress >= _PROGRESS_LOG_EVERY_S:
            last_progress = now
            log.info("Startup: still offline after %.0f s — waiting.", waited)


def report_gateway_health() -> None:
    """Log whether the cloud gateway answers ``/healthz``.  Never blocks startup.

    Being online and having a working gateway are different failures with the
    same symptom ("the assistant does not answer"), so the boot log names which
    one it is.  A sick gateway is *not* a reason to refuse to start: the Wi-Fi
    service would not raise a hotspot either, and the box would be silent with
    no explanation.
    """
    if not needs_network() or not settings.cloud_url:
        return

    import httpx  # noqa: PLC0415 — keep import cost out of local-only mode

    url = f"{settings.cloud_url}/healthz"
    try:
        response = httpx.get(url, timeout=settings.startup_probe_timeout_s)
        response.raise_for_status()
        log.info("Startup: gateway healthy — %s", response.json())
    except Exception as exc:  # noqa: BLE001 — diagnostics must never abort boot
        log.warning(
            "Startup: gateway %s did not answer /healthz (%s).  Starting anyway; "
            "transcription and replies will fail until it recovers.",
            settings.cloud_url,
            exc,
        )


def preflight(probe: Callable[[], bool] = is_online) -> bool:
    """Run the whole pre-start sequence.  Returns the connectivity verdict.

    Called by ``__main__`` *before* any backend is built, so a box waiting for
    onboarding does not hold a mic stream or a loaded Piper model open.
    """
    online = wait_for_network(probe)
    if online:
        report_gateway_health()
    return online


# ── Greeting ──────────────────────────────────────────────────────────────────

def greet(
    tts: "TextToSpeech",
    player: "PlaybackQueue",
    text: str | None = None,
) -> None:
    """Speak the boot greeting and block until it has finished playing.

    Takes the *already built* TTS backend and playback queue rather than making
    its own: on a Pi 3 loading a second Piper voice costs seconds and megabytes
    of RAM the box does not have.

    Never raises — losing the greeting must not cost the user the assistant.
    """
    message = settings.startup_greeting if text is None else text
    if not message.strip():
        log.info("Startup: greeting disabled (STARTUP_GREETING is empty).")
        return

    log.info("Startup: greeting — %r", message)
    try:
        path = tts.synthesize(
            message, f"/tmp/voice_assistant_greeting{tts.output_ext}"
        )
        player.enqueue(path)
        player.drain()
    except Exception as exc:  # noqa: BLE001 — a silent box still works
        log.warning("Startup: could not speak the greeting: %s", exc)
