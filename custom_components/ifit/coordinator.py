"""Coordinator for the iFIT Bluetooth integration.

A background task connects whenever the treadmill is switched on (and so
advertises), reads it until the connection ends, and then waits for it again.
It changes something only when async_set_target() is called.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
import logging
import time
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ACTIVATION_CODE,
    CONFIRM_ATTEMPTS,
    CONFIRM_INTERVAL,
    DOMAIN,
    EVENT_WORKOUT_FINISHED,
    EVENT_WORKOUT_STARTED,
    LOOK_INTERVAL,
    MAX_FAILED_POLLS,
    POLL_IDLE,
    POLL_IN_WORKOUT,
    POLL_SLEEPING,
    RETRY_MAX,
    RETRY_MIN,
    SAFETY_KEY_HOLD,
    STORAGE_VERSION,
    WORKOUT_GRACE,
)
from .models import (
    IN_WORKOUT,
    MOVING,
    SAFETY_KEY_OUT,
    SLEEPING,
    Telemetry,
    Workout,
    WorkoutTracker,
)
from .protocol import (
    DEVICE_INCLINE_TRAINER,
    DEVICE_TREADMILL,
    TARGET_INCLINE,
    TARGET_SPEED,
    Field,
    ProtocolError,
)
from .session import ConsoleInfo, IFitError, IFitSession

_LOGGER = logging.getLogger(__name__)

type IFitConfigEntry = ConfigEntry[IFitCoordinator]

# How far off the target may be when read back. Consoles round to their own steps,
# such as 0.1 mph or 0.5 %. Less than one step, or an ignored change would pass.
CONFIRM_TOLERANCE = {TARGET_SPEED: 0.09, TARGET_INCLINE: 0.3}

CONSOLE_KINDS = {DEVICE_TREADMILL: "Treadmill", DEVICE_INCLINE_TRAINER: "Incline trainer"}


@dataclass(frozen=True)
class IFitData:
    """The latest known state of a treadmill."""

    connected: bool = False
    telemetry: Telemetry = Telemetry()
    last_workout: Workout | None = None


class IFitCoordinator(DataUpdateCoordinator[IFitData]):
    """Keep a connection to the treadmill while it is on, and read it."""

    config_entry: IFitConfigEntry

    def __init__(self, hass: HomeAssistant, entry: IFitConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=entry.title)
        assert entry.unique_id is not None
        self.address: str = entry.unique_id
        self.data = IFitData()
        # Off leaves the treadmill's only connection free for the iFIT app.
        self.monitoring = True
        self.console: ConsoleInfo | None = None
        self.activated = False
        self.last_error: str | None = None
        code = entry.options.get(CONF_ACTIVATION_CODE)
        self._activation_code = bytes.fromhex(code) if code else None
        self._session: IFitSession | None = None  # only while connected
        self._tracker = WorkoutTracker(WORKOUT_GRACE)
        self._task: asyncio.Task[None] | None = None
        self._cancel_grace: Callable[[], None] | None = None
        self._key_out_until = 0.0
        self._unsaved = False
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )

    # ---------- persistence ----------
    async def async_load(self) -> None:
        """Restore the state saved by a previous run."""
        if not (stored := await self._store.async_load()):
            return
        self.monitoring = bool(stored.get("monitoring", True))
        if raw := stored.get("last_workout"):
            self.data = replace(self.data, last_workout=Workout.from_dict(raw))

    @callback
    def _save(self) -> None:
        self._unsaved = True
        self._store.async_delay_save(self._state_to_save, 1)

    def _state_to_save(self) -> dict[str, Any]:
        self._unsaved = False
        workout = self.data.last_workout
        return {
            "monitoring": self.monitoring,
            "last_workout": workout.as_dict() if workout else None,
        }

    @staticmethod
    async def async_remove_store(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Delete the saved state of a removed entry."""
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()

    # ---------- starting and stopping ----------
    @callback
    def async_start(self) -> None:
        """Start looking for the treadmill, unless monitoring is switched off."""
        if self.monitoring and self._task is None:
            self._task = self.config_entry.async_create_background_task(
                self.hass, self._run(), f"{DOMAIN} {self.address}"
            )

    async def _stop_task(self) -> None:
        if (task := self._task) is None:
            return
        self._task = None
        task.cancel()
        # Wait for it to have disconnected.
        await asyncio.gather(task, return_exceptions=True)

    async def async_stop(self) -> None:
        """Disconnect for good, because the entry is unloaded or Home Assistant stops."""
        await self._stop_task()
        self._stop_grace()
        if self._unsaved:
            # A reload reads the state back at once; don't leave it waiting.
            await self._store.async_save(self._state_to_save())

    async def async_set_monitoring(self, on: bool) -> None:
        """Connect to the treadmill, or let go of it."""
        self.monitoring = on
        self._save()
        if on:
            self.async_start()
        else:
            await self._stop_task()
        self.async_update_listeners()

    # ---------- the connection ----------
    async def _run(self) -> None:
        """Connect, read until the connection ends, repeat."""
        seen_after = 0.0
        failures = 0
        while True:
            await self._wait_until_seen(seen_after)
            error: str | None = None
            try:
                await self._connect_and_read()
            except (BleakError, IFitError, ProtocolError, TimeoutError) as err:
                error = str(err) or type(err).__name__
            except Exception:
                # A bug must not end monitoring until the next restart.
                _LOGGER.exception("%s: unexpected error", self.name)
                error = "unexpected error, see the log"
            finally:
                connected = self.data.connected
                self._link_lost()
            # Home Assistant remembers a treadmill for minutes after it was
            # switched off. Only a newer advertisement means it's really there.
            seen_after = time.monotonic()
            self.last_error = error
            if error is None or connected:
                _LOGGER.debug("%s: connection ended: %s", self.name, error or "link lost")
                failures = 0
                continue
            # Say it once, not on every attempt.
            log = _LOGGER.debug if failures else _LOGGER.warning
            log("%s: could not read the treadmill, will keep trying: %s", self.name, error)
            await asyncio.sleep(min(RETRY_MIN * 2**failures, RETRY_MAX))
            failures = min(failures + 1, 10)

    async def _wait_until_seen(self, after: float) -> None:
        """Wait for an advertisement that arrived later than `after`.

        Home Assistant doesn't report repeated identical advertisements, but it
        does keep track of when the last one arrived.
        """
        while True:
            info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
            if info is not None and info.time > after:
                return
            await asyncio.sleep(LOOK_INTERVAL)

    async def _connect_and_read(self) -> None:
        """One connection, from start to end. Returns when the link is lost."""
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise IFitError("The treadmill is not in Bluetooth range")
        lost = asyncio.Event()
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            self.name,
            disconnected_callback=lambda _client: lost.set(),
            max_attempts=3,
        )
        try:
            session = IFitSession(client, self._activation_code)
            self.console = await session.start()
            self._update_device_registry(self.console)
            self._session = session
            failed = 0
            while not lost.is_set():
                try:
                    await self._refresh(session)
                except IFitError as err:
                    failed += 1
                    if failed >= MAX_FAILED_POLLS:
                        raise
                    _LOGGER.debug("%s: %s", self.name, err)
                else:
                    failed = 0
                with suppress(TimeoutError):
                    await asyncio.wait_for(lost.wait(), self._poll_interval())
        finally:
            self._session = None
            with suppress(BleakError, TimeoutError):
                await client.disconnect()

    async def _refresh(self, session: IFitSession) -> None:
        """Take one reading."""
        values = await session.read_telemetry()
        self.activated = session.activated
        if session is self._session:
            self._process(Telemetry.from_values(values))

    def _poll_interval(self) -> float:
        status = self.data.telemetry.status
        if self._tracker.active or status in IN_WORKOUT:
            return POLL_IN_WORKOUT
        return POLL_SLEEPING if status == SLEEPING else POLL_IDLE

    # ---------- control ----------
    def _connected_session(self) -> IFitSession:
        if self._session is None:
            raise IFitError("Home Assistant is not connected to the treadmill")
        return self._session

    async def async_activate(self, code: bytes | None = None) -> None:
        """Find out whether the treadmill accepts an activation code."""
        await self._connected_session().activate(code)

    async def async_set_target(self, target: Field, value: float) -> None:
        """Change the speed or incline of a running belt, and check that it did."""
        try:
            session = self._connected_session()
            if not session.activated:
                await session.activate()
            # The last reading may be seconds old, and the belt stopped since.
            await self._refresh(session)
            if self.data.telemetry.status not in MOVING:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="not_running"
                )
            _LOGGER.debug("%s: setting %s to %s", self.name, target.name, value)
            await session.set_target(target, value)
            for attempt in range(CONFIRM_ATTEMPTS):
                if attempt:
                    await asyncio.sleep(CONFIRM_INTERVAL)
                await self._refresh(session)
                now = getattr(self.data.telemetry, target.name)
                if now is not None and abs(now - value) <= CONFIRM_TOLERANCE[target]:
                    return
        except (BleakError, IFitError, ProtocolError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="change_ignored")

    # ---------- readings ----------
    @callback
    def _process(self, telemetry: Telemetry) -> None:
        """Take in one reading."""
        self._stop_grace()
        started, finished = self._tracker.update(telemetry, dt_util.utcnow())
        if finished is not None:
            self._workout_finished(finished)
        if started:
            self._fire(EVENT_WORKOUT_STARTED, {})

        now = time.monotonic()
        if telemetry.status == SAFETY_KEY_OUT:
            self._key_out_until = now + SAFETY_KEY_HOLD
        elif now < self._key_out_until and telemetry.status not in IN_WORKOUT:
            telemetry = replace(telemetry, status=SAFETY_KEY_OUT)
        self.async_set_updated_data(replace(self.data, connected=True, telemetry=telemetry))

    @callback
    def _link_lost(self) -> None:
        """Forget live values; a workout may still go on if we reconnect soon."""
        if self._tracker.active and self._cancel_grace is None:
            self._cancel_grace = async_call_later(self.hass, WORKOUT_GRACE, self._grace_over)
        if self.data.connected:
            self.async_set_updated_data(
                replace(self.data, connected=False, telemetry=Telemetry())
            )

    @callback
    def _grace_over(self, _now: datetime) -> None:
        self._cancel_grace = None
        if (workout := self._tracker.finish()) is not None:
            self._workout_finished(workout)
            self.async_update_listeners()

    @callback
    def _stop_grace(self) -> None:
        if self._cancel_grace is not None:
            self._cancel_grace()
            self._cancel_grace = None

    @callback
    def _workout_finished(self, workout: Workout) -> None:
        self.data = replace(self.data, last_workout=workout)
        self._save()
        self._fire(EVENT_WORKOUT_FINISHED, workout.as_dict())

    # ---------- device and events ----------
    def _device(self) -> dr.DeviceEntry | None:
        devices = dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.config_entry.entry_id
        )
        return devices[0] if devices else None

    def _update_device_registry(self, console: ConsoleInfo) -> None:
        if (device := self._device()) is not None:
            dr.async_get(self.hass).async_update_device(
                device.id,
                model=CONSOLE_KINDS.get(console.device, "Console"),
                model_id=str(console.part_number) if console.part_number else None,
                sw_version=console.firmware,
            )

    def _fire(self, event: str, data: dict[str, Any]) -> None:
        device = self._device()
        self.hass.bus.async_fire(
            event,
            {"device_id": device.id if device else None, "address": self.address, **data},
        )
