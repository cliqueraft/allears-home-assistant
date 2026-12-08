"""Webhook URLs and the pairing QR code for the AllEars app.

The setup and Configure screens show a QR code that the AllEars app scans,
so nobody has to type a 64-character webhook URL on a phone. The QR is drawn
by the frontend's own ``<ha-qr-code>`` element (allowed in flow descriptions),
so the integration needs no QR library.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import PAIRING_SCHEME, PAIRING_VERSION


@dataclass(frozen=True)
class WebhookUrls:
    """The webhook URL on the home network and, if set up, from anywhere."""

    local: str | None
    remote: str | None

    @property
    def any(self) -> bool:
        """True if at least one usable URL exists."""
        return bool(self.local or self.remote)


def webhook_urls(hass: HomeAssistant, webhook_id: str) -> WebhookUrls:
    """Return the webhook URLs Home Assistant knows how to reach."""
    path = f"/api/webhook/{webhook_id}"
    try:
        local: str | None = get_url(hass, allow_external=False) + path
    except NoURLAvailableError:
        local = None
    try:
        remote: str | None = (
            get_url(hass, allow_internal=False, allow_cloud=False) + path
        )
    except NoURLAvailableError:
        remote = None
    return WebhookUrls(local, remote)


def pairing_payload(name: str, urls: WebhookUrls) -> str:
    """Return the text encoded in the pairing QR code.

    ``allears://pair/<base64url JSON>``: the app decodes it and offers the
    home or remote URL. base64url keeps the payload free of characters that
    markdown or HTML attributes would touch.
    """
    data: dict[str, object] = {"v": PAIRING_VERSION, "name": name}
    if urls.local:
        data["local"] = urls.local
    if urls.remote:
        data["remote"] = urls.remote
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    return PAIRING_SCHEME + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def description_placeholders(
    hass: HomeAssistant, name: str, webhook_id: str
) -> dict[str, str]:
    """Placeholders shared by the setup and Configure screens."""
    urls = webhook_urls(hass, webhook_id)
    qr = (
        f'<ha-qr-code data="{pairing_payload(name, urls)}" '
        'error-correction-level="low" scale="5" margin="2"></ha-qr-code>'
        if urls.any
        else "*No Home Assistant URL is set up, so there is no QR code. "
        "Set one under Settings → System → Network.*"
    )
    return {
        "qr_code": qr,
        "webhook_url": urls.local
        or f"http://<your-ha-ip>:8123/api/webhook/{webhook_id}",
        "remote_url": urls.remote
        or "not set up (Settings → System → Network → Home Assistant URL)",
        "webhook_id": webhook_id,
    }
