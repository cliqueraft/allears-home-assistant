"""Config flow for AllEars integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_DEVICE_NAME,
    CONF_NEW_WEBHOOK,
    CONF_WEBHOOK_ID,
    DEFAULT_DEVICE_NAME,
    DOMAIN,
)
from .pairing import description_placeholders


class AllEarsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for AllEars. One entry per phone."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._device_name: str | None = None
        self._webhook_id: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask for a name for this phone."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_DEVICE_NAME].strip()
            if not name:
                errors[CONF_DEVICE_NAME] = "name_required"
            elif any(e.title == name for e in self._async_current_entries()):
                errors[CONF_DEVICE_NAME] = "name_in_use"
            else:
                self._device_name = name
                # The id is the only secret guarding an endpoint that may be
                # reachable from the internet: use Home Assistant's own
                # generator (256 bits) rather than a short token.
                self._webhook_id = webhook.async_generate_id()
                await self.async_set_unique_id(self._webhook_id)
                return await self.async_step_webhook_url()

        default = (
            DEFAULT_DEVICE_NAME
            if not self._async_current_entries()
            else f"{DEFAULT_DEVICE_NAME} {len(self._async_current_entries()) + 1}"
        )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE_NAME, default=default): str}
            ),
            errors=errors,
        )

    async def async_step_webhook_url(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show the pairing QR code (and the URL) for the app."""
        webhook_id = self._webhook_id or ""
        name = self._device_name or DEFAULT_DEVICE_NAME
        if user_input is not None:
            return self.async_create_entry(
                title=name,
                data={CONF_WEBHOOK_ID: webhook_id, CONF_DEVICE_NAME: name},
            )

        return self.async_show_form(
            step_id="webhook_url",
            description_placeholders=description_placeholders(
                self.hass, name, webhook_id
            ),
        )

    @staticmethod
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> AllEarsOptionsFlow:
        """Return the options flow for this entry."""
        return AllEarsOptionsFlow(config_entry)


class AllEarsOptionsFlow(config_entries.OptionsFlow):
    """Rename the phone, pair it again, or replace its webhook URL."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialise the options flow with the existing entry."""
        self._entry = config_entry
        self._name: str = config_entry.data.get(CONF_DEVICE_NAME, DEFAULT_DEVICE_NAME)
        self._new_webhook_id: str | None = None

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Show the pairing QR code, the name and the replace option."""
        if user_input is not None:
            self._name = user_input[CONF_DEVICE_NAME].strip() or self._name
            if user_input.get(CONF_NEW_WEBHOOK):
                self._new_webhook_id = webhook.async_generate_id()
                return await self.async_step_new_webhook()
            return self._finish({CONF_DEVICE_NAME: self._name})

        webhook_id: str = self._entry.data[CONF_WEBHOOK_ID]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE_NAME, default=self._name): str,
                    vol.Optional(CONF_NEW_WEBHOOK, default=False): bool,
                }
            ),
            description_placeholders=description_placeholders(
                self.hass, self._name, webhook_id
            ),
        )

    async def async_step_new_webhook(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Show the QR code for the new URL; the old one stops on submit."""
        new_id = self._new_webhook_id or ""
        if user_input is not None:
            return self._finish(
                {CONF_DEVICE_NAME: self._name, CONF_WEBHOOK_ID: new_id},
                unique_id=new_id,
            )
        return self.async_show_form(
            step_id="new_webhook",
            description_placeholders=description_placeholders(
                self.hass, self._name, new_id
            ),
        )

    def _finish(
        self, changes: dict[str, Any], unique_id: str | None = None
    ) -> FlowResult:
        """Save the changes; the update listener reloads the entry."""
        extra: dict[str, Any] = {"unique_id": unique_id} if unique_id else {}
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={**self._entry.data, **changes},
            title=changes[CONF_DEVICE_NAME],
            **extra,
        )
        return self.async_create_entry(title="", data={})
