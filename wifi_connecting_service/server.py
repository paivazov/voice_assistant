"""
Captive-portal web server for Wi-Fi onboarding.

A small FastAPI app served from the box's hotspot at ``http://<gateway_ip>/``:

* ``GET /``              renders the connection form.
* ``GET /api/networks``  returns the visible SSIDs (powers the refresh button).
* ``POST /api/connect``  attempts the connection and reports the result.

Plus captive-portal plumbing: the well-known OS connectivity-check URLs and a
catch-all route redirect to the form, so the "Sign in to network" page pops up
automatically once the phone joins the hotspot (the DNS-hijack drop-in in
``deploy/nm-dnsmasq-redirect.conf`` points every domain at the gateway).

The app is backend-agnostic — it talks only to a :class:`NetworkBackend`.  A
``threading.Event`` is set (after the response is flushed) on a successful
connection so the supervisor can speak the success prompt and tear everything
down.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import messages
from .config import wifi_settings
from .network.base import NetworkBackend

log = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent
_TEMPLATES = Jinja2Templates(directory=str(_BASE_DIR / "templates"))

# Well-known connectivity-check endpoints used by phones/laptops to detect a
# captive portal.  Redirecting them to the form triggers the OS sign-in prompt.
_CAPTIVE_PROBE_PATHS = {
    "/generate_204",
    "/gen_204",
    "/hotspot-detect.html",
    "/library/test/success.html",
    "/ncsi.txt",
    "/connecttest.txt",
    "/canonical.html",
    "/success.txt",
    "/redirect",
}

_ERROR_UI = {
    "bad_password": messages.BAD_PASSWORD_UI,
    "empty_ssid": messages.CONNECT_FAILED_UI,
    "ssid_not_found": messages.CONNECT_FAILED_UI,
    "no_internet": messages.CONNECT_FAILED_UI,
    "connect_failed": messages.CONNECT_FAILED_UI,
}


class ConnectRequest(BaseModel):
    ssid: str
    password: str = ""


def create_app(backend: NetworkBackend, on_connected: threading.Event) -> FastAPI:
    """Build the FastAPI app bound to *backend*; sets *on_connected* on success."""
    app = FastAPI(title="VoiceBox Wi-Fi Setup", docs_url=None, redoc_url=None)
    app.mount(
        "/static",
        StaticFiles(directory=str(_BASE_DIR / "static")),
        name="static",
    )
    portal_url = f"http://{wifi_settings.gateway_ip}/"

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return _TEMPLATES.TemplateResponse(
            request,
            "index.html",
            {"hotspot_ssid": wifi_settings.hotspot_ssid},
        )

    @app.get("/api/networks")
    def list_networks() -> JSONResponse:
        networks = backend.scan()
        return JSONResponse(
            {
                "networks": [
                    {"ssid": n.ssid, "signal": n.signal, "security": n.security}
                    for n in networks
                ]
            }
        )

    @app.post("/api/connect")
    def connect(req: ConnectRequest, background: BackgroundTasks) -> JSONResponse:
        result = backend.connect(req.ssid.strip(), req.password)
        if result.success:
            # Flush the success response first, then let the supervisor finish.
            background.add_task(on_connected.set)
            return JSONResponse({"success": True})
        error_ui = _ERROR_UI.get(result.error or "", messages.CONNECT_FAILED_UI)
        return JSONResponse({"success": False, "error": error_ui})

    # ── Captive-portal catch-all ────────────────────────────────────────────
    # Registered last, so it only matches paths not handled above (/, /api/*,
    # /static/*).  Every OS connectivity-check URL in _CAPTIVE_PROBE_PATHS — and
    # anything else the browser requests — is redirected to the form, which is
    # what makes the "Sign in to network" prompt appear automatically.
    @app.get("/{full_path:path}")
    def catch_all(full_path: str) -> RedirectResponse:
        log.debug("Captive redirect: /%s → %s", full_path, portal_url)
        return RedirectResponse(url=portal_url, status_code=302)

    return app
