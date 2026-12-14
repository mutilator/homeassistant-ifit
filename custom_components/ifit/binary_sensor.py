"""Binary sensors for the iFIT Bluetooth integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IFitConfigEntry, IFitCoordinator
from .entity import IFitEntity
from .models import MOVING


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IFitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities([IFitRunningSensor(coordinator), IFitConnectedSensor(coordinator)])


class IFitRunningSensor(IFitEntity, BinarySensorEntity):
    """Whether the belt is running."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: IFitCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, "running")

    @property
    def is_on(self) -> bool | None:
        """Return whether the belt is running."""
        status = self.coordinator.data.telemetry.status
        return None if status is None else status in MOVING


class IFitConnectedSensor(IFitEntity, BinarySensorEntity):
    """Whether Home Assistant is connected to the treadmill."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _live = False

    def __init__(self, coordinator: IFitCoordinator) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, "connected")

    @property
    def is_on(self) -> bool:
        """Return whether there is a connection."""
        return self.coordinator.data.connected
