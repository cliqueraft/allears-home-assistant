"""Diagnostics for AllEars (Settings → Devices → AllEars → Download diagnostics)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_WEBHOOK_ID, DOMAIN
from .coordinator import AllEarsDataUpdateCoordinator

# The webhook id is the secret that lets anyone post sounds: never share it.
TO_REDACT = {CONF_WEBHOOK_ID, "unique_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return what helps debug a phone that does not report."""
    coordinator: AllEarsDataUpdateCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    info: dict[str, Any] = {
        "entry": async_redact_data(
            {
                "title": entry.title,
                "data": dict(entry.data),
                "unique_id": entry.unique_id,
            },
            TO_REDACT,
        ),
        "webhook_id_length": len(str(entry.data.get(CONF_WEBHOOK_ID, ""))),
    }
    if coordinator is None:
        info["loaded"] = False
        return info
    info.update(
        {
            "loaded": True,
            "last_seen": coordinator.last_seen.isoformat()
            if coordinator.last_seen
            else None,
            "flows": coordinator.flow_list,
            "today": {
                "date": coordinator.today,
                "count": coordinator.count_today,
                "by_flow": coordinator.flow_counts,
                "by_sound": coordinator.sound_counts,
            },
            "last_event": dict(coordinator.data or {}),
        }
    )
    return info
