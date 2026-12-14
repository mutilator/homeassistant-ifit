"""Speed and incline control for the iFIT Bluetooth integration."""

from __future__ import annotations

from homeassistant.components.number import (
    DEFAULT_MAX_VALUE,
    DEFAULT_MIN_VALUE,
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, Platform, UnitOfSpeed
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.unit_conversion import SpeedConverter

from .const import CONF_CONTROL, DOMAIN
from .coordinator import IFitConfigEntry, IFitCoordinator
from .entity import IFitEntity
from .protocol import TARGET_INCLINE, TARGET_SPEED, Field

# One change at a time.
PARALLEL_UPDATES = 1

# A box rather than a slider: a slip of the finger on a slider could send a
# running belt to its top speed. The units here are the console's.
NUMBERS: dict[Field, NumberEntityDescription] = {
    TARGET_SPEED: NumberEntityDescription(
        key=TARGET_SPEED.name,
        translation_key=TARGET_SPEED.name,
        device_class=NumberDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        native_step=0.1,
        mode=NumberMode.BOX,
    ),
    TARGET_INCLINE: NumberEntityDescription(
        key=TARGET_INCLINE.name,
        translation_key=TARGET_INCLINE.name,
        native_unit_of_measurement=PERCENTAGE,
        native_step=0.5,
        mode=NumberMode.BOX,
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IFitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the numbers, if control is allowed in the options."""
    coordinator = entry.runtime_data
    if entry.options.get(CONF_CONTROL, False):
        async_add_entities(IFitTarget(coordinator, *item) for item in NUMBERS.items())
        return
    registry = er.async_get(hass)
    for target in NUMBERS:
        unique_id = f"{coordinator.address}_{target.name}"
        if entity_id := registry.async_get_entity_id(Platform.NUMBER, DOMAIN, unique_id):
            registry.async_remove(entity_id)


class IFitTarget(IFitEntity, NumberEntity):
    """The speed or incline the belt is set to. Can be changed while it runs."""

    def __init__(
        self, coordinator: IFitCoordinator, target: Field, description: NumberEntityDescription
    ) -> None:
        """Initialize the number."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._target = target
        self._console_unit = description.native_unit_of_measurement

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit of Home Assistant's unit system, such as mph.

        Home Assistant converts sensors to it by itself, but not numbers.
        """
        units = self.coordinator.hass.config.units
        return units.get_converted_unit(self.device_class, self._console_unit) or self._console_unit

    def _from_console(self, value: float) -> float:
        if (unit := self.native_unit_of_measurement) == self._console_unit:
            return value
        return round(SpeedConverter.convert(value, self._console_unit, unit), 1)

    def _to_console(self, value: float) -> float:
        if (unit := self.native_unit_of_measurement) == self._console_unit:
            return value
        value = SpeedConverter.convert(value, unit, self._console_unit)
        # The limits shown are rounded, so they can be a little outside the real ones.
        return min(max(value, self._limits[0]), self._limits[1]) if self._limits else value

    @property
    def _limits(self) -> tuple[float, float] | None:
        console = self.coordinator.console
        return console.limits(self._target) if console else None

    @property
    def available(self) -> bool:
        """Never offer a change without knowing the treadmill's limits."""
        return super().available and self._limits is not None

    @property
    def native_min_value(self) -> float:
        """Return the treadmill's own minimum."""
        return self._from_console(self._limits[0]) if self._limits else DEFAULT_MIN_VALUE

    @property
    def native_max_value(self) -> float:
        """Return the treadmill's own maximum."""
        return self._from_console(self._limits[1]) if self._limits else DEFAULT_MAX_VALUE

    @property
    def native_value(self) -> float | None:
        """Return what the belt is set to, also when that was done on the console."""
        value = getattr(self.coordinator.data.telemetry, self._target.name)
        return None if value is None else self._from_console(value)

    async def async_set_native_value(self, value: float) -> None:
        """Change it."""
        await self.coordinator.async_set_target(self._target, self._to_console(value))
