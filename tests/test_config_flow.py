"""Tests for the config flow."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ifit.const import DOMAIN

from .conftest import ADDRESS, TITLE, service_info

DISCOVERED = "custom_components.ifit.config_flow.async_discovered_service_info"


@pytest.fixture(autouse=True)
def no_setup():
    """Don't set the entry up; these tests are about the flow."""
    with patch("custom_components.ifit.async_setup_entry", return_value=True):
        yield


async def test_bluetooth_discovery(hass: HomeAssistant) -> None:
    """A discovered treadmill is confirmed and created, with nothing to type in."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    assert result["description_placeholders"] == {"name": TITLE}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE
    assert result["data"] == {CONF_ADDRESS: ADDRESS}
    assert result["result"].unique_id == ADDRESS


async def test_bluetooth_discovery_without_a_code(hass: HomeAssistant) -> None:
    """Without the console's code the address names it."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(manufacturer_data={})
    )
    assert result["description_placeholders"] == {"name": "Treadmill 5566"}


async def test_bluetooth_discovery_of_something_else(hass: HomeAssistant) -> None:
    """The company id alone isn't enough."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_BLUETOOTH},
        data=service_info(manufacturer_data={421: b"\x01\x02\x03\x04"}, uuids=[]),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_bluetooth_discovery_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """A configured treadmill is not offered again."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_picks_a_treadmill(hass: HomeAssistant) -> None:
    """Only consoles are offered."""
    other = service_info("AA:AA:AA:AA:AA:AA", manufacturer_data={76: b"\x01"}, uuids=[])
    with patch(DISCOVERED, return_value=[service_info(), other]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["data_schema"].schema[CONF_ADDRESS].container == {ADDRESS: TITLE}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: ADDRESS}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == TITLE


async def test_user_nothing_found(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Configured treadmills don't count."""
    with patch(DISCOVERED, return_value=[service_info()]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"
