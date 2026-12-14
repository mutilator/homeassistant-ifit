"""Sensors for the iFIT Bluetooth integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfPower, UnitOfSpeed, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import IFitConfigEntry, IFitCoordinator
from .entity import IFitEntity
from .models import STATUSES, Telemetry

UNIT_BPM = "bpm"
UNIT_KCAL = "kcal"


@dataclass(frozen=True, kw_only=True)
class IFitSensorEntityDescription(SensorEntityDescription):
    """Describes a sensor with a live value."""

    value_fn: Callable[[Telemetry], StateType]
    attrs_fn: Callable[[Telemetry], dict[str, Any]] | None = None


SENSORS: tuple[IFitSensorEntityDescription, ...] = (
    IFitSensorEntityDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUSES,
        value_fn=lambda t: t.status,
    ),
    IFitSensorEntityDescription(
        key="speed",
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda t: t.speed,
    ),
    IFitSensorEntityDescription(
        key="incline",
        translation_key="incline",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda t: t.incline,
    ),
    # These three count up during a workout and start again at 0 with the next.
    IFitSensorEntityDescription(
        key="distance",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.METERS,
        suggested_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
        value_fn=lambda t: t.distance,
    ),
    IFitSensorEntityDescription(
        key="duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0,
        value_fn=lambda t: t.duration,
    ),
    IFitSensorEntityDescription(
        key="calories",
        translation_key="calories",
        native_unit_of_measurement=UNIT_KCAL,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0,
        value_fn=lambda t: None if t.calories is None else round(t.calories, 1),
    ),
    IFitSensorEntityDescription(
        key="heart_rate",
        translation_key="heart_rate",
        native_unit_of_measurement=UNIT_BPM,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda t: t.heart_rate,
        attrs_fn=lambda t: {"source": t.heart_rate_source},
    ),
    IFitSensorEntityDescription(
        key="power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        # The console's estimate of the runner's effort, not a measurement.
        entity_registry_enabled_default=False,
        value_fn=lambda t: t.power,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IFitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [*(IFitSensor(coordinator, d) for d in SENSORS), IFitLastWorkoutSensor(coordinator)]
    )


class IFitSensor(IFitEntity, SensorEntity):
    """A live value."""

    entity_description: IFitSensorEntityDescription

    def __init__(
        self, coordinator: IFitCoordinator, description: IFitSensorEntityDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data.telemetry)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data.telemetry)


class IFitLastWorkoutSensor(IFitEntity, SensorEntity):
    """When the last workout ended, with its summary as attributes."""

    _attr_translation_key = "last_workout"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _live = False

    def __init__(self, coordinator: IFitCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, "last_workout")

    @property
    def native_value(self) -> datetime | None:
        """Return when the workout ended."""
        workout = self.coordinator.data.last_workout
        return workout.ended_at if workout else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the workout summary."""
        workout = self.coordinator.data.last_workout
        if workout is None:
            return None
        return {k: v for k, v in workout.as_dict().items() if k != "ended_at"}
