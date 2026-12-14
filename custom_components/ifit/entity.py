"""Base entity for the iFIT Bluetooth integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import MANUFACTURER
from .coordinator import IFitCoordinator


class IFitEntity(CoordinatorEntity[IFitCoordinator]):
    """An entity of one treadmill."""

    _attr_has_entity_name = True
    # Live values exist only while connected. Entities that stay valid when the
    # treadmill is off set this to False.
    _live = True

    def __init__(self, coordinator: IFitCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        # The model and firmware are filled in once the console has told us.
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            manufacturer=MANUFACTURER,
            name=coordinator.config_entry.title,
        )

    @property
    def available(self) -> bool:
        """Whether the value can be trusted right now."""
        return self.coordinator.data.connected or not self._live
