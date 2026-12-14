"""The iFIT Bluetooth integration."""

from __future__ import annotations

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .coordinator import IFitConfigEntry, IFitCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: IFitConfigEntry) -> bool:
    """Set up a treadmill from a config entry."""
    coordinator = IFitCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _on_stop(_event: Event) -> None:
        await coordinator.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    # The treadmill is usually off, so connect in the background whenever it
    # shows up rather than waiting for it here.
    coordinator.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IFitConfigEntry) -> bool:
    """Unload a config entry."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: IFitConfigEntry) -> None:
    """Delete the saved state when the entry is removed."""
    await IFitCoordinator.async_remove_store(hass, entry)
