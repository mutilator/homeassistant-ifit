"""The monitoring switch of the iFIT Bluetooth integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IFitConfigEntry, IFitCoordinator
from .entity import IFitEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IFitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([IFitMonitoringSwitch(entry.runtime_data)])


class IFitMonitoringSwitch(IFitEntity, SwitchEntity):
    """Whether Home Assistant may hold the treadmill's Bluetooth connection.

    Switching it off frees the connection for the iFIT app. It never does
    anything to the treadmill itself.
    """

    _attr_translation_key = "monitoring"
    _attr_entity_category = EntityCategory.CONFIG
    _live = False

    def __init__(self, coordinator: IFitCoordinator) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, "monitoring")

    @property
    def is_on(self) -> bool:
        """Return whether monitoring is on."""
        return self.coordinator.monitoring

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Connect whenever the treadmill is on."""
        await self.coordinator.async_set_monitoring(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disconnect and stay away."""
        await self.coordinator.async_set_monitoring(False)
