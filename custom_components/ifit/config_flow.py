"""Config flow for the iFIT Bluetooth integration."""

from __future__ import annotations

from typing import Any

from bleak.exc import BleakError
import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .const import CONF_ACTIVATION_CODE, CONF_CONTROL, DOMAIN
from .coordinator import IFitConfigEntry
from .protocol import ACTIVATION_CODE_SIZE, console_code, is_console
from .session import IFitError, IFitNotActivated


def _title(info: BluetoothServiceInfoBleak) -> str:
    """Name a treadmill after the code on its console, e.g. "Treadmill DBBA"."""
    code = console_code(info.manufacturer_data) or info.address.replace(":", "")[-4:].upper()
    return f"Treadmill {code}"


class IFitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for iFIT treadmills."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: IFitConfigEntry) -> IFitOptionsFlow:
        """Return the options flow."""
        return IFitOptionsFlow()

    def __init__(self) -> None:
        """Initialize the flow."""
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._titles: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a treadmill found by Bluetooth discovery."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if not is_console(discovery_info.manufacturer_data, discovery_info.service_uuids):
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered treadmill."""
        assert self._discovery is not None
        title = _title(self._discovery)
        if user_input is not None:
            return self.async_create_entry(
                title=title, data={CONF_ADDRESS: self._discovery.address}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm", description_placeholders={"name": title}
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a treadmill from those in Bluetooth range."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._titles[address], data={CONF_ADDRESS: address}
            )

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if info.address not in configured and is_console(
                info.manufacturer_data, info.service_uuids
            ):
                self._titles[info.address] = _title(info)
        if not self._titles:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(self._titles)}),
        )


def _parse_code(text: str) -> bytes | None:
    """Read an activation code, however its bytes are separated."""
    try:
        code = bytes.fromhex(text.replace(":", " ").replace("-", " "))
    except ValueError:
        return None
    return code if len(code) == ACTIVATION_CODE_SIZE else None


class IFitOptionsFlow(OptionsFlowWithReload):
    """Allow control of the treadmill, once it has accepted an activation code.

    The code is worked out from the treadmill's own answers. Only if it refuses
    that one is the user asked for a code.
    """

    config_entry: IFitConfigEntry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose whether Home Assistant may control the treadmill."""
        options = self.config_entry.options
        allowed = options.get(CONF_CONTROL, False)
        errors: dict[str, str] = {}
        if user_input is not None:
            wanted = user_input[CONF_CONTROL]
            error = await self._activate() if wanted and not allowed else None
            if error is None:
                return self.async_create_entry(data={**options, CONF_CONTROL: wanted})
            if error == "activation_refused":
                return await self.async_step_activation_code()
            errors["base"] = error
            allowed = wanted
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({vol.Required(CONF_CONTROL, default=allowed): bool}),
            errors=errors,
        )

    async def async_step_activation_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a code, because the treadmill refused the calculated one."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if (code := _parse_code(user_input[CONF_ACTIVATION_CODE])) is None:
                errors[CONF_ACTIVATION_CODE] = "invalid_code"
            elif (error := await self._activate(code)) is None:
                return self.async_create_entry(
                    data={CONF_CONTROL: True, CONF_ACTIVATION_CODE: code.hex()}
                )
            else:
                errors["base"] = error
        return self.async_show_form(
            step_id="activation_code",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_ACTIVATION_CODE): str}), user_input
            ),
            errors=errors,
        )

    async def _activate(self, code: bytes | None = None) -> str | None:
        """Try a code on the treadmill. Returns an error key, or None if it worked."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return "not_connected"
        try:
            await self.config_entry.runtime_data.async_activate(code)
        except IFitNotActivated:
            return "activation_refused"
        except (BleakError, IFitError, TimeoutError):
            return "not_connected"
        return None
