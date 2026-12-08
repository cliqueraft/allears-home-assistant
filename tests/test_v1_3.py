"""Tests for 1.3: daily tallies, confidence, per-flow sensors, logbook and
diagnostics."""

from __future__ import annotations

import time
from datetime import timedelta
from http import HTTPStatus
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.allears.binary_sensor import flow_unique_id
from custom_components.allears.const import (
    BINARY_SENSOR_ACTIVE_WINDOW_SECONDS,
    DOMAIN,
    SENSOR_CONFIDENCE,
    SENSOR_DETECTIONS_TODAY,
)
from custom_components.allears.coordinator import AllEarsDataUpdateCoordinator
from custom_components.allears.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import ENTRY_ID_FOR_TESTS, WEBHOOK_ID_FOR_TESTS


def _entity(hass: HomeAssistant, domain: str, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def _flow_entity(hass: HomeAssistant, flow: str) -> str | None:
    return _entity(hass, "binary_sensor", flow_unique_id(ENTRY_ID_FOR_TESTS, flow))


async def _send(client: Any, flow: str, sound: str = "Dog", score: float = 0.9) -> None:
    resp = await client.get(
        f"/api/webhook/{WEBHOOK_ID_FOR_TESTS}",
        params={
            "app": "AllEars",
            "flow": flow,
            "sound": sound,
            "score": str(score),
            "ts": str(int(time.time() * 1000)),
        },
    )
    assert resp.status == HTTPStatus.OK


async def _register(client: Any, flows: str) -> None:
    resp = await client.get(
        f"/api/webhook/{WEBHOOK_ID_FOR_TESTS}",
        params={"action": "register_flows", "flows": flows},
    )
    assert resp.status == HTTPStatus.OK


def _coordinator(hass: HomeAssistant) -> AllEarsDataUpdateCoordinator:
    return hass.data[DOMAIN][ENTRY_ID_FOR_TESTS]


@pytest.mark.asyncio
async def test_detections_today_and_confidence(
    hass: HomeAssistant, hass_client_no_auth: Any, setup_integration: MockConfigEntry
) -> None:
    """Each sound counts, per flow and per sound; confidence is in percent."""
    client = await hass_client_no_auth()
    await _send(client, "Doorbell", "Doorbell", 0.8)
    await _send(client, "Doorbell", "Doorbell", 0.9)
    await _send(client, "Pets", "Dog", 0.555)
    await hass.async_block_till_done()
    await client.close()

    today = hass.states.get(
        _entity(hass, "sensor", f"{ENTRY_ID_FOR_TESTS}_{SENSOR_DETECTIONS_TODAY}")
    )
    assert today.state == "3"
    assert today.attributes["by_flow"] == {"Doorbell": 2, "Pets": 1}
    assert today.attributes["by_sound"] == {"Doorbell": 2, "Dog": 1}
    assert today.attributes["top_sound"] == "Doorbell"
    assert today.attributes["state_class"] == "total_increasing"

    conf = hass.states.get(
        _entity(hass, "sensor", f"{ENTRY_ID_FOR_TESTS}_{SENSOR_CONFIDENCE}")
    )
    assert float(conf.state) == pytest.approx(55.5)
    assert conf.attributes["unit_of_measurement"] == "%"


@pytest.mark.asyncio
async def test_test_sound_is_not_counted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """allears.test_webhook checks automations; it is not a real detection."""
    await hass.services.async_call(DOMAIN, "test_webhook", {}, blocking=True)
    await hass.async_block_till_done()
    coordinator = _coordinator(hass)
    assert coordinator.count_today == 0
    assert "Test Flow" not in coordinator.flow_list
    assert _flow_entity(hass, "Test Flow") is None


@pytest.mark.asyncio
async def test_counters_reset_at_midnight(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    setup_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """At local midnight today's numbers go back to zero."""
    client = await hass_client_no_auth()
    await _send(client, "Doorbell")
    await hass.async_block_till_done()
    await client.close()
    assert _coordinator(hass).count_today == 1

    midnight = dt_util.start_of_local_day() + timedelta(days=1)
    freezer.move_to(midnight)
    async_fire_time_changed(hass, midnight)
    await hass.async_block_till_done()

    coordinator = _coordinator(hass)
    assert coordinator.count_today == 0
    assert coordinator.flow_counts == {}
    state = hass.states.get(
        _entity(hass, "sensor", f"{ENTRY_ID_FOR_TESTS}_{SENSOR_DETECTIONS_TODAY}")
    )
    assert state.state == "0"


@pytest.mark.asyncio
async def test_counters_survive_a_restart(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    setup_integration: MockConfigEntry,
) -> None:
    """Unloading writes the tallies; loading them again restores them."""
    client = await hass_client_no_auth()
    await _send(client, "Doorbell", "Knock")
    await hass.async_block_till_done()
    await client.close()

    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()

    coordinator = _coordinator(hass)
    assert coordinator.count_today == 1
    assert coordinator.flow_counts == {"Doorbell": 1}
    assert coordinator.flow_last["Doorbell"]["sound_class"] == "Knock"


@pytest.mark.asyncio
async def test_stale_counters_from_another_day_are_dropped(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Counters saved yesterday do not show up as today's."""
    hass_storage[f"allears_flows.{ENTRY_ID_FOR_TESTS}"] = {
        "version": 1,
        "key": f"allears_flows.{ENTRY_ID_FOR_TESTS}",
        "data": {
            "flows": ["Doorbell"],
            "today": {"date": "2000-01-01", "count": 9, "flows": {"Doorbell": 9}},
        },
    }
    coordinator = AllEarsDataUpdateCoordinator(hass, ENTRY_ID_FOR_TESTS)
    await coordinator.async_load_flows()
    assert coordinator.flow_list == ["Doorbell"]
    assert coordinator.count_today == 0
    assert coordinator.flow_counts == {}


@pytest.mark.asyncio
async def test_flow_sensors_follow_the_synced_flows(
    hass: HomeAssistant, hass_client_no_auth: Any, setup_integration: MockConfigEntry
) -> None:
    """A sensor per synced flow; a flow removed in the app loses its sensor."""
    client = await hass_client_no_auth()
    await _register(client, "Doorbell,Baby cry")
    await hass.async_block_till_done()
    doorbell = _flow_entity(hass, "Doorbell")
    assert doorbell is not None
    assert _flow_entity(hass, "Baby cry") is not None
    state = hass.states.get(doorbell)
    assert state.state == "off"
    assert state.attributes["device_class"] == "sound"
    assert state.attributes["flow_name"] == "Doorbell"

    await _register(client, "Doorbell")
    await hass.async_block_till_done()
    await client.close()
    assert _flow_entity(hass, "Baby cry") is None
    assert _flow_entity(hass, "Doorbell") == doorbell


@pytest.mark.asyncio
async def test_only_the_firing_flow_turns_on(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    setup_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The flow's sensor turns on, the others stay off, then it resets."""
    client = await hass_client_no_auth()
    await _register(client, "Doorbell,Pets")
    await hass.async_block_till_done()
    await _send(client, "Pets", "Dog", 0.7)
    await hass.async_block_till_done()
    await client.close()

    pets = hass.states.get(_flow_entity(hass, "Pets"))
    assert pets.state == "on"
    assert pets.attributes["sound_class"] == "Dog"
    assert pets.attributes["detections_today"] == 1
    assert pets.attributes["last_heard"] is not None
    assert hass.states.get(_flow_entity(hass, "Doorbell")).state == "off"

    freezer.tick(timedelta(seconds=BINARY_SENSOR_ACTIVE_WINDOW_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(_flow_entity(hass, "Pets")).state == "off"


@pytest.mark.asyncio
async def test_unsynced_flow_gets_a_sensor_when_it_fires(
    hass: HomeAssistant, hass_client_no_auth: Any, setup_integration: MockConfigEntry
) -> None:
    """A flow the app never synced still exists once it fires."""
    client = await hass_client_no_auth()
    await _send(client, "Garage", "Car horn")
    await hass.async_block_till_done()
    await client.close()

    entity_id = _flow_entity(hass, "Garage")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "on"
    assert "Garage" in _coordinator(hass).flow_list


@pytest.mark.asyncio
async def test_clear_history_turns_flow_sensors_off(
    hass: HomeAssistant, hass_client_no_auth: Any, setup_integration: MockConfigEntry
) -> None:
    """Clear history switches the flow sensors off too."""
    client = await hass_client_no_auth()
    await _send(client, "Doorbell")
    await hass.async_block_till_done()
    await client.close()
    await hass.services.async_call(DOMAIN, "clear_history", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(_flow_entity(hass, "Doorbell")).state == "off"
    conf = hass.states.get(
        _entity(hass, "sensor", f"{ENTRY_ID_FOR_TESTS}_{SENSOR_CONFIDENCE}")
    )
    assert conf.state == "unknown"


@pytest.mark.asyncio
async def test_logbook_describes_detections(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The logbook line names the phone, the sound, the flow and confidence."""
    from custom_components.allears.logbook import async_describe_events

    described: dict[str, Any] = {}

    def _register_describer(domain: str, event_type: str, fn: Any) -> None:
        described[event_type] = fn

    async_describe_events(hass, _register_describer)
    coordinator = _coordinator(hass)

    class _Event:
        data = {
            "device_id": coordinator.device_id,
            "flow_name": "Doorbell",
            "sound_class": "Knock",
            "confidence": 0.874,
        }

    entry = described["allears_sound_detected"](_Event())
    assert entry["name"] == "Test AllEars Device"
    assert entry["message"] == "heard Knock (Doorbell, 87%)"
    assert entry["entity_id"].startswith("sensor.")


@pytest.mark.asyncio
async def test_diagnostics_hide_the_webhook_id(
    hass: HomeAssistant, hass_client_no_auth: Any, setup_integration: MockConfigEntry
) -> None:
    """Diagnostics help debugging without leaking the secret URL."""
    client = await hass_client_no_auth()
    await _send(client, "Doorbell")
    await hass.async_block_till_done()
    await client.close()

    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert WEBHOOK_ID_FOR_TESTS not in str(diag)
    assert diag["loaded"] is True
    assert diag["today"]["count"] == 1
    assert diag["flows"] == ["Doorbell"]
    assert diag["webhook_id_length"] == len(WEBHOOK_ID_FOR_TESTS)
