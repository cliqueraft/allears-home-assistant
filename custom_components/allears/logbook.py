"""Describe AllEars events in the logbook.

Without this the logbook only shows "Last sound changed to Dog". With it each
detection reads "heard Dog (Doorbell, 87%)" under the phone's name, also on
the device page, because the entry points at the phone's Last sound entity.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    ATTR_CONFIDENCE,
    ATTR_DEVICE_ID,
    ATTR_FLOW_NAME,
    ATTR_SOUND_CLASS,
    DOMAIN,
    EVENT_SOUND_DETECTED,
    SENSOR_LAST_SOUND,
)


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, Any]]], None],
) -> None:
    """Register the description of allears_sound_detected."""

    @callback
    def async_describe(event: Event) -> dict[str, Any]:
        data = event.data
        name = "AllEars"
        entity_id: str | None = None
        device = dr.async_get(hass).async_get(str(data.get(ATTR_DEVICE_ID) or ""))
        if device is not None:
            name = device.name_by_user or device.name or name
            for entry_id in device.config_entries:
                entity_id = er.async_get(hass).async_get_entity_id(
                    "sensor", DOMAIN, f"{entry_id}_{SENSOR_LAST_SOUND}"
                )
                if entity_id:
                    break

        details = [str(data[ATTR_FLOW_NAME])] if data.get(ATTR_FLOW_NAME) else []
        confidence = data.get(ATTR_CONFIDENCE)
        if isinstance(confidence, (int, float)):
            details.append(f"{round(confidence * 100)}%")
        message = f"heard {data.get(ATTR_SOUND_CLASS, 'a sound')}"
        if details:
            message += f" ({', '.join(details)})"

        entry: dict[str, Any] = {"name": name, "message": message}
        if entity_id:
            entry["entity_id"] = entity_id
        return entry

    async_describe_event(DOMAIN, EVENT_SOUND_DETECTED, async_describe)
