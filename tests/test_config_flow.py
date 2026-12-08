"""Tests for the AllEars config flow."""

from __future__ import annotations

import base64
import json
from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.network import NoURLAvailableError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.allears.const import (
    CONF_DEVICE_NAME,
    CONF_NEW_WEBHOOK,
    CONF_WEBHOOK_ID,
    DOMAIN,
)
from custom_components.allears.pairing import (
    WebhookUrls,
    description_placeholders,
    pairing_payload,
)

from .conftest import DEVICE_NAME_FOR_TESTS, WEBHOOK_ID_FOR_TESTS

try:
    from homeassistant.core_config import async_process_ha_core_config
except ImportError:  # HA < 2024.11
    from homeassistant.config import (  # type: ignore[attr-defined,no-redef]
        async_process_ha_core_config,
    )


@pytest.mark.asyncio
async def test_flow_user_step_shows_form(hass: HomeAssistant) -> None:
    """Test the user step shows the form correctly."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert "data_schema" in result
    assert CONF_DEVICE_NAME in result["data_schema"].schema


@pytest.mark.asyncio
async def test_flow_user_step_advances_to_webhook_url_step(hass: HomeAssistant) -> None:
    """Test submitting the user step advances to the webhook URL step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: DEVICE_NAME_FOR_TESTS}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "webhook_url"
    assert "description_placeholders" in result
    assert "webhook_url" in result["description_placeholders"]
    webhook_url: str = result["description_placeholders"]["webhook_url"]
    assert "/api/webhook/" in webhook_url


@pytest.mark.asyncio
async def test_flow_webhook_url_step_creates_entry(hass: HomeAssistant) -> None:
    """Test completing the webhook URL step creates a config entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: DEVICE_NAME_FOR_TESTS}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == DEVICE_NAME_FOR_TESTS
    assert "data" in result
    assert CONF_WEBHOOK_ID in result["data"]
    assert result["data"][CONF_DEVICE_NAME] == DEVICE_NAME_FOR_TESTS
    webhook_id: str = result["data"][CONF_WEBHOOK_ID]
    assert isinstance(webhook_id, str)
    assert len(webhook_id) > 0


@pytest.mark.asyncio
async def test_flow_allows_a_second_phone(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A second phone gets its own entry and webhook."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: "Kitchen tablet"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WEBHOOK_ID] != mock_config_entry.data[CONF_WEBHOOK_ID]
    # Home Assistant's own generator: 32 random bytes as hex.
    assert len(result["data"][CONF_WEBHOOK_ID]) == 64


@pytest.mark.asyncio
async def test_flow_rejects_duplicate_name(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Two phones cannot share a name."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: DEVICE_NAME_FOR_TESTS}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_DEVICE_NAME: "name_in_use"}


@pytest.mark.asyncio
async def test_options_flow_allows_device_rename(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test the options flow correctly updates the device name."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] == FlowResultType.FORM

    renamed_device: str = "Renamed Device"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: renamed_device}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_get_entry(mock_config_entry.entry_id)
    assert entry.data[CONF_DEVICE_NAME] == renamed_device
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_webhook_step_shows_pairing_qr(hass: HomeAssistant) -> None:
    """The URL step carries a QR code the app can decode back to the URL."""
    await async_process_ha_core_config(
        hass, {"internal_url": "http://192.168.1.20:8123"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_DEVICE_NAME: "Nursery phone"}
    )
    placeholders = result["description_placeholders"]
    qr = placeholders["qr_code"]
    assert qr.startswith('<ha-qr-code data="allears://pair/')
    payload = qr.split('data="', 1)[1].split('"', 1)[0]
    data = _decode(payload)
    assert data["v"] == 1
    assert data["name"] == "Nursery phone"
    assert data["local"] == placeholders["webhook_url"]
    assert data["local"].startswith("http://192.168.1.20:8123/api/webhook/")
    assert "remote" not in data


@pytest.mark.asyncio
async def test_pairing_without_any_url_explains_instead_of_qr(
    hass: HomeAssistant,
) -> None:
    """No URL known: no QR, a hint instead, and a placeholder URL to edit."""
    with patch(
        "custom_components.allears.pairing.get_url",
        side_effect=NoURLAvailableError,
    ):
        placeholders = description_placeholders(hass, "Phone", "abc")
    assert "ha-qr-code" not in placeholders["qr_code"]
    assert placeholders["webhook_url"].endswith("/api/webhook/abc")
    assert placeholders["remote_url"].startswith("not set up")


def test_pairing_payload_includes_remote_url() -> None:
    """Remote URL travels in the QR when there is one."""
    payload = pairing_payload(
        "Phone", WebhookUrls("http://ha.local:8123/x", "https://ha.example/x")
    )
    data = _decode(payload)
    assert data["remote"] == "https://ha.example/x"
    # Safe inside an HTML attribute and markdown: base64url, no padding.
    assert all(c.isalnum() or c in "-_:/" for c in payload)


@pytest.mark.asyncio
async def test_options_flow_shows_qr(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Configure shows the QR code for the existing URL."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["description_placeholders"]["webhook_id"] == WEBHOOK_ID_FOR_TESTS
    assert "ha-qr-code" in result["description_placeholders"]["qr_code"]


@pytest.mark.asyncio
async def test_options_flow_replaces_webhook(
    hass: HomeAssistant,
    hass_client_no_auth: Any,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Replacing the URL makes a long new id and the old URL stops working."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_DEVICE_NAME: DEVICE_NAME_FOR_TESTS, CONF_NEW_WEBHOOK: True},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "new_webhook"
    new_id = result["description_placeholders"]["webhook_id"]
    assert len(new_id) == 64

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    entry = hass.config_entries.async_get_entry(mock_config_entry.entry_id)
    assert entry.data[CONF_WEBHOOK_ID] == new_id
    assert entry.unique_id == new_id

    client = await hass_client_no_auth()
    params = {"action": "register_flows", "flows": "Doorbell"}
    old = await client.get(f"/api/webhook/{WEBHOOK_ID_FOR_TESTS}", params=params)
    new = await client.get(f"/api/webhook/{new_id}", params=params)
    await client.close()
    # An unknown webhook id is answered 200 by Home Assistant but handled by
    # nobody: check the routing through the stored flows instead.
    assert new.status == HTTPStatus.OK
    coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
    assert coordinator.webhook_id == new_id
    assert coordinator.flow_list == ["Doorbell"]
    assert old.status == HTTPStatus.OK
    assert not any(
        h.get("domain") == DOMAIN and wid == WEBHOOK_ID_FOR_TESTS
        for wid, h in hass.data.get("webhook", {}).items()
    )


def _decode(payload: str) -> dict[str, Any]:
    body = payload.removeprefix("allears://pair/")
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
