"""Tests for connecting, reading, workouts and the monitoring switch."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ifit.const import DOMAIN
from custom_components.ifit.diagnostics import async_get_config_entry_diagnostics

from .conftest import (
    ADDRESS,
    IDLE,
    KEY_OUT,
    PAUSE,
    RESULTS,
    RUNNING,
    TITLE,
    FakeConsole,
    switch_on,
    wait_for,
)

pytestmark = pytest.mark.usefixtures("enable_bluetooth", "mock_connect")

SWITCH = "switch.treadmill_12ab_monitoring"


def state(hass: HomeAssistant, key: str) -> str:
    st = hass.states.get(f"sensor.treadmill_12ab_{key}")
    assert st is not None, f"{key} missing"
    return st.state


def binary(hass: HomeAssistant, key: str) -> str:
    st = hass.states.get(f"binary_sensor.treadmill_12ab_{key}")
    assert st is not None, f"{key} missing"
    return st.state


def collect(hass: HomeAssistant) -> list[Event]:
    """Collect workout events."""
    events: list[Event] = []

    @callback
    def listener(event: Event) -> None:
        events.append(event)

    for kind in ("started", "finished"):
        hass.bus.async_listen(f"ifit_workout_{kind}", listener)
    return events


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def connect(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up, switch the treadmill on and wait for the first reading."""
    await set_up(hass, entry)
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")


async def test_treadmill_off(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Setup doesn't need the treadmill to be on."""
    await set_up(hass, config_entry)
    assert console.connections == 0
    assert state(hass, "speed") == STATE_UNAVAILABLE
    assert binary(hass, "running") == STATE_UNAVAILABLE
    assert binary(hass, "connectivity") == "off"
    assert state(hass, "last_workout") == STATE_UNKNOWN


async def test_readings(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Values follow the console."""
    await connect(hass, config_entry)
    assert console.commands[:5] == [0x81, 0x80, 0x88, 0x82, 0x84]
    assert 0x90 not in console.commands, "reading needs no activation"
    assert state(hass, "status") == "idle"
    assert float(state(hass, "speed")) == 0
    assert state(hass, "heart_rate") == STATE_UNKNOWN
    assert binary(hass, "running") == "off"

    console.set(
        mode=RUNNING, speed=8, incline=2.5, distance=1500, seconds=720, kcal=110.5, bpm=142, pulse_source=4
    )
    await wait_for(lambda: state(hass, "status") == "running")
    assert float(state(hass, "speed")) == 8
    assert float(state(hass, "incline")) == 2.5
    assert float(state(hass, "distance")) == 1.5
    assert float(state(hass, "duration")) == 12
    assert float(state(hass, "calories")) == 110.5
    assert state(hass, "heart_rate") == "142"
    assert hass.states.get("sensor.treadmill_12ab_heart_rate").attributes["source"] == "bluetooth"
    assert binary(hass, "running") == "on"
    power = er.async_get(hass).async_get("sensor.treadmill_12ab_power")
    assert power is not None and power.disabled

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
    assert len(devices) == 1
    assert devices[0].model == "Treadmill"
    assert devices[0].model_id == "406998"
    assert devices[0].sw_version == "0.1.06122017.0908"


async def test_workout(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    console: FakeConsole,
    hass_storage: dict[str, Any],
) -> None:
    """A workout fires its events, and its summary outlives a reload."""
    events = collect(hass)
    await connect(hass, config_entry)
    console.set(mode=RUNNING, speed=6, distance=0, seconds=0)
    await wait_for(lambda: len(events) == 1)
    console.set(mode=RUNNING, speed=9, incline=1, distance=1000, seconds=500, kcal=90, bpm=130)
    await wait_for(lambda: state(hass, "heart_rate") == "130")
    console.set(mode=PAUSE, distance=1000, seconds=500, kcal=90)
    await wait_for(lambda: state(hass, "status") == "paused")
    assert len(events) == 1
    console.set(mode=RESULTS, distance=1000, seconds=500, kcal=90)
    await wait_for(lambda: len(events) == 2)
    await wait_for(lambda: state(hass, "last_workout") != STATE_UNKNOWN)

    assert [e.event_type for e in events] == ["ifit_workout_started", "ifit_workout_finished"]
    data = events[1].data
    assert data["address"] == ADDRESS and data["device_id"]
    assert (data["duration"], data["distance"], data["calories"]) == (500, 1000, 90)
    assert (data["max_speed"], data["average_speed"], data["max_incline"]) == (9, 7.2, 1)
    assert (data["average_heart_rate"], data["max_heart_rate"]) == (130, 130)

    ended = state(hass, "last_workout")
    await hass.config_entries.async_unload(config_entry.entry_id)
    console.set(mode=IDLE)
    await set_up(hass, config_entry)
    assert state(hass, "last_workout") == ended
    assert hass.states.get("sensor.treadmill_12ab_last_workout").attributes["distance"] == 1000


async def test_switched_off_and_on_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Values go away with the treadmill, and come back with it."""
    await connect(hass, config_entry)
    console.drop()
    await wait_for(lambda: binary(hass, "connectivity") == "off")
    assert state(hass, "speed") == STATE_UNAVAILABLE
    assert console.disconnects == 1
    # It isn't advertising, so there is nothing to connect to.
    await hass.async_block_till_done()
    assert console.connections == 1
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")
    assert console.connections == 2


async def test_workout_survives_a_lost_connection(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Reconnecting within the grace period continues the same workout."""
    events = collect(hass)
    await connect(hass, config_entry)
    console.set(mode=RUNNING, speed=6, distance=500, seconds=300)
    await wait_for(lambda: state(hass, "status") == "running")
    console.drop()
    await wait_for(lambda: binary(hass, "connectivity") == "off")
    console.set(mode=RUNNING, speed=6, distance=600, seconds=360)
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")
    console.set(mode=RESULTS, distance=700, seconds=420)
    await wait_for(lambda: len(events) == 2)
    assert events[1].data["duration"] == 420


async def test_switching_off_ends_the_workout(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """If the treadmill doesn't come back, the workout ended when it was last seen."""
    events = collect(hass)
    await connect(hass, config_entry)
    console.set(mode=RUNNING, speed=6, distance=500, seconds=300)
    await wait_for(lambda: state(hass, "status") == "running")
    console.drop()
    await wait_for(lambda: len(events) == 2)
    assert events[1].data["distance"] == 500
    assert state(hass, "last_workout") != STATE_UNKNOWN


async def test_stopping_with_the_safety_key(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The workout finishes although the console goes on saying that the key is out."""
    events = collect(hass)
    await connect(hass, config_entry)
    console.set(mode=RUNNING, speed=6, distance=500, seconds=300)
    await wait_for(lambda: state(hass, "status") == "running")
    console.set(mode=KEY_OUT)
    await wait_for(lambda: state(hass, "status") == "safety_key_out")
    assert len(events) == 1
    await wait_for(lambda: len(events) == 2)
    assert (events[1].data["duration"], events[1].data["distance"]) == (300, 500)
    assert state(hass, "status") == "safety_key_out"
    assert state(hass, "last_workout") != STATE_UNKNOWN


async def test_monitoring_switch(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Off lets go of the treadmill and stays off, also after a reload."""
    await connect(hass, config_entry)
    assert hass.states.get(SWITCH).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    assert console.disconnects == 1
    assert hass.states.get(SWITCH).state == "off"
    assert binary(hass, "connectivity") == "off"
    await hass.config_entries.async_unload(config_entry.entry_id)
    await set_up(hass, config_entry)
    switch_on(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    assert console.connections == 1
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    await wait_for(lambda: binary(hass, "connectivity") == "on")


async def test_unload_disconnects(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Nothing keeps the connection after unloading."""
    await connect(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert console.disconnects == 1


async def test_remove_deletes_the_store(
    hass: HomeAssistant, config_entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    """Removing the entry leaves nothing behind."""
    hass_storage[f"{DOMAIN}.{config_entry.entry_id}"] = {
        "version": 1, "minor_version": 1, "key": "", "data": {"monitoring": False},
    }  # fmt: skip
    await set_up(hass, config_entry)
    assert hass.states.get(SWITCH).state == "off"
    await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.{config_entry.entry_id}" not in hass_storage


async def test_locked_console_is_activated(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """A console that refuses reads for security is answered as iFIT's app does."""
    console.locked = True
    await connect(hass, config_entry)
    assert console.commands.count(0x90) == 1
    assert state(hass, "status") == "idle"
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["activated"] is True


@pytest.mark.parametrize("how", ["silent_fields", "refused_fields"])
async def test_one_bad_field_does_not_spoil_the_rest(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole, how: str
) -> None:
    """A field the console dislikes is found and left out."""
    setattr(console, how, {17, 69})
    await connect(hass, config_entry)
    assert state(hass, "status") == "idle"
    console.reads.clear()
    console.set(mode=RUNNING, speed=5, incline=3)
    await wait_for(lambda: state(hass, "status") == "running")
    assert float(state(hass, "incline")) == 3
    assert all(17 not in ids for ids in console.reads)


async def test_older_system_info_request(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Some consoles want two zero bytes instead of three."""
    console.two_byte_system_info = True
    await connect(hass, config_entry)
    assert config_entry.runtime_data.console.part_number == 406998


async def test_incline_trainer_address(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Consoles at another address are asked there."""
    console.device = 5
    await connect(hass, config_entry)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
    assert devices[0].model == "Incline trainer"


async def test_safety_key_is_held(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """The console only mentions the safety key now and then."""
    await connect(hass, config_entry)
    console.set(mode=KEY_OUT)
    await wait_for(lambda: state(hass, "status") == "safety_key_out")
    console.set(mode=IDLE)
    reads = len(console.reads)
    await wait_for(lambda: len(console.reads) >= reads + 3)
    assert state(hass, "status") == "safety_key_out"
    await wait_for(lambda: state(hass, "status") == "idle")


async def test_silent_console_is_retried_and_logged_once(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    console: FakeConsole,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Failures don't flood the log, and don't stop us from trying again."""
    console.silent = True
    await set_up(hass, config_entry)
    for attempt in (1, 2, 3):
        switch_on(hass)
        await wait_for(lambda n=attempt: console.disconnects == n)
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING and "ifit" in r.name]
    assert len(warnings) == 1, [r.message for r in warnings]
    console.silent = False
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")


async def test_console_that_stops_answering(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """A connection that no longer gives readings is dropped."""
    await connect(hass, config_entry)
    console.silent = True
    await wait_for(lambda: console.disconnects == 1)
    await wait_for(lambda: binary(hass, "connectivity") == "off")


async def test_unexpected_error_does_not_end_monitoring(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    console: FakeConsole,
    mock_connect: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Even a bug only costs one connection."""
    working, mock_connect.side_effect = mock_connect.side_effect, RuntimeError("boom")
    await set_up(hass, config_entry)
    switch_on(hass)
    await wait_for(lambda: "boom" in caplog.text)
    mock_connect.side_effect = working
    switch_on(hass)
    await wait_for(lambda: binary(hass, "connectivity") == "on")


async def test_diagnostics(
    hass: HomeAssistant, config_entry: MockConfigEntry, console: FakeConsole
) -> None:
    """Diagnostics hold what is needed to support another model, and no workout data."""
    await connect(hass, config_entry)
    console.set(mode=RUNNING, speed=7.25, incline=3, distance=1234, seconds=600, kcal=88, bpm=143)
    await wait_for(lambda: state(hass, "heart_rate") == "143")
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diagnostics)
    for leak in (ADDRESS, TITLE, "12AB", "143", "7.25", "1234", "motor_total_distance", "total_time"):
        assert leak not in text, leak
    assert diagnostics["telemetry"]["status"] == "running"
    assert "heart_rate" in diagnostics["telemetry"]["reported"]
    assert diagnostics["activated"] is False
    assert diagnostics["control"] is False
    assert diagnostics["console"]["machine"]["max_speed"] == 16
    assert diagnostics["console"]["machine"]["max_incline"] == 12
    assert 16 in diagnostics["console"]["supported"]


def test_translations_match_strings() -> None:
    """en.json is a copy of strings.json."""
    folder = Path(__file__).parent.parent / "custom_components" / DOMAIN
    assert json.loads((folder / "strings.json").read_text()) == json.loads(
        (folder / "translations" / "en.json").read_text()
    )
