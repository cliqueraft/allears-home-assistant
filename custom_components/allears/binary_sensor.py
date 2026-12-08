"""Binary sensor platform for AllEars."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import (
    ATTR_CONFIDENCE,
    ATTR_COUNT_TODAY,
    ATTR_FLOW_NAME,
    ATTR_LAST_HEARD,
    ATTR_SOUND_CLASS,
    BINARY_SENSOR_ACTIVE,
    BINARY_SENSOR_ACTIVE_WINDOW_SECONDS,
    DOMAIN,
    FLOW_ACTIVE_PREFIX,
    ICON_EAR,
)
from .coordinator import DATA_EVENT_SEQ, AllEarsDataUpdateCoordinator
from .sensor import _build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up AllEars binary sensors based on a config entry.

    Besides the phone-wide "Sound active" sensor, every flow gets its own
    sensor, added as flows are synced (or first fire) and removed when the
    app no longer has them.
    """
    coordinator: AllEarsDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AllEarsSoundActiveSensor(coordinator, entry)])

    registry = er.async_get(hass)
    known: dict[str, str] = {}  # unique_id -> flow name

    @callback
    def _sync_flow_sensors() -> None:
        wanted = {flow_unique_id(entry.entry_id, f): f for f in coordinator.flow_list}
        new = [
            AllEarsFlowActiveSensor(coordinator, entry, name)
            for uid, name in wanted.items()
            if uid not in known
        ]
        for uid in [u for u in known if u not in wanted]:
            known.pop(uid)
            entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, uid)
            if entity_id:
                registry.async_remove(entity_id)
        if new:
            known.update({e.unique_id: e.flow_name for e in new})
            async_add_entities(new)

    # Sensors of flows deleted while Home Assistant was off.
    prefix = f"{entry.entry_id}_{FLOW_ACTIVE_PREFIX}"
    wanted_now = {flow_unique_id(entry.entry_id, f) for f in coordinator.flow_list}
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            reg_entry.domain == "binary_sensor"
            and reg_entry.unique_id.startswith(prefix)
            and reg_entry.unique_id not in wanted_now
        ):
            registry.async_remove(reg_entry.entity_id)

    _sync_flow_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_sync_flow_sensors))


def flow_unique_id(entry_id: str, flow_name: str) -> str:
    """Unique id of a flow's binary sensor (stable for a given flow name)."""
    return f"{entry_id}_{FLOW_ACTIVE_PREFIX}{slugify(flow_name) or 'flow'}"


class AllEarsSoundActiveSensor(
    CoordinatorEntity[AllEarsDataUpdateCoordinator], BinarySensorEntity
):
    """Representation of an AllEars active binary sensor."""

    _attr_has_entity_name = True
    _attr_translation_key = BINARY_SENSOR_ACTIVE
    _attr_device_class = BinarySensorDeviceClass.SOUND
    _attr_icon = ICON_EAR

    def __init__(
        self, coordinator: AllEarsDataUpdateCoordinator, entry: ConfigEntry
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator)  # type: ignore[call-arg]
        self._attr_unique_id = f"{entry.entry_id}_{BINARY_SENSOR_ACTIVE}"
        self._attr_device_info = _build_device_info(entry)
        self._is_active: bool = False
        self._last_seq: int | None = None

    @property
    def is_on(self) -> bool:
        """Return True if the binary sensor is on."""
        return self._is_active

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return self._attr_device_info

    @callback
    def _handle_coordinator_update(self) -> None:
        """Turn on only for a new sound event.

        Flow registration and clear-history also refresh the coordinator;
        those must not switch the sensor on and fire automations.
        """
        data = self.coordinator.data or {}
        seq = data.get(DATA_EVENT_SEQ)
        if not data:
            # History cleared: switch off straight away.
            self._last_seq = None
            self._cancel_reset()
            if self._is_active:
                self._is_active = False
                self.async_write_ha_state()
            return
        if seq is not None and seq == self._last_seq:
            return
        self._last_seq = seq
        self._is_active = True

        self._cancel_reset()
        self.coordinator._reset_callback = async_call_later(
            self.hass,
            BINARY_SENSOR_ACTIVE_WINDOW_SECONDS,
            self._async_reset,
        )

        self.async_write_ha_state()

    @callback
    def _async_reset(self, _now: datetime) -> None:
        """Auto-reset sound_active to False after window expires."""
        self._is_active = False
        self.coordinator._reset_callback = None
        self.async_write_ha_state()

    @callback
    def _cancel_reset(self) -> None:
        """Cancel a pending auto-reset, if any."""
        if self.coordinator._reset_callback is not None:
            self.coordinator._reset_callback()
            self.coordinator._reset_callback = None

    async def async_will_remove_from_hass(self) -> None:
        """Clean up when removed from hass."""
        self._cancel_reset()
        await super().async_will_remove_from_hass()


class AllEarsFlowActiveSensor(
    CoordinatorEntity[AllEarsDataUpdateCoordinator], BinarySensorEntity
):
    """On for a short while after one particular flow fires.

    Like the per-type detection sensors of camera integrations: a tile per
    flow on a dashboard, and an entity to automate on without filters.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.SOUND
    # The name is the flow's own; the key lets the card tell these apart.
    _attr_translation_key = "flow_active"

    def __init__(
        self,
        coordinator: AllEarsDataUpdateCoordinator,
        entry: ConfigEntry,
        flow_name: str,
    ) -> None:
        """Initialize the flow sensor."""
        super().__init__(coordinator)  # type: ignore[call-arg]
        self.flow_name = flow_name
        self._attr_unique_id = flow_unique_id(entry.entry_id, flow_name)
        self._attr_name = flow_name
        self._attr_device_info = _build_device_info(entry)
        self._is_active = False
        self._last_seq: int | None = None
        self._unsub_reset: CALLBACK_TYPE | None = None

    @property
    def is_on(self) -> bool:
        """True while this flow's last detection is recent."""
        return self._is_active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Last sound of this flow, when it was heard and today's count."""
        last = self.coordinator.flow_last.get(self.flow_name, {})
        return {
            ATTR_FLOW_NAME: self.flow_name,
            ATTR_SOUND_CLASS: last.get(ATTR_SOUND_CLASS),
            ATTR_CONFIDENCE: last.get(ATTR_CONFIDENCE),
            ATTR_LAST_HEARD: last.get("heard_at"),
            ATTR_COUNT_TODAY: self.coordinator.flow_counts.get(self.flow_name, 0),
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        """Turn on only for a new sound from this flow."""
        data = self.coordinator.data or {}
        seq = data.get(DATA_EVENT_SEQ)
        if not data:
            self._cancel_reset()
            self._is_active = False
        elif (
            seq is not None
            and seq != self._last_seq
            and data.get(ATTR_FLOW_NAME) == self.flow_name
        ):
            self._last_seq = seq
            self._is_active = True
            self._cancel_reset()
            self._unsub_reset = async_call_later(
                self.hass, BINARY_SENSOR_ACTIVE_WINDOW_SECONDS, self._async_reset
            )
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Catch the detection that created this sensor (a flow never synced)."""
        await super().async_added_to_hass()
        data = self.coordinator.data or {}
        heard = dt_util.parse_datetime(str(data.get("last_updated") or ""))
        if data.get(ATTR_FLOW_NAME) == self.flow_name and heard is not None:
            age = (dt_util.utcnow() - heard).total_seconds()
            if 0 <= age < BINARY_SENSOR_ACTIVE_WINDOW_SECONDS:
                self._handle_coordinator_update()

    @callback
    def _async_reset(self, _now: datetime) -> None:
        """Switch off once the window has passed."""
        self._unsub_reset = None
        self._is_active = False
        self.async_write_ha_state()

    @callback
    def _cancel_reset(self) -> None:
        if self._unsub_reset is not None:
            self._unsub_reset()
            self._unsub_reset = None

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the pending reset."""
        self._cancel_reset()
        await super().async_will_remove_from_hass()
