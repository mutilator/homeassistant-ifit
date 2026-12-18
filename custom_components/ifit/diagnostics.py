"""Diagnostics for the iFIT Bluetooth integration.

Diagnostics files get attached to public issues, so they hold no workout or
health data: no heart rate, speed, distance or calories, live or from the last
workout, and not the treadmill's lifetime totals. They also leave out the
entry title, which carries the console's pairing code or part of the Bluetooth
address and may have been renamed. The serial number is never read out. What
remains is what is needed to support another model: what the console is, what
it reports, its limits and whether it accepted activation.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_ACTIVATION_CODE, CONF_CONTROL
from .coordinator import IFitConfigEntry
from .protocol import MOTOR_TOTAL_DISTANCE, TOTAL_TIME

# Machine values that are usage history rather than what the console can do.
_USAGE = {MOTOR_TOTAL_DISTANCE.name, TOTAL_TIME.name}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IFitConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data, console = coordinator.data, coordinator.console
    telemetry = asdict(data.telemetry)
    workout = data.last_workout
    return {
        "monitoring": coordinator.monitoring,
        "connected": data.connected,
        "last_error": coordinator.last_error,
        "control": entry.options.get(CONF_CONTROL, False),
        "own_activation_code": CONF_ACTIVATION_CODE in entry.options,
        "activated": coordinator.activated,
        "console": None
        if console is None
        else {
            **asdict(console),
            "supported": sorted(console.supported),
            "machine": {k: v for k, v in console.machine.items() if k not in _USAGE},
        },
        "telemetry": {
            "status": telemetry["status"],
            # Which values the console reports, without the values.
            "reported": sorted(k for k, v in telemetry.items() if v is not None and k != "status"),
        },
        "last_workout": None
        if workout is None
        else {"started_at": workout.started_at.isoformat(), "ended_at": workout.ended_at.isoformat()},
    }
