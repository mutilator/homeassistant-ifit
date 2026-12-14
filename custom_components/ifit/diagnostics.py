"""Diagnostics for the iFIT Bluetooth integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_ACTIVATION_CODE, CONF_CONTROL
from .coordinator import IFitConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IFitConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry. The serial number is never read out."""
    coordinator = entry.runtime_data
    data, console = coordinator.data, coordinator.console
    return {
        "title": entry.title,
        "monitoring": coordinator.monitoring,
        "connected": data.connected,
        "last_error": coordinator.last_error,
        "control": entry.options.get(CONF_CONTROL, False),
        "own_activation_code": CONF_ACTIVATION_CODE in entry.options,
        "activated": coordinator.activated,
        "console": None
        if console is None
        else {**asdict(console), "supported": sorted(console.supported)},
        "telemetry": asdict(data.telemetry),
        "last_workout": data.last_workout.as_dict() if data.last_workout else None,
    }
